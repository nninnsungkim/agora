import {isKorean, ui} from './pilot-text.mjs';
// Drop scheduled measurements when a tab leaves the screen. A frame requested
// before hiding can otherwise run on return, ahead of the fresh server view.
export function foregroundPaintQueue(tab) {
  const frames = new Map();
  return {
    schedule(id, measure) {
      if (tab.document.hidden || frames.has(id)) return;
      frames.set(id, tab.requestAnimationFrame(() => {
        frames.set(id, tab.requestAnimationFrame(() => {
          frames.delete(id);
          if (!tab.document.hidden) measure();
        }));
      }));
    },
    clear() {
      for (const frame of frames.values()) tab.cancelAnimationFrame(frame);
      frames.clear();
    },
  };
}

// The server sampled its clock between browser send and receipt.
export function observeServerClock(previous, sentAt, receivedAt, serverNow) {
  if (![sentAt, receivedAt, serverNow].every(Number.isFinite) || receivedAt < sentAt) return previous;
  const uncertainty=(receivedAt-sentAt)/2+1; // Include the server's millisecond rounding.
  if (previous && previous.uncertainty_ms <= uncertainty) return previous;
  return {offset_ms:serverNow-(sentAt+receivedAt)/2, uncertainty_ms:uncertainty};
}

function audioEndOnBrowserClock(timing, clocks) {
  const clock=clocks?.find(c=>timing?.speaker_id?.startsWith((c.speaker_namespace??c.stream_id)+':speaker:')
    && timing.audio_end_ms>=c.audio_origin_ms && timing.audio_end_ms-c.audio_origin_ms<=c.frames/16);
  if(!clock || ![clock.first_sample_at,clock.audio_origin_ms,clock.frames,clock.max_drift_ms,
    timing.audio_end_ms].every(Number.isFinite))return null;
  const offset=timing.audio_end_ms-clock.audio_origin_ms;
  if(offset<0 || offset>clock.frames/16 || clock.max_drift_ms>250)return null;
  return {at:clock.first_sample_at+offset, drift:clock.max_drift_ms};
}

function finalOnBrowserClock(timing, serverClock) {
  if (!serverClock || !Number.isFinite(timing.final_received_at_ms)) return null;
  return timing.final_received_at_ms-serverClock.offset_ms;
}

export function paintMeasurement(card, clocks, paintedAt, serverClock) {
  const timing=card?.delivery_timing;
  const audioEnd=audioEndOnBrowserClock(timing,clocks);
  if(!timing?.turn_id || !Number.isFinite(paintedAt))return null;
  const finalAt=finalOnBrowserClock(timing,serverClock);
  const hasAudioEnd=audioEnd && audioEnd.at<=paintedAt;
  const hasFinal=finalAt!==null && finalAt<=paintedAt && (!hasAudioEnd || finalAt>=audioEnd.at);
  const childAudioEnd=audioEndOnBrowserClock(timing.cited_child_audio,clocks);
  const hasChildAudioEnd=childAudioEnd && childAudioEnd.at<=paintedAt;
  if(!hasAudioEnd && !hasFinal && !hasChildAudioEnd)return null;
  const result={display_id:card.display_id,turn_id:timing.turn_id,painted_at:paintedAt,
    basis:hasAudioEnd?'PROVIDER_WORD_END_ON_BROWSER_SAMPLE_CLOCK_TO_PAINT_OPPORTUNITY'
      :hasFinal?'SERVER_FINAL_RECEIPT_TO_BROWSER_PAINT_OPPORTUNITY':'CITED_CHILD_WORD_END_TO_BROWSER_PAINT_OPPORTUNITY',
    limitation:'ESTIMATE; DEVICE_BUFFERING_AND_PHYSICAL_DISPLAY_UNMEASURED'};
  if(hasAudioEnd){
    result.estimated_audio_end_to_paint_ms=Math.round(paintedAt-audioEnd.at);
    result.capture_clock_drift_ms=Math.ceil(audioEnd.drift);
  }
  if(hasChildAudioEnd){
    result.cited_child_turn_id=timing.cited_child_audio.turn_id;
    result.estimated_child_audio_end_to_paint_ms=Math.round(paintedAt-childAudioEnd.at);
  }
  if(hasFinal){
    if(hasAudioEnd)result.estimated_audio_end_to_final_ms=Math.round(finalAt-audioEnd.at);
    result.estimated_final_to_paint_ms=Math.round(paintedAt-finalAt);
    result.clock_alignment_uncertainty_ms=Math.ceil(serverClock.uncertainty_ms);
    const issuedAt=timing.issued_at_ms-serverClock.offset_ms;
    if(issuedAt>=finalAt && issuedAt<=paintedAt){
      result.estimated_issue_to_paint_ms=Math.round(paintedAt-issuedAt);
    }
    const confirmedAt=timing.scope?.check_completed_at_ms-serverClock.offset_ms;
    if(confirmedAt>=finalAt && confirmedAt<=paintedAt){
      result.estimated_scope_to_paint_ms=Math.round(paintedAt-confirmedAt);
    }
  }
  return result;
}

// A sample of rendered lead text, including clipping by the panel and overlays.
export function guidanceVisibility(lead) {
  if (!lead?.getClientRects().length) return 'ABSENT';
  const doc=lead.ownerDocument;
  const range=doc.createRange();
  range.selectNodeContents(lead);
  const lines=[...range.getClientRects()].filter(rect=>rect.width>0&&rect.height>0);
  const {clientWidth,clientHeight}=doc.documentElement;
  let hits=0, probes=0, allInside=lines.length>0;
  for(const rect of lines){
    allInside&&=rect.left>=0&&rect.top>=0&&rect.right<=clientWidth&&rect.bottom<=clientHeight;
    const inset=Math.min(2,rect.width/4);
    for(const x of [rect.left+inset,rect.left+rect.width/2,rect.right-inset]){
      probes++;
      if(lead.contains(doc.elementFromPoint(x,rect.top+rect.height/2)))hits++;
    }
  }
  return hits===0?'ABSENT':allInside&&hits===probes?'FULL':'PARTIAL';
}

export function transcriptionMeasurements(events, clocks, serverClock) {
  if(!serverClock)return [];
  const measurements=[];
  for(const event of events||[]){
    if(event.event_type!=='TRANSCRIPT_FINAL'||event.timing_source!=='STREAM_SAMPLE_CLOCK')continue;
    const timing={speaker_id:event.speaker_id,audio_end_ms:event.end_ms,final_received_at_ms:event.received_at_ms};
    const audioEnd=audioEndOnBrowserClock(timing,clocks);
    const finalAt=finalOnBrowserClock(timing,serverClock);
    if(!audioEnd||finalAt===null||finalAt<audioEnd.at)continue;
    measurements.push({turn_id:event.turn_id,transcript_version:event.transcript_version,
      estimated_audio_end_to_final_ms:Math.round(finalAt-audioEnd.at),
      clock_alignment_uncertainty_ms:Math.ceil(serverClock.uncertainty_ms),
      capture_clock_drift_ms:Math.ceil(audioEnd.drift)});
  }
  return measurements;
}

export function timingText(card, measurement) {
  const ms=card?.delivery_timing?.final_to_display_ms;
  const parts=[];
  if(Number.isFinite(measurement?.estimated_audio_end_to_paint_ms)){
    const seconds=(measurement.estimated_audio_end_to_paint_ms/1000).toFixed(1);
    parts.push(isKorean()?`발언 끝부터 표시까지 약 ${seconds}초`:`About ${seconds}s from speech to card`);
  }
  if(Number.isFinite(ms)){
    const seconds=(ms/1000).toFixed(1);
    parts.push(isKorean()?`받아쓴 말이 확정된 뒤 화면에 뜨기까지 ${seconds}초`:`${seconds}s from final text to display confirmation`);
  }
  return parts.join(' · ') || ui(card?.delivery_status==='RENDER_CONFIRMED'?'Timing unavailable for this card.':'Confirming display…');
}
