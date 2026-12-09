"""Bounded live-pipeline diagnosis with fictional text and fake audio.

Real model and browser delivery; injected Soniox tokens, never real recognition.
"""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sys
from threading import Thread
from time import monotonic
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import sync_playwright, expect
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.reasoner import ProviderError
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from src.soniox_live import SonioxLiveSpeech
from tests.test_soniox_live import Socket, token

LINES=[
    (1,'1',"Let's discuss a made-up case. Two countries want the same secret chip design. Is it ever okay for either country to steal it?"),
    (3,'2',"Only our country should be allowed. If they do it, that's wrong."),
    (9,'1',"What makes our country different?"),
    (12,'2',"Because we're us. I can't think of another reason. I keep coming back to that."),
    (17,'1',"I'm not sure how to help you test that rule."),
    (19,'2',"I still think being on our side is what makes it okay."),
]
CONTINUATION=[
    (26,'1',"Would it matter what they wanted to make with the design?"),
    (31,'2',"Maybe. A hospital and a weapon aren't the same. But I still want our side to win."),
    (37,'1',"Which matters more, what they make or how they get it?"),
    (42,'2',"I don't know. If they could just ask, I'd say ask. What if the answer is no?"),
    (48,'1',"Okay. What could our country offer them instead?"),
    (53,'2',"I wouldn't give them everything. Maybe part of it. I haven't worked that out."),
]

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--allow-paid-api',action='store_true')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--max-calls',type=int,choices=range(1,13),default=4)
    parser.add_argument('--continuing',action='store_true',help='Keep talking for a full minute, with additional turns after the original failure window.')
    args=parser.parse_args()
    if not args.allow_paid_api:parser.error('Paid coaching authorization required.')
    args.output.mkdir(parents=True,exist_ok=True)
    journal=args.output/'requests.jsonl'
    if journal.exists():parser.error('Existing run: never repeat paid calls implicitly.')
    reasoner=GuidedReasoner(allow_paid_api=True,max_calls=args.max_calls,context_enabled=True,enable_search=False)
    provider=reasoner.provider;provider.timeout=20
    original=provider.request
    with journal.open('x',encoding='utf-8') as log:
        run_started=monotonic()
        def save(row):
            row['run_elapsed_ms']=round((monotonic()-run_started)*1000)
            log.write(json.dumps(row,ensure_ascii=False)+'\n');log.flush();os.fsync(log.fileno())
        def request(snapshot,**options):
            if provider.calls>=provider.max_calls:raise ProviderError('CALL_BUDGET_EXHAUSTED')
            save(dict(event='DISPATCH',number=provider.calls+1,task=options.get('task','COACHING'),input=snapshot))
            try:
                result=original(snapshot,**options)
                save(dict(event='RESULT',number=provider.calls,output=result,telemetry=provider.telemetry[-1]))
                return result
            except Exception as error:
                save(dict(event='ERROR',number=provider.calls,error=str(error),telemetry=provider.telemetry[-1:]))
                raise
        provider.request=request
        speech=SonioxLiveSpeech(allow_paid_api=True,key='fixture-not-a-key',audio_enabled=True,connector=lambda *a,**k:Socket())
        speech.verified=True
        with closing(Repository('sqlite:///:memory:',initialize=True)) as repo:
            app=FamilyService(repo,'fictional-startup-check',transcribe=speech,reasoner=reasoner,recording_test=True)
            try:
                with create_server('127.0.0.1',0,'a'*32,app.rehearsal) as server:
                    thread=Thread(target=server.serve_forever,kwargs={'poll_interval':.025},daemon=True);thread.start()
                    try:
                        with sync_playwright() as pw:
                            browser=pw.chromium.launch(channel='msedge',headless=True,args=['--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream'])
                            page=browser.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                            page.goto(f'http://127.0.0.1:{server.server_port}/library?experience=1#local-key={"a"*32}')
                            page.get_by_role('button',name='Just start talking',exact=True).click()
                            page.locator('#recording-assent').check();page.locator('#recording-coach').check()
                            page.get_by_role('button',name='Start recording',exact=True).click()
                            expect(page.locator('#recording-indicator')).to_have_text('Recording',timeout=30000)
                            started=monotonic();next_line=0;observations=[];last=None;turn_receipts=[]
                            lines=LINES+CONTINUATION if args.continuing else LINES
                            duration=60 if args.continuing else 43
                            while monotonic()-started<duration:
                                elapsed=monotonic()-started
                                if next_line<len(lines) and elapsed>=lines[next_line][0]:
                                    _,speaker,words=lines[next_line]
                                    live=app.rehearsal.live
                                    end=max(1,live.frames//16-30)
                                    live.messages.put(dict(tokens=[token(words,speaker,max(0,end-500),end,True),dict(text='<end>',is_final=True)]))
                                    save(dict(event='FICTIONAL_TURN',index=next_line,at_ms=round(elapsed*1000),text=words))
                                    turn_receipts.append(dict(index=next_line,at_ms=round(elapsed*1000),session_ms=app.rehearsal.now(),text=words))
                                    next_line+=1
                                observed=dict(status=page.locator('#session-status').inner_text(),card=page.locator('#coaching').inner_text())
                                if observed!=last:
                                    observations.append(dict(at_ms=round(elapsed*1000),**observed));last=observed
                                    if app.rehearsal.engine.state.active_card:
                                        page.screenshot(path=str(args.output/'card-during-conversation.png'),full_page=True)
                                page.wait_for_timeout(100)
                            page.get_by_role('button',name='Stop recording',exact=True).click()
                            expect(page.locator('#recording-indicator')).to_have_text('Stopped',timeout=20000)
                            limit=monotonic()+25
                            while app.rehearsal.coaching_jobs.future and monotonic()<limit:page.wait_for_timeout(100)
                            page.screenshot(path=str(args.output/'browser.png'),full_page=True)
                            sid=app.rehearsal.engine.state.session_id
                            result=app.rehearsal.export_recording(sid)
                            result.update(evidence_type='REAL_LLM_SYNTHETIC_SONIOX_REAL_BROWSER',actual_audio=False,
                                observations=observations,browser_errors=errors,paid_calls=provider.calls,
                                call_cap=args.max_calls,turn_receipts=turn_receipts,continuing=args.continuing,
                                human_ratings=0,source_warning='Fictional text, fake audio device and injected tokens; no actual STT or physical microphone latency claim.')
                            result['display_delivery']=[dict(
                                display_id=c['display_id'],message=(c.get('guidance') or {}).get('message'),
                                delivery_timing=c.get('delivery_timing'),
                                later_turns=sum(t['session_ms']>c['rendered_at_ms'] for t in turn_receipts),
                                rendered_at_ms=c['rendered_at_ms'])
                                for c in result['coaching']['displays'] if c.get('rendered_at_ms') is not None]
                            (args.output/'result.json').write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf-8')
                            print(json.dumps(dict(calls=provider.calls,cards=len(result['coaching']['displays']),
                                rendered=sum(c.get('rendered_at_ms') is not None for c in result['coaching']['displays']),
                                errors=[d.get('error') for d in result['coaching']['decisions'] if d.get('error')],browser_errors=errors)),flush=True)
                            browser.close()
                    finally:server.shutdown();thread.join(3)
            finally:app.close()

if __name__=='__main__':main()
