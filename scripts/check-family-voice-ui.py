"""Actual Edge + production Soniox adapter/Governor; authored PCM/tokens/models.

Checks persistence and invalidation, not STT or educational model performance.
No microphone hardware or external provider is used.
"""
from contextlib import ExitStack, closing
import argparse
import json
from pathlib import Path
from secrets import token_hex
import sys
from tempfile import TemporaryDirectory
from threading import Thread

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import sync_playwright, expect
from tests.ui_onboarding import finish_onboarding, open_details
from src.family.companion import CompanionPilot
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from src.soniox_live import SonioxLiveSpeech
from tests.test_family_voice import VoiceCompilerFixture
from tests.test_research import Provider, response
from tests.test_soniox_coaching import fixture_reasoner
from tests.test_soniox_live import Socket, token

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'reports/family-voice-20261121/browser'
WORDS='I wonder if an invisible bridge could hold the moon.'
CORRECTED='I meant a paper telescope that shows the moon.'
MIC="""
export class BrowserMicrophone {
 constructor(onBuffer,_onEnded,options={}) {this.onBuffer=onBuffer;this.onLevel=options.onLevel;this.diagnostics={frames:0,fixture:true};}
 async start(){this.timer=setInterval(()=>{
  const data=new Int16Array(1600);data.fill(128);this.diagnostics.frames+=1600;
  this.onLevel?.(-35);this.onBuffer({data:data.buffer,channels:1,sampleRate:16000});
 },100);}
 async stop(){clearInterval(this.timer);}
}
"""


class StreamSocket(Socket):
    def __init__(self):
        super().__init__();self.audio_bytes=0
    def send(self,value):
        super().send(value)
        if not isinstance(value,bytes):return
        previous=self.audio_bytes;self.audio_bytes+=len(value)
        if previous<64000<=self.audio_bytes:
            self.messages.put(json.dumps(dict(tokens=[
                token('What makes you think that?','0',0,400,True),
                token(' '+WORDS,'1',450,900,True),dict(text='<end>',is_final=True)])))


def main(output=OUT):
    output.mkdir(parents=True,exist_ok=True)
    result=dict(mode='AUTHORED_FIXTURES_NOT_AI_QUALITY',actual_edge=True,
        actual_microphone=False,actual_soniox_requests=0,actual_model_requests=0,errors=[])
    with ExitStack() as stack:
        directory=Path(stack.enter_context(TemporaryDirectory()))
        vault=directory/'Vault';vault.mkdir()
        repo=stack.enter_context(closing(Repository('sqlite:///'+(directory/'family.db').as_posix(),initialize=True)))
        reasoner=fixture_reasoner()
        fact='A paper tube resists bending differently from a flat sheet.'
        search=Provider(raw=response(fact))
        reasoner.search_provider=search
        speech=SonioxLiveSpeech(allow_paid_api=True,key='fixture-not-a-key',audio_enabled=True,
                               connector=lambda *a,**k:StreamSocket())
        family=FamilyService(repo,'family-voice-browser',family_voice=True,transcribe=speech,reasoner=reasoner,
            compiler=VoiceCompilerFixture(),vault_path=str(vault),vault_child_id='browser-child')
        stack.callback(family.close)
        family.companion=CompanionPilot(family,'browser-child')
        family.worker.start()
        family.vault.start()
        key=token_hex(16)
        server=stack.enter_context(create_server('127.0.0.1',0,key,family.rehearsal))
        thread=Thread(target=server.serve_forever,kwargs={'poll_interval':.025},daemon=True);thread.start()
        stack.callback(thread.join,3);stack.callback(server.shutdown)
        playwright=stack.enter_context(sync_playwright())
        browser=playwright.chromium.launch(channel='msedge',headless=True);stack.callback(browser.close)
        page=browser.new_page(viewport={'width':1280,'height':960})
        page.on('pageerror',lambda error:result['errors'].append(str(error)))
        source=(ROOT/'web/library-audio.js').read_text(encoding='utf-8').replace('export class BrowserMicrophone','class DeviceMicrophone')
        page.route('**/library-audio.js',lambda route:route.fulfill(body=source+MIC,content_type='text/javascript'))
        base=f'http://127.0.0.1:{server.server_port}'
        page.goto(base+'/library?companion=1#local-key='+key)
        finish_onboarding(page, 'Avery', 'Robin')
        ideas=page.get_by_role('list',name='Ready to explore')
        choices=ideas.locator('.agora-review-link')
        expect(choices).to_have_count(3)
        def open_first_plan():
            choices.first.click()
            page.get_by_role('button',name='Start together',exact=True).click()

        assert 'Maya' not in page.locator('#companion-root').inner_text()
        open_first_plan()
        expect(page.locator('#recording-provider')).to_contain_text('saved to your family history')
        page.locator('#recording-assent').check();page.locator('#recording-coach').check()
        open_details(page.locator('#recording-extras'))
        expect(page.locator('#recording-knowledge')).to_be_visible()
        expect(page.locator('#recording-knowledge')).not_to_be_checked()
        page.get_by_role('button',name='Start recording',exact=True).click()
        expect(page.locator('#turns')).to_contain_text(WORDS,timeout=20000)
        expect(page.locator('#coaching')).to_contain_text('What would change your mind?',timeout=20000)
        page.screenshot(path=str(output/'1-live.png'))
        first=family.rehearsal.engine.state.session_id
        page.get_by_role('button',name='End conversation',exact=True).click()
        expect(ideas).to_contain_text('invisible bridge',timeout=15000)
        assert repo.session(family.family_id,first)['status']=='ENDED'
        assert family.rehearsal.engine is None
        sources=family.library()['sources']
        child=next(s for s in sources if s['subject_id']=='browser-child')
        assert child['text']==WORDS
        result.update(first_session_ended=True,stored_final_turns=len(sources),native_scores_preserved=child['data']['asr_confidence'] is None)
        page.screenshot(path=str(output/'2-next-question.png'))

        # A second actual session starts with history already assembled.
        open_first_plan()
        page.locator('#recording-assent').check()
        page.get_by_role('button',name='Start recording',exact=True).click()
        expect(page.locator('#recording-indicator')).to_have_text('Recording',timeout=15000)
        state=family.rehearsal.engine.state
        result['next_coaching_has_original_source']=any(s['id']==child['id'] and s['text']==WORDS for s in state.historical_evidence)
        assert result['next_coaching_has_original_source']
        page.get_by_role('button',name='End conversation',exact=True).click()
        expect(ideas).to_be_visible(timeout=10000)

        page.locator('[data-view="history"]').click()
        record=page.locator('#timeline .record').filter(has_text=WORDS)
        expect(record).to_have_count(1);record.click()
        page.get_by_role('textbox',name='Edit original record').fill(CORRECTED)
        page.get_by_role('button',name='Save correction',exact=True).click()
        expect(page.locator('#timeline')).to_contain_text(CORRECTED)
        page.locator('[data-view="companion"]').click()
        expect(ideas).to_contain_text('paper telescope',timeout=15000)
        expect(ideas).not_to_contain_text('invisible bridge')
        page.screenshot(path=str(output/'3-corrected-recommendation.png'))
        result['corrected_recommendation']=True

        page.locator('[data-view="history"]').click()
        page.locator('#timeline .record').filter(has_text=CORRECTED).click()
        page.once('dialog',lambda dialog:dialog.accept())
        page.get_by_role('button',name='Delete record',exact=True).click()
        expect(page.locator('#timeline')).not_to_contain_text(CORRECTED)
        page.locator('[data-view="companion"]').click()
        expect(ideas).not_to_contain_text('paper telescope',timeout=15000)
        family.vault.sync_once()
        for path in (vault/'Little Agora').rglob('*.md'):
            assert 'invisible bridge' not in path.read_text(encoding='utf-8')
            assert 'paper telescope' not in path.read_text(encoding='utf-8')
        assert not any(path.suffix.lower() in ('.pcm','.wav','.mp3','.webm','.ogg') for path in directory.rglob('*'))
        page.screenshot(path=str(output/'4-after-delete.png'))
        result.update(deletion_removed_recommendation=True,vault_corrected_and_deleted=True,no_audio_files=True)
        assert search.calls == []
        original_reason=reasoner.provider.reason
        def request_fact(snapshot):
            output=original_reason(snapshot)
            guidance=output.get('guidance')
            if guidance:
                output.update(guidance=None, learning_update=None)
                if snapshot['knowledge_context'].get('status') != 'AVAILABLE':
                    output['knowledge_request']=dict(question='How does tube shape affect bending?',
                        evidence_turn_ids=guidance['evidence_turn_ids'],time_sensitive=False)
            return output
        reasoner.provider.reason=request_fact
        open_first_plan()
        page.locator('#recording-assent').check()
        page.locator('#recording-coach').uncheck()
        expect(page.locator('#recording-knowledge')).to_be_disabled()
        page.locator('#recording-coach').check()
        expect(page.locator('#recording-knowledge')).not_to_be_checked()
        open_details(page.locator('#recording-extras'))
        page.locator('#recording-knowledge').check()
        page.get_by_role('button',name='Start recording',exact=True).click()
        source=page.get_by_role('link',name='Fixture Publisher · Open source')
        expect(source).to_be_visible(timeout=22000)
        expect(source).to_have_attribute('href','https://example.com/source')
        expect(page.get_by_text(fact,exact=True)).to_be_visible()
        engine=family.rehearsal.engine
        with engine.lock:
            assert not engine.state.display_history
        assert search.calls == ['How does tube shape affect bending?']
        result.update(knowledge_permission_default_off=True, reference_visible_without_card=True,
                      enabled_fixture_searches=len(search.calls), actual_web_searches=0)
        page.get_by_role('button',name='End conversation',exact=True).click()
        expect(ideas).to_be_visible(timeout=10000)
        expect(source).to_have_count(0)
        assert not result['errors']
    (output/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path, default=OUT)
    main(parser.parse_args().output)
