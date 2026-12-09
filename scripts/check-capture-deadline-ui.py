"""Drive the shipping capture and review screens through an accelerated 900s boundary.

Real desktop browser and microphone worklet; injected audio device, Soniox socket,
model responses and sample counter. No external services, audio files or secrets.
"""
from contextlib import ExitStack, closing
import json
from pathlib import Path
import runpy
from secrets import token_hex
import sys
from threading import Thread
from time import monotonic

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import expect, sync_playwright
from src.family.companion import CompanionPilot
from src.family.companion_fixture import PILOT_CHILD, PILOT_FAMILY, seed_companion_fixture
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from src.soniox_live import SonioxLiveSpeech
from tests.test_soniox_coaching import fixture_reasoner
from tests.test_soniox_live import token
from tests.ui_onboarding import open_details


def exercise(browser, language):
    fixtures=runpy.run_path(str(Path(__file__).with_name('check-guided-pilot-ui.py')))
    reasoner=fixture_reasoner()
    reasoner.provider=fixtures['PilotProvider']()
    class BoundarySocket(fixtures['fixture']['MoonSocket']):
        def send(self,value):
            if value=='' and self.audio_bytes:
                self.tail=[token('One last thought.', '2', 899950,900000,True)]
            super().send(value)
    speech=SonioxLiveSpeech(allow_paid_api=True, key='fixture', audio_enabled=True,
        connector=lambda *args,**kwargs:BoundarySocket())
    with ExitStack() as stack:
        repo=stack.enter_context(closing(Repository('sqlite:///:memory:',initialize=True)))
        family=FamilyService(repo,PILOT_FAMILY,reasoner=reasoner,transcribe=speech,family_voice=True,guided_pilot=True)
        stack.callback(family.close)
        seed_companion_fixture(family)
        family.companion=CompanionPilot(family,PILOT_CHILD)
        family.set_language({'language':language})
        key=token_hex(16)
        server=stack.enter_context(create_server('127.0.0.1',0,key,family.rehearsal))
        worker=Thread(target=server.serve_forever,kwargs={'poll_interval':.025},daemon=True)
        worker.start();stack.callback(worker.join,3);stack.callback(server.shutdown)
        page=browser.new_page(viewport={'width':1100,'height':800})
        stack.callback(page.close)
        errors=[]
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.goto(f'http://127.0.0.1:{server.server_port}/library?companion=1#local-key={key}')
        copy=lambda text:page.evaluate("async text => (await import('/pilot-text.mjs')).ui(text)",text)
        page.set_viewport_size({'width':390,'height':844})
        open_details(page.locator('#memory-inbox'))
        page.locator('#memory-inbox-text').fill('Would the same rock make a deeper crater if it fell from higher up?'
            if language=='en' else '높은 곳에서 돌을 떨어뜨리면 더 깊은 구덩이가 생길까?')
        page.locator('#save-memory-input').click()
        expect(page.locator('#memory-inbox-status')).to_have_text(copy('Saved in the notebook.'))
        assert page.locator('#memory-inbox').evaluate('el=>el.scrollWidth<=el.clientWidth+1')
        page.locator('#memory-inbox summary').click()
        page.set_viewport_size({'width':1100,'height':800})
        page.locator('.agora-review-link').first.click()
        page.get_by_role('button',name=copy('Start together'),exact=True).click()
        page.locator('#recording-assent').check()
        page.locator('#recording-coach').set_checked(False)
        open_details(page.locator('#recording-extras'))
        page.locator('#recording-review').check()
        start=monotonic()
        page.locator('#start-recording').click()
        expect(page.locator('#turns')).to_contain_text(fixtures['fixture']['CLAIM'],timeout=20000)
        expect(page.locator('#star-child-turn')).to_be_visible(timeout=15000)
        page.locator('#star-child-turn').click()
        expect(page.locator('#star-child-turn')).to_have_text(copy('★ Thought saved'))
        with server.request_lock:
            family.rehearsal.live.frames=round(899.950*16000)
        expect(page.locator('#recording-indicator')).to_have_text(copy('Stopped'),timeout=20000)
        expect(page.locator('#speaker-continuity')).to_have_text(copy('The 15-minute recording is complete. End the conversation when you’re ready.'))
        expect(page.locator('#turns')).to_contain_text('One last thought.')
        assert family.rehearsal.phase=='live'
        page.locator('#end').click()
        expect(page.locator('#session-review')).to_be_visible()
        page.set_viewport_size({'width':390,'height':844})
        open_details(page.locator('#closing-line'))
        page.locator('#closing-text').fill('Next time I want to measure both routes.')
        page.locator('#save-closing').click()
        expect(page.locator('#closing-status')).to_have_text(copy('Saved in the notebook.'))
        review=page.locator('#session-review-content').get_by_role('button',name=copy('Change wording'))
        review.first.click()
        edit=page.locator('#session-review-content textarea:visible')
        edit.fill('Let the rover try the long route first next time.')
        page.get_by_role('button',name=copy('Save wording'),exact=True).click()
        expect(page.locator('#session-review-content')).to_contain_text(copy('Saved with this conversation.'))
        assert page.locator('#session-review').evaluate('el=>el.scrollWidth<=el.clientWidth+1')
        with page.expect_download() as download:
            page.locator('#save-reviewed-recording').click()
        export=json.loads(Path(download.value.path()).read_text(encoding='utf-8'))
        assert export['status']=='COMPLETE' and not export['client_error'] and not export['raw_audio_included'], export['status']
        assert [t['text'] for t in export['turns']].count('One last thought.')==1
        assert export['operations'][-1]['stop_reason']=='CAPTURE_LIMIT_REACHED'
        assert not errors,errors
        return dict(language=language,elapsed_seconds=round(monotonic()-start,2),frames_before_final_chunk=14399200,
                    final_source_end_ms=900000,status=export['status'],tail_occurrences=1,
                    parent_ended=True,review_visible=True,home_question=True,highlight=True,
                    closing_line=True,edited_review=True)

if __name__=='__main__':
    with sync_playwright() as pw:
        for channel in ('chrome','msedge'):
            browser=pw.chromium.launch(channel=channel,headless=True,args=[
                '--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream'])
            try:print(channel,browser.version,exercise(browser,'en' if channel=='chrome' else 'ko'),flush=True)
            finally:browser.close()
