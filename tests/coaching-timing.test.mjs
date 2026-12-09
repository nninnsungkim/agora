import test from 'node:test';
import assert from 'node:assert/strict';
import {foregroundPaintQueue,observeServerClock,paintMeasurement,guidanceVisibility,timingText,transcriptionMeasurements} from '../web/coaching-timing.mjs';
test('backgrounding between paint frames cancels the old receipt, including after a rapid return',()=>{
  const frames=new Map(), seen=[];
  let serial=0;
  const tab={document:{hidden:false},requestAnimationFrame:fn=>{frames.set(++serial,fn);return serial;},
    cancelAnimationFrame:id=>frames.delete(id)};
  const tick=()=>{for(const [id,fn] of [...frames]){frames.delete(id);fn();}};
  const queue=foregroundPaintQueue(tab);
  queue.schedule('old',()=>seen.push('old'));
  tick();
  tab.document.hidden=true;queue.clear();
  queue.schedule('while away',()=>seen.push('while away'));
  tab.document.hidden=false;tick();
  assert.deepEqual(seen,[]);
  queue.schedule('current',()=>seen.push('current'));
  queue.schedule('current',()=>seen.push('duplicate'));
  tick();assert.deepEqual(seen,[]);
  tick();assert.deepEqual(seen,['current']);
});
const card={display_id:'d1',delivery_timing:{turn_id:'t1',speaker_id:'stream2:speaker:0',audio_end_ms:34000,final_to_display_ms:7600}};
const clocks=[{stream_id:'stream1',audio_origin_ms:100,first_sample_at:50,frames:100000,max_drift_ms:0},
  {stream_id:'stream2',audio_origin_ms:30000,first_sample_at:40000,frames:96000,max_drift_ms:12}];
test('resumed capture uses matching sample clock and original word end',()=>{
  const m=paintMeasurement(card,clocks,54000);
  assert.equal(m.estimated_audio_end_to_paint_ms,10000);
  assert.match(timingText(card,m),/About 10.0s.*7.6s/);
});
test('the cited child and the latest parent each use their own final word',()=>{
  const candidate={...card,delivery_timing:{...card.delivery_timing,cited_child_audio:{
    turn_id:'child',speaker_id:'stream2:speaker:1',audio_end_ms:31100}}};
  const m=paintMeasurement(candidate,clocks,54000);
  assert.equal(m.estimated_audio_end_to_paint_ms,10000);
  assert.equal(m.estimated_child_audio_end_to_paint_ms,12900);
  assert.equal(m.cited_child_turn_id,'child');
});
test('a speaker returning after a pause uses the new microphone clock even with the old speaker namespace',()=>{
  const identity='stream1:speaker:1';
  const segments=clocks.map(segment=>({...segment,speaker_namespace:'stream1'}));
  const resumed={...card,delivery_timing:{...card.delivery_timing,speaker_id:identity}};
  assert.equal(paintMeasurement(resumed,segments,54000).estimated_audio_end_to_paint_ms,10000);
  resumed.delivery_timing.audio_end_ms=24000; // The microphone was off.
  assert.equal(paintMeasurement(resumed,segments,54000),null);
});
test('drift, missing mapping and impossible offsets produce no speech estimate',()=>{
  assert.equal(paintMeasurement(card,[],54000),null);
  assert.equal(paintMeasurement(card,[{...clocks[1],max_drift_ms:300}],54000),null);
  assert.equal(paintMeasurement(card,[{...clocks[1],frames:100}],54000),null);
  assert.equal(paintMeasurement(card,clocks,43000),null);
  assert.equal(paintMeasurement({...card,delivery_timing:null},clocks,54000),null);
});
test('unconfirmed delivery never becomes a zero-second result',()=>{
  assert.equal(timingText({delivery_timing:{final_to_display_ms:null}},null),'Confirming display…');
});

test('capture and final receipt use an aligned clock before splitting display latency',()=>{
  const initial=observeServerClock(null,40000,40120,30020);
  const aligned=observeServerClock(initial,41000,41010,31005);
  assert.deepEqual(aligned,{offset_ms:-10000,uncertainty_ms:6});
  assert.equal(observeServerClock(aligned,42000,42060,32100),aligned);

  const timing={...card.delivery_timing,final_received_at_ms:34600};
  const m=paintMeasurement({...card,delivery_timing:timing},clocks,44800,aligned);
  assert.equal(m.estimated_audio_end_to_final_ms,600);
  assert.equal(m.estimated_final_to_paint_ms,200);
  assert.equal(m.estimated_audio_end_to_paint_ms,800);
  assert.equal(m.clock_alignment_uncertainty_ms,6);
  assert.equal(paintMeasurement({...card,delivery_timing:timing},clocks,44500,aligned).estimated_final_to_paint_ms,undefined);
});

test('transcript timing exports only original completed stream events with a usable clock',()=>{
  const event={event_type:'TRANSCRIPT_FINAL',timing_source:'STREAM_SAMPLE_CLOCK',turn_id:'t1',
    transcript_version:2,speaker_id:'stream2:speaker:0',end_ms:34000,received_at_ms:34600};
  const aligned={offset_ms:-10000,uncertainty_ms:6};
  const results=transcriptionMeasurements([event,
    {...event,event_type:'TRANSCRIPT_PARTIAL'},
    {...event,event_type:'SPEAKER_REASSIGNED'},
    {...event,speaker_id:'missing:speaker:0'}],clocks,aligned);
  assert.deepEqual(results,[{turn_id:'t1',transcript_version:2,estimated_audio_end_to_final_ms:600,
    clock_alignment_uncertainty_ms:6,capture_clock_drift_ms:12}]);
  assert.deepEqual(transcriptionMeasurements([event],clocks,null),[]);
});

test('text replay records Edge paint against the final receipt without inventing audio times',()=>{
  const aligned={offset_ms:-10000,uncertainty_ms:4};
  const timing={...card.delivery_timing,final_received_at_ms:34600,issued_at_ms:34980,audio_end_ms:null};
  const point=paintMeasurement({...card,delivery_timing:timing},[],45012,aligned);
  assert.equal(point.estimated_final_to_paint_ms,412);
  assert.equal(point.estimated_issue_to_paint_ms,32);
  assert.equal(point.estimated_audio_end_to_paint_ms,undefined);
  assert.equal(point.basis,'SERVER_FINAL_RECEIPT_TO_BROWSER_PAINT_OPPORTUNITY');
});

test('a glance distinguishes a fully readable lead, clipping, and a retired lead',()=>{
  const line=(left,right,top)=>({left,right,top,bottom:top+10,width:right-left,height:10});
  const lead={getClientRects:()=>[rects[0]],contains:node=>node===lead};
  const rects=[line(0,100,0),line(0,120,20)];
  lead.ownerDocument={documentElement:{clientWidth:200,clientHeight:40},
    createRange:()=>({selectNodeContents:()=>{},getClientRects:()=>rects}),elementFromPoint:()=>lead};
  assert.equal(guidanceVisibility(lead),'FULL');
  lead.ownerDocument.elementFromPoint=(_x,y)=>y<10?lead:null;
  assert.equal(guidanceVisibility(lead),'PARTIAL');
  lead.ownerDocument.elementFromPoint=()=>null;
  assert.equal(guidanceVisibility(lead),'ABSENT');
  assert.equal(guidanceVisibility(undefined),'ABSENT');
});
