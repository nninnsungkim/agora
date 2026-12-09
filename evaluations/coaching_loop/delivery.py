"""Fresh generation -> continuing speech -> actual customer browser card/ACK.

Requires optional local Playwright and family-service dependencies. No microphone
or ASR is exercised. --fixture verifies wiring with explicitly authored outputs.
"""
import argparse
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
from threading import Thread, Lock, Event
from queue import Queue, Empty
from time import monotonic, sleep
from urllib.request import Request, urlopen
from unittest.mock import patch
from uuid import uuid4

from src.ede.contracts import empty_attentive_guidance
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.reasoner import ProviderError
from .moving import dump

PROTOCOL_PATH=Path(__file__).with_name('delivery_protocol.json')


def event(sid,tid,role,text,start,end,*,revision=1,partial=False):
    return dict(schema_version='guided.turn.v1',session_id=sid,event_id=uuid4().hex,
        event_type='TRANSCRIPT_PARTIAL' if partial else 'TRANSCRIPT_FINAL',turn_id=tid,
        transcript_version=revision,speaker=role,speaker_id=role.lower(),role_source='MANUAL_INPUT',
        text=text,start_ms=start,end_ms=end,source='AUTHORED_DELIVERY_PILOT',input_kind='SYNTHETIC_TEXT',
        timing_source='SYNTHETIC',asr_confidence=1,speaker_confidence=1,overlap_ms=None,word_timings=[])


def transcript_schedule(protocol, sid, anchor):
    """Stream all opening turns when supplied; preserve historical replay mode."""
    opening = protocol.get('opening')
    if opening:
        if len(opening) != 3 or protocol.get('prior_turns') or protocol.get('opportunity_turn'):
            raise ValueError('STREAMED_OPENING_REQUIRES_THREE_TURNS_AND_NO_PRELOAD')
        turns = [*opening, *protocol['continuation']]
        schedule = []
        first_id = 1
    else:
        schedule = [(anchor, event(sid, 't3', *protocol['opportunity_turn'], anchor-2000, anchor))]
        turns = protocol['continuation']
        first_id = 4
    previous_end = -1
    for tid, (start, end, role, text) in enumerate(turns, first_id):
        if not 0 <= start < end or start < previous_end or not text.split():
            raise ValueError('INVALID_SEQUENTIAL_TRANSCRIPT_SCHEDULE')
        previous_end = end
        words = text.split()
        for index in range(1, len(words)+1):
            at = start + round((end-start)*index/(len(words)+1))
            schedule.append((anchor+at, event(sid, f't{tid}', role, ' '.join(words[:index]),
                anchor+start, anchor+at, revision=index, partial=True)))
        schedule.append((anchor+end, event(sid, f't{tid}', role, text,
            anchor+start, anchor+end, revision=len(words)+1)))
    return schedule


class AuthoredProvider:
    """Transport-compatible fixture. Never calls a model or represents quality."""
    def __init__(self,**kwargs):
        self.calls=0;self.telemetry=[];self.model='AUTHORED_FIXTURE_NOT_AI'
        self.prompt=Path(kwargs['prompt_path']).read_text(encoding='utf-8')
        self.output_schema=kwargs['output_schema'];self.max_output_tokens=2000
    def request(self,value,*,task,**options):
        self.calls+=1;sleep(1.0 if task=='RELEVANCE_CHECK' else 4.3)
        if task=='RELEVANCE_CHECK':
            return dict(state_version=value['state_version'],verdict='KEEP',
                        evidence_turn_ids=[value['latest_turn_id']],reason='Authored positive-path check, not a model judgment.')
        output=empty_attentive_guidance(value);output['speaker_assignments']=[]
        if not value.get('guidance_history'):
            output['guidance']=dict(message='Choose one car for both ramps. Then a difference in how far it goes can help you compare the ramps.',
                                    evidence_turn_ids=['t1','t3'],confidence='HIGH')
            output['learning_update']=dict(plan=dict(opportunity='Car and ramp change together.',
                intended_child_action='Compare both ramps with the same car.',evidence_turn_ids=['t1','t3']),review=None)
        return output


class Capture:
    def __init__(self,provider):self.provider=provider;self.run=None;self.clock=None;self.lock=Lock()
    def __getattr__(self,key):return getattr(self.provider,key)
    def reason(self,value):
        return self.request(value,prompt=self.provider.prompt,output_schema=self.provider.output_schema,
                            max_output_tokens=self.provider.max_output_tokens,task='COACHING')
    def request(self,value,**options):
        with self.lock:
            if len(self.run['requests'])>=getattr(self, 'request_limit', 3):
                self.run.setdefault('budget_blocks',[]).append(dict(at_ms=self.clock(),task=options.get('task','COACHING')))
                raise ProviderError('CALL_BUDGET_EXHAUSTED')
            record=dict(task=options.get('task','COACHING'),started_at_ms=self.clock(),input=deepcopy(value),
                        output=None,error=None)
            self.run['requests'].append(record)
        before=len(self.provider.telemetry)
        try:
            result=self.provider.request(value,**options);record['output']=deepcopy(result);return result
        except Exception as error:
            record['error']=str(error);raise
        finally:
            record['completed_at_ms']=self.clock();record['telemetry']=deepcopy(self.provider.telemetry[before:])


OBSERVER = r'''() => {
 window.deliveryDom=[];window.deliveryVisibility=[];let last='',lastVisible=null;
 const visibleGuidance=()=>{
  const body=document.querySelector('#coaching [data-guidance-message]');
  if(!body||body.closest('[hidden]')||document.hidden)return null;
  const box=body.getBoundingClientRect();return box.width&&box.height?body.innerText.trim():null;
 };
 new MutationObserver(()=>{
  const visible=visibleGuidance();
  if(visible!==lastVisible){
   const record={visible:visible!==null,text:visible,dom_ms:performance.now(),frame_ms:null};
   window.deliveryVisibility.push(record);lastVisible=visible;
   requestAnimationFrame(()=>requestAnimationFrame(()=>{
    if(visibleGuidance()===visible&&!document.hidden)record.frame_ms=performance.now();
   }));
  }
  const node=document.querySelector('#coaching');if(!node)return;
  const body=node.querySelector('[data-guidance-message]')||node;
  const norm=t=>t.trim().replace(/\s+/g,' ');
  const authored=body.dataset.guidanceMessage;
  // Check the visible message, not a hidden attribute or collapsed evidence.
  const text=authored&&norm(body.innerText)===norm(authored)?authored:body.innerText.trim(),box=body.getBoundingClientRect();
  if(!text||text===last||!box.width||!box.height||node.closest('[hidden]')||document.hidden)return;
  last=text;const record={text,dom_ms:performance.now(),frame_ms:null};window.deliveryDom.push(record);
  requestAnimationFrame(()=>requestAnimationFrame(()=>{
   if(norm(body.innerText)===norm(text)&&!document.hidden)record.frame_ms=performance.now();
  }));
 }).observe(document.body,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:['hidden']});
}'''


class PublishedTextStream:
    """Evaluation-only provider-event queue; no audio or recognizer is involved."""
    def __init__(self,session_id):
        self.session_id=session_id;self.stream_id='published-text-replay'
        self.pending=Queue();self.last_activity=monotonic()
    def put(self,event):
        self.last_activity=monotonic();self.pending.put(event)
    def poll_events(self):
        while True:
            try:yield self.pending.get_nowait()
            except Empty:return
    def status(self):
        return dict(state='PUBLISHED_TEXT_REPLAY_NO_AUDIO',audio_ms=0,pending_events=self.pending.qsize())
    def release(self):
        while True:
            try:self.pending.get_nowait()
            except Empty:break


def finish_published_input(app, stream, expected_final_ids):
    """Detach exhausted text input without ending the session or changing cards.

    This evaluation adapter has no audio buffer to retract. Leaving it attached
    after the complete source triggers the real microphone's idle-cleanup path.
    """
    if app.live is not stream or not stream.pending.empty():return False
    with app.engine.lock:
        turns=app.engine.state.turns
        if not all(turns.get(tid,{}).get('transcript_status') in ('FINAL','CORRECTED')
                   for tid in expected_final_ids):return False
        app.live=None
        stream.release()
    return True


def capture_observation(row, engine, page, app, calibration, anchor):
    """Keep observed delivery even if a later request exceeds the window."""
    # Engine evidence survives even if the browser itself has failed.
    with engine.lock:
        row['events']=deepcopy(engine.state.events)
        row['decisions']=deepcopy(engine.state.decisions)
        row['displays']=deepcopy(engine.state.display_history)
        row['presentation_events']=deepcopy(engine.state.presentation_events)
        row['final_transcript']=deepcopy(engine.state.snapshot(app.now())['session_evidence'])
        if getattr(engine, 'discussion_boundary', None):
            row['discussion_boundary'] = deepcopy(engine.discussion_boundary)
    row['elapsed_ms']=app.now()-anchor
    if getattr(app,'coaching_jobs',None) and app.coaching_jobs.cadence:
        app.coaching_jobs.cadence.rendered(engine.state.display_history)
        row['delivery_slots']=deepcopy(app.coaching_jobs.cadence.slots)
    row['dom']=page.evaluate('window.deliveryDom')
    row['guidance_visibility']=page.evaluate('window.deliveryVisibility || []')
    for item in [*row['dom'],*row['guidance_visibility']]:
        item['server_dom_ms']=item['dom_ms']+calibration['offset_ms']
        item['server_frame_ms']=item['frame_ms']+calibration['offset_ms'] if item['frame_ms'] is not None else None


def trial(protocol,condition,reasoner,capture,page,out,*,scheduler=None,check_run=None,load_history=None):
    from src.family.repository import Repository
    from src.family.service import FamilyService
    from src.iphone_experiment import create_server

    row=dict(condition=condition,requests=[],feed=[],feed_errors=[],browser_errors=[],server_errors=[],dom=[],
             screenshots=[],status='RUNNING',human_quality='NOT_REVIEWED')
    row['initial_turn_id'] = 't1' if protocol.get('opening') else 't3'
    row['timeline_origin'] = protocol.get('timeline_origin', 'the opening opportunity')
    row['preloaded_turn_count'] = len(protocol.get('prior_turns', []))
    capture.run=row
    with closing(Repository('sqlite:///:memory:',initialize=True)) as repo:
        service=FamilyService(repo,'delivery-'+condition,reasoner=reasoner,
                              prepare_sessions=protocol.get('prepare_selected_session') is True)
        names=protocol.get('display_names',dict(parent_name='Fictional parent',child_name='Fictional child'))
        service.onboard(dict(context_consent_active=True,**names))
        app=service.rehearsal;token=uuid4().hex
        with create_server('127.0.0.1',0,token,app) as server:
            def serve():
                try:server.serve_forever(poll_interval=.025)
                except Exception as error:
                    row['server_errors'].append(dict(type=type(error).__name__,message=str(error)))
            thread=Thread(target=serve,daemon=True);thread.start()
            base=f'http://127.0.0.1:{server.server_port}'
            def post(path,value):
                request=Request(base+path,data=json.dumps(value).encode(),headers={'X-Agora-Key':token,'Content-Type':'application/json'})
                with urlopen(request,timeout=5) as response:return json.load(response)
            feeder=None;engine=None;calibration=None;anchor=None;stop_feed=Event()
            try:
                preparation_flow = protocol.get('prepare_selected_session') is True
                selection_origin = monotonic()
                if preparation_flow:
                    # One stable clock spans selection, background preparation,
                    # session start and continuing speech; no clock jump in flight.
                    capture.clock=lambda:round((monotonic()-selection_origin)*1000)+20000
                page.goto(base+'/library#local-key='+token)
                page.get_by_role('button',name='Start a conversation',exact=True).click()
                if preparation_flow:
                    page.get_by_label('What would you like to talk about?',exact=True).fill(protocol['topic'])
                    page.get_by_role('button',name='Use my topic',exact=True).click()
                    page.locator('.conundrum-chosen').wait_for(state='visible')
                    row['selected_preparation']=dict(status=app.preparation_status(),
                        preparation_started_before_session=app.engine is None,
                        selected_topic=protocol['topic'])
                    if protocol.get('preview_wait_for_preparation'):
                        # Evaluation of the optional read-the-question-first path.
                        # The app remains startable; no speech has begun or is frozen.
                        before=monotonic()
                        assert page.get_by_role('button',name='Start text conversation',exact=True).is_enabled()
                        while app.preparation_status()['status'] in ('QUEUED','PREPARING'):
                            if monotonic()-before>40:
                                raise RuntimeError('PREVIEW_PREPARATION_TIMEOUT_NO_RETRY')
                            page.wait_for_timeout(50)
                        row['preview_preparation']=dict(wait_ms=round((monotonic()-before)*1000),
                            status=app.preparation_status(),start_button_enabled=True,
                            evaluation_wait_not_product_gate=True)
                        if app.preparation_status()['status'] not in ('READY','READY_AUTHORED'):
                            raise RuntimeError('PREVIEW_PREPARATION_NOT_READY_NO_RETRY')
                else:
                    page.locator('#topic').fill(protocol['topic'])
                start_clicked=monotonic()
                page.get_by_role('button',name='Start text conversation',exact=True).click()
                page.locator('#live').wait_for(state='visible')
                if preparation_flow:
                    row['start_flow']=dict(click_to_live_ms=round((monotonic()-start_clicked)*1000),
                        preparation=app.preparation_status(),measurement='BROWSER_CLICK_TO_LIVE_WITHOUT_WAITING_FOR_PREPARATION')
                page.locator('.coach-panel').scroll_into_view_if_needed()
                page.evaluate(OBSERVER)
                engine=app.engine
                if protocol.get('context_note'):
                    engine.state.context_note=protocol['context_note']
                if protocol.get('session_brief') and not preparation_flow:
                    engine.state.session_brief=deepcopy(protocol['session_brief'])
                if not protocol.get('preserve_runtime_settings'):
                    engine.relevance_enabled=engine.deep_nudges or condition!='full_regeneration'
                    engine.preparation.enabled=engine.relevance_enabled
                row['runtime_settings']=dict(relevance_enabled=engine.relevance_enabled,
                    preparation_enabled=engine.preparation.enabled,stack_enabled=engine.state.stack_enabled)
                # Optional historical mode preloads only its earlier transcript.
                # Full-session mode starts empty and streams every opening word.
                history_clock_ms = protocol.get('history_clock_ms', 0) if load_history else 0
                app.started=(selection_origin if preparation_flow else monotonic())-20-history_clock_ms/1000
                sid=engine.state.session_id
                replay_stream=PublishedTextStream(sid) if protocol.get('transport')=='STREAM_EVENT_QUEUE' else None
                if replay_stream:app.live=replay_stream
                for i,(role,text) in enumerate(protocol.get('prior_turns', []),1):
                    engine.push(event(sid,f't{i}',role,text,(i-1)*5000,i*5000))
                app.persist();app.refresh_context()
                capture.clock=app.now
                calibrations=[]
                for _ in range(5):
                    before=app.now();browser=page.evaluate('performance.now()');after=app.now()
                    calibrations.append(dict(offset_ms=(before+after)/2-browser,uncertainty_ms=(after-before)/2+1))
                calibration=min(calibrations,key=lambda c:c['uncertainty_ms']);row['clock_calibration']=calibration
                anchor=app.now()+150-history_clock_ms;row['scheduled_opportunity_at_ms']=anchor
                if load_history:
                    with engine.lock:
                        row['preloaded_turn_count'] = load_history(protocol,engine,sid,anchor,app.now())
                schedule=(scheduler or transcript_schedule)(protocol,sid,anchor)
                expected_final_ids={e['turn_id'] for _,e in schedule if e['event_type']=='TRANSCRIPT_FINAL'}
                def feed():
                    try:
                        for planned,payload in schedule:
                            while app.now()<planned:
                                if stop_feed.wait(.002):return
                            if stop_feed.is_set():return
                            started=app.now();in_flight=bool(app.coaching_jobs.future and not app.coaching_jobs.future.done())
                            if replay_stream:
                                replay_stream.put(payload)
                                version=None
                            else:
                                result=post('/events',payload)
                                version=result['diagnostics']['state_version']
                            row['feed'].append(dict(planned_ms=planned,sent_ms=started,received_response_ms=app.now(),
                                event=payload,during_request=in_flight,state_version=version))
                    except Exception as error:row['feed_errors'].append(str(error))
                feeder=Thread(target=feed,daemon=True);feeder.start();seen=set();sampled=set();inspected=set();visibility_seen=set()
                while app.now()<anchor+protocol.get('capture_window_ms',35000):
                    if check_run:
                        check_run()
                    if preparation_flow:
                        preparation=app.preparation_status()
                        observations=row.setdefault('preparation_observations',[])
                        state=(preparation.get('status'),preparation.get('in_use'))
                        if not observations or observations[-1]['state']!=list(state):
                            observations.append(dict(at_ms=app.now(),state=list(state),detail=preparation))
                    if replay_stream and not feeder.is_alive() and finish_published_input(app,replay_stream,expected_final_ids):
                        row['published_input_complete_at_ms']=app.now()
                    page.wait_for_timeout(25)
                    for offset in protocol.get('screen_samples_ms',[]):
                        if offset not in sampled and app.now()>=anchor+offset:
                            sampled.add(offset)
                            with engine.lock:card=deepcopy(engine.state.active_card)
                            row.setdefault('screen_samples',[]).append(dict(
                                planned_offset_ms=offset,actual_offset_ms=app.now()-anchor,
                                display_id=card['display_id'] if card else None,
                                visible_text=page.locator('#coaching').inner_text(),
                                visible_message=page.locator('#coaching').evaluate('(n)=>(n.querySelector("[data-guidance-message]")||n).innerText'),
                                message_node=page.locator('#coaching').evaluate('''n=>{
                                  const body=n.querySelector('[data-guidance-message]');
                                  if(!body)return null;
                                  if(!body._probeId)body._probeId=crypto.randomUUID();
                                  return {id:body._probeId,display_id:body.dataset.displayId,
                                    evidence_open:n.querySelector('details')?.open||false};
                                }'''),
                                interpretation='SCHEDULED_SCREEN_OBSERVATION_NOT_PARENT_READING'))
                            if protocol.get('capture_sample_screenshots'):
                                filename=f'{condition}-sample-{offset}.png'
                                page.screenshot(path=str(out/filename),full_page=False)
                                row['screen_samples'][-1]['screenshot']=filename
                    if protocol.get('capture_visibility_screenshots'):
                        transitions=page.evaluate('window.deliveryVisibility || []')
                        for index,transition in enumerate(transitions):
                            if index in visibility_seen or transition.get('frame_ms') is None:continue
                            visibility_seen.add(index)
                            # Capture the live state only if this transition is still current.
                            # Never rebuild a vanished frame or replay a saved card for a screenshot.
                            current=page.locator('#coaching [data-guidance-message]').first
                            visible=current.inner_text().strip() if current.count() and current.is_visible() else None
                            if visible!=transition['text']:continue
                            filename=f'{condition}-visibility-{index+1}.png'
                            page.screenshot(path=str(out/filename),full_page=False)
                            row.setdefault('visibility_screenshots',[]).append(dict(
                                transition_index=index,visible=transition['visible'],message=visible,
                                captured_at_ms=app.now(),path=filename))
                    with engine.lock:displays=deepcopy(engine.state.display_history)
                    for display in displays:
                        if display.get('rendered_at_ms') is None or display['display_id'] in seen:continue
                        seen.add(display['display_id'])
                        if protocol.get('console_progress'):
                            print(json.dumps(dict(case=protocol['id'],event='CARD_RENDER_ACK',
                                at_s=round((display['rendered_at_ms']-anchor)/1000,3),
                                displayed=len(seen),message=display['guidance']['message'])),flush=True)
                        message=display['guidance']['message']
                        point=page.locator('#coaching [data-guidance-message][data-display-id='+
                            json.dumps(display['display_id'])+']')
                        visible=point.evaluate_all('nodes=>nodes[0]?.innerText || ""')
                        if ' '.join(message.split())==' '.join(visible.split()):
                            filename=condition+'-'+str(len(seen))+'-display.png'
                            page.screenshot(path=str(out/filename),full_page=False)
                            row['screenshots'].append(dict(display_id=display['display_id'],path=filename,at_ms=app.now(),message=message))
                        if protocol.get('inspect_card_details') and display['display_id'] not in inspected:
                            inspected.add(display['display_id'])
                            details=point.locator('..').locator('.talking-point-evidence')
                            if details.count():
                                initially_open=details.evaluate('(n)=>n.open')
                                details.locator('summary').click()
                                quotes=details.locator('blockquote').evaluate_all('(nodes)=>nodes.map(n=>({turn_id:n.dataset.turnId,text:n.querySelector("p").textContent}))')
                                with engine.lock:
                                    exact=all(engine.state.turns[q['turn_id']]['text']==q['text'] for q in quotes)
                                row.setdefault('evidence_checks',[]).append(dict(display_id=display['display_id'],
                                    initially_closed=not initially_open,opened=details.evaluate('(n)=>n.open'),
                                    exact_source_text=exact,quotes=quotes))
                    waiting_for_render=any(d.get('delivery_status')=='ISSUED' and
                        d.get('delivery_deadline_ms',0)>=app.now() for d in displays)
                    if (app.now()>=anchor+protocol['trial_window_ms'] and not feeder.is_alive()
                            and (not replay_stream or replay_stream.pending.empty())
                            and not app.coaching_jobs.future and not app.coaching_jobs.pending
                            and not waiting_for_render):break
                feeder.join(timeout=2)
                if feeder.is_alive():raise RuntimeError('FEED_DID_NOT_COMPLETE')
                if replay_stream and not replay_stream.pending.empty():raise RuntimeError('STREAM_QUEUE_NOT_DRAINED')
                if app.coaching_jobs.future:raise RuntimeError('MODEL_DID_NOT_COMPLETE_WITHIN_CAPTURE_WINDOW')
                row['status']='COMPLETED'
            finally:
                stop_feed.set()
                if feeder and feeder.is_alive():feeder.join(timeout=6)
                if engine is not None and calibration is not None and anchor is not None:
                    if preparation_flow:
                        row['actual_prepared_material']=deepcopy((engine.state.session_brief or {}).get('prepared_investigations',[]))
                    try:capture_observation(row,engine,page,app,calibration,anchor)
                    except Exception as error:row['capture_error']=type(error).__name__
                server.shutdown();thread.join(timeout=3);service.close()
    return row


def analyze(run):
    initial_turn_id=run.get('initial_turn_id','t3')
    trigger=next(e['received_at_ms'] for e in run['events'] if e.get('turn_id')==initial_turn_id and e.get('event_type')=='TRANSCRIPT_FINAL')
    run['opportunity_received_at_ms']=trigger
    rows=[]
    for display in run['displays']:
        ack=display.get('rendered_at_ms')
        if ack is None:continue
        dom=next((r for r in run['dom'] if r['text']==display['guidance']['message'] and r['server_dom_ms']>=display['issued_at_ms']-3),None)
        decision=next(d for d in run['decisions'] if d.get('display_id')==display['display_id'])
        events=[e for e in run['events'] if e.get('received_at_ms',10**9)<=display['issued_at_ms'] and e.get('event_type')=='TRANSCRIPT_FINAL']
        latest=max(e['end_ms'] for e in events)
        origin_version=(decision.get('relevance_check') or {}).get('original_state_version',decision['used_candidate_state_version'])
        generation=next((r for r in run['requests'] if r['task']=='COACHING' and r['input']['state_version']==origin_version and
                         (r['output'] or {}).get('guidance')==display['guidance']),None)
        source_draft=next((r for r in run['requests'] if r['task']=='COACHING' and r['input']['state_version']==origin_version),None)
        nudge_review=next((r for r in run['requests'] if r['task']=='NUDGE_REVIEW' and
            r['input']['state_version']==decision['used_candidate_state_version'] and
            ((((r['output'] or {}).get('response') or {}).get('guidance')==display['guidance']) or
             ((r['output'] or {}).get('guidance') or {}).get('message')==display['guidance']['message'])),None)
        initial=next((r for r in run['requests'] if r['task']=='COACHING'),None)
        rows.append(dict(display_id=display['display_id'],message=display['guidance']['message'],
            full_opportunity_to_dom_ms=round(dom['server_dom_ms']-trigger,2) if dom else None,
            full_opportunity_to_render_ack_ms=ack-trigger,
            latest_final_end_to_render_ack_ms=ack-latest,
            issuance_to_render_ack_ms=ack-display['issued_at_ms'],
            generation_start_ms=generation['started_at_ms'] if generation else None,
            generation_end_ms=generation['completed_at_ms'] if generation else None,
            exact_generated_message=bool(generation),relevance_check=decision.get('relevance_check'),
            source_draft_start_ms=source_draft['started_at_ms'] if source_draft else None,
            source_draft_end_ms=source_draft['completed_at_ms'] if source_draft else None,
            source_draft_message=((source_draft['output'] or {}).get('guidance') or {}).get('message') if source_draft else None,
            nudge_review_start_ms=nudge_review['started_at_ms'] if nudge_review else None,
            nudge_review_end_ms=nudge_review['completed_at_ms'] if nudge_review else None,
            actual_reviewed_response=bool(nudge_review),
            new_finals_since_generation=sum(e['received_at_ms']>generation['started_at_ms'] and e['turn_id']!=initial_turn_id for e in events) if generation else 0,
            new_finals_since_initial_generation=sum(e['received_at_ms']>initial['started_at_ms'] and e['turn_id']!=initial_turn_id for e in events) if initial else 0,
            speech_events_after_render=sum(e.get('received_at_ms',0)>ack for e in run['events'] if e.get('event_type','').startswith('TRANSCRIPT')),
            screenshot=next((s['path'] for s in run['screenshots'] if s['display_id']==display['display_id']),None)))
    run['delivery_metrics']=rows
    run['feed_max_lateness_ms']=max(x['sent_ms']-x['planned_ms'] for x in run['feed'])
    run['transcript_events_during_requests']=sum(x['during_request'] for x in run['feed'])
    run['structural_positive_delivery']=any((r['exact_generated_message'] or r['actual_reviewed_response']) and r['new_finals_since_initial_generation']>0 and
        r['speech_events_after_render']>0 and r['screenshot'] and r['full_opportunity_to_dom_ms'] is not None and
        (run['condition']!='relevance_check' or (r['new_finals_since_generation']>0 and
         (r['relevance_check'] or {}).get('result',{}).get('verdict')=='KEEP')) for r in rows)


def run(out,fixture=False,paid=False):
    from playwright.sync_api import sync_playwright
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    protocol=json.loads(PROTOCOL_PATH.read_text(encoding='utf-8'));dump(out/'protocol.json',protocol)
    if not fixture and not paid:return
    options=dict(allow_paid_api=True,max_calls=6,model=protocol['model'],reasoning_effort='low',enable_search=False,context_enabled=True,deep_nudges=False)
    if fixture:
        with patch('src.ede.guided_reasoner.OpenAIReasoner',AuthoredProvider):reasoner=GuidedReasoner(**options)
    else:reasoner=GuidedReasoner(**options)
    capture=Capture(reasoner.provider);reasoner.provider=capture
    audit=dict(mode='AUTHORED_FIXTURE_NOT_MODEL_QUALITY' if fixture else 'REAL_FRESH_MODEL_BROWSER_DELIVERY',
        paid_calls=0,requests=0,audio=False,search=False,retries=0,archived_responses=False,
        render='ACTUAL_CUSTOMER_UI_DOM_AND_BROWSER_ACK_HEADLESS_EDGE',human_quality='PENDING',runs=[])
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        try:
            for condition in protocol['conditions']:
                page=browser.new_page(viewport={'width':1440,'height':1050});errors=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                try:
                    row=trial(protocol,condition,reasoner,capture,page,out)
                except Exception as error:
                    row=capture.run or dict(condition=condition)
                    row.update(status='FAILED',harness_error=str(error),browser_errors=errors)
                    audit['runs'].append(row);audit['requests']=capture.calls
                    audit['paid_calls']=0 if fixture else capture.calls; audit['status']='FAILED_NO_AUTOMATIC_RETRY'
                    dump(out/'audit.json',audit)
                    raise
                row['browser_errors']=errors
                analyze(row);audit['runs'].append(row);audit['requests']=capture.calls
                audit['paid_calls']=0 if fixture else capture.calls;dump(out/'audit.json',audit)
                print(json.dumps(dict(condition=condition,requests=len(row['requests']),total_calls=capture.calls,
                    delivered=len(row['delivery_metrics']),positive_delivery=row['structural_positive_delivery'])),flush=True)
                page.close()
        finally:browser.close()
    audit['status']='COMPLETED';dump(out/'audit.json',audit)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--out',type=Path,required=True)
    mode=parser.add_mutually_exclusive_group();mode.add_argument('--fixture',action='store_true');mode.add_argument('--allow-paid-api',action='store_true')
    args=parser.parse_args();run(args.out,args.fixture,args.allow_paid_api)
