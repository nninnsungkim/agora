"""Recording UI integration check: synthetic device and injected xAI socket only.

No microphone hardware, external API, real transcript, or model-quality measurement.
Run from the repository root: python -B scripts/check-recording-ui.py
"""
from contextlib import closing
import argparse
from pathlib import Path
import sys
from threading import Thread

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import expect, sync_playwright
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from src.xai_live import XAILiveSpeech
from tests.test_xai_live import Socket

TOKEN = 'a' * 32


def check_soniox_browser(base,speech,coaching=False,reasoner=None,conundrum=False,experience=False,generated=False,own_topic=False):
    """Synthetic microphone and provider; validates UI, never recognition accuracy."""
    import json
    from tests.test_soniox_live import Socket as SonioxSocket,token
    class TrialSocket(SonioxSocket):
        def __init__(self):
            super().__init__([token('No, sixteen.','1',0,400,True),token(" Let's try it.",'2',450,900,True)])
            self.preview_sent=False;self.audio_bytes=0;self.finals_sent=False
        def send(self,value):
            super().send(value)
            if isinstance(value,bytes):self.audio_bytes+=len(value)
            if isinstance(value,bytes) and not self.preview_sent:
                self.preview_sent=True;self.messages.put(json.dumps(dict(tokens=[token('Six?','1',0,100)])))
            if coaching and self.audio_bytes>=64000 and not self.finals_sent:
                self.finals_sent=True
                self.messages.put(json.dumps(dict(tokens=self.tail+[dict(text='<end>',is_final=True)])))
                self.tail=[]
    with sync_playwright() as playwright:
        browser=playwright.chromium.launch(channel='msedge',headless=True,args=[
            '--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream'])
        page=browser.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        page.add_init_script('''window.testTracks=[];window.inputOptions=[];
          const original=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
          navigator.mediaDevices.getUserMedia=async options=>{
            inputOptions.push(options);const stream=await original(options);testTracks.push(...stream.getAudioTracks());return stream;
          };''')
        page.goto(f'{base}/library'+('?experience=1' if experience else '')+f'#local-key={TOKEN}')
        expect(page.get_by_role('heading',name='What would you like to explore?' if experience else 'Start a live conversation')).to_be_visible()
        if experience:
            assert page.evaluate('testTracks.length')==0
            expect(page.locator('#recording-form')).to_be_hidden()
            expect(page.locator('#conundrum-picker > section .session-recommendation')).to_have_count(3)
            output=Path('reports/short-session-candidates-20261114');output.mkdir(parents=True,exist_ok=True)
            page.screenshot(path=str(output/'entry.png'),full_page=True)
            page.set_viewport_size({'width':390,'height':844})
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            page.screenshot(path=str(output/'entry-mobile.png'),full_page=True)
            page.set_viewport_size({'width':1280,'height':950})
        expect(page.locator('#recording-provider')).to_contain_text('Soniox')
        if generated:
            page.get_by_label('What would you like to talk about?').fill('Why do boats float?')
            page.get_by_role('button',name='Create a session',exact=True).click()
            expect(page.locator('.conundrum-preview')).to_contain_text('The boat that cannot get bigger')
            expect(page.locator('.session-candidate')).to_have_count(3)
            expect(page.locator('.conundrum-preview .parent-guide')).to_have_count(3)
            expect(page.locator('#recording-form')).to_be_hidden()
            assert page.evaluate('testTracks.length')==0
            page.screenshot(path=str(output/'generated-preview-fixture.png'),full_page=True)
            page.get_by_role('button',name='Use this idea',exact=True).nth(1).click()
            expect(page.locator('.conundrum-chosen')).to_contain_text('YOUR CONVERSATION')
            expect(page.locator('.conundrum-chosen .parent-guide')).to_be_visible()
            expect(page.locator('#recording-form')).to_be_visible()
        elif own_topic:
            page.get_by_label('What would you like to talk about?').fill('We just want to talk about the book we finished.')
            page.get_by_role('button',name='Use my topic',exact=True).click()
            expect(page.locator('.conundrum-chosen')).to_contain_text('We just want to talk about the book we finished.')
            assert reasoner.provider.snapshots==[]
            assert page.evaluate('testTracks.length')==0
            expect(page.locator('#recording-form')).to_be_visible()
            page.screenshot(path=str(output/'own-topic.png'),full_page=True)
        elif conundrum:
            page.get_by_text('Browse conundrums',exact=True).click()
            page.locator('[data-conundrum-id="LA022"]').click()
            expect(page.locator('.conundrum-chosen')).to_contain_text('Two Tracks, One Story')
            if experience:
                expect(page.locator('#recording-form')).to_be_visible()
                page.screenshot(path=str(output/'ready.png'),full_page=True)
        elif experience:page.get_by_role('button',name='Just start talking',exact=True).click()
        start=page.get_by_role('button',name='Start recording',exact=True)
        start.click();assert page.evaluate('testTracks.length')==0
        page.get_by_label('Everyone taking part is an adult and agrees to send audio to Soniox for live transcription.').check()
        def rejected(*a,**k):
            socket=SonioxSocket();socket.messages.put(json.dumps(dict(error_code=401)));return socket
        speech.connector=rejected;start.click()
        expect(page.get_by_role('alert')).to_contain_text('Soniox needs')
        assert page.evaluate('testTracks.length')==0
        speech.connector=lambda *a,**k:TrialSocket()
        if coaching:
            page.locator('#recording-coach').check()
            check=reasoner.provider.check_connection
            reasoner.provider.check_connection=lambda:dict(enabled=False,message='Synthetic coaching connection blocked.')
            start.click()
            expect(page.get_by_role('alert')).to_contain_text('coaching connection blocked')
            assert page.evaluate('testTracks.length')==0
            reasoner.provider.check_connection=check
        if experience:page.locator('#recording-settings > summary').click()
        page.get_by_label('Reduce background noise using this device').check();start.click()
        expect(page.locator('#recording-indicator')).to_have_text('Recording',timeout=30000)
        expect(page.locator('#session-mode')).to_have_text('Soniox live transcription'+(' · Live coaching' if coaching else ''))
        if coaching:expect(page.locator('.coach-panel')).to_be_visible()
        else:expect(page.locator('.coach-panel')).to_be_hidden()
        expect(page.locator('#turns')).to_contain_text('Six?')
        assert page.evaluate('inputOptions[0].audio.noiseSuppression') is True
        expect(page.locator('#recording-clock')).to_have_text('0:01')
        if coaching:
            expect(page.locator('#coaching')).to_contain_text('What would change your mind?',timeout=10000)
            expect(page.locator('#coach-health-summary')).to_contain_text('1 cards displayed',timeout=5000)
            expect(page.locator('#recording-indicator')).to_have_text('Recording')
            expect(page.locator('#card-timing')).to_contain_text('final text to display confirmation',timeout=5000)
            if experience:page.screenshot(path=str(output/'live-synthetic-check.png'),full_page=True)
        page.get_by_role('button',name='Stop recording',exact=True).click()
        expect(page.locator('#recording-indicator')).to_have_text('Stopped',timeout=20000)
        expect(page.locator('#turns')).to_contain_text('No, sixteen.')
        expect(page.locator('#turns')).to_contain_text('Speaker 2')
        assert 'Six?' not in page.locator('#turns').inner_text()
        assert page.evaluate('testTracks.every(t=>t.readyState==="ended")')
        with page.expect_download() as download:page.get_by_role('button',name='Save conversation and coaching' if coaching else 'Save transcript for review').click()
        exported=json.loads(Path(download.value.path()).read_text())
        assert exported['status']=='COMPLETE' and exported['provider']=='SONIOX_STT_LIVE_SERVICE'
        assert exported['raw_audio_included'] is False and len(exported['turns'])==2
        if conundrum or generated or own_topic:
            brief=exported['session_brief']
            cid=brief.get('starter_id') or brief['conundrum_id']
            assert cid.startswith('SI_') if generated or own_topic else cid=='LA022'
            if generated or own_topic:
                assert brief['parent_request']==('Why do boats float?' if generated else 'We just want to talk about the book we finished.')
                assert 'competing_considerations' not in brief
                if own_topic:assert brief['opening'] is None
                if generated:
                    from tests.test_session_starters import draft
                    assert brief['opening']==draft()['candidates'][1]['opening']
                    assert brief['parent_brief'] is None
            if coaching:
                assert reasoner.provider.snapshots
                assert all((s['session_brief'].get('starter_id') or s['session_brief'].get('conundrum_id'))==cid for s in reasoner.provider.snapshots)
                assert all('twist' not in s['session_brief'] for s in reasoner.provider.snapshots)
                if generated:assert all(s['session_brief']['parent_brief']==brief['parent_brief'] for s in reasoner.provider.snapshots)
        assert exported['capture_diagnostics'][0]['requested_noise_suppression'] is True
        assert all(t['asr_confidence'] is None for t in exported['turns'])
        if coaching:
            assert exported['coaching']['displays'][0]['delivery_status']=='RENDER_CONFIRMED'
            assert exported['coaching']['health']['cards_displayed']==1
            assert exported['coaching']['displays'][0]['delivery_timing']['final_to_display_ms']>=0
            assert exported['browser_display_measurements']
            assert exported['coaching']['speaker_attributions']
            assert not exported['coaching']['pending']
        assert not errors,errors
        page.get_by_role('button',name='New conversation').click()
        if experience:
            expect(page.locator('#recording-form')).to_be_hidden()
            expect(page.locator('#conundrum-picker > section .session-recommendation')).to_have_count(3)
            expect(page.locator('#coaching')).to_be_empty()
        else:expect(start).to_be_visible()
        browser.close()
    print('PASS: synthetic Soniox UI: auth before microphone, consent, noise setting, revisable speakers/words, final drain, review export, cleared new conversation. Coaching='+str(coaching)+'. No paid calls or real recognition.')


def check_browser(base, speech, comparing=False, native=False):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='msedge', headless=True, args=[
            '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'])
        page = browser.new_page()
        errors, requests = [], []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('request', lambda request: requests.append(request.url))
        page.add_init_script('''
            window.testTracks = [];
            const openMicrophone = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
            navigator.mediaDevices.getUserMedia = async (...args) => {
                const media = await openMicrophone(...args);
                window.testTracks.push(...media.getAudioTracks());
                return media;
            };
        ''')
        page.goto(f'{base}/library#local-key={TOKEN}')
        expect(page.get_by_role('heading', name='Compare live transcription' if comparing else 'Start a live conversation')).to_be_visible()
        assert page.url == base+'/library'
        expect(page.locator('#recording-provider')).to_contain_text('xAI')
        start = page.get_by_role('button', name='Start recording', exact=True)
        assent = page.get_by_label('All participants are adults and agree to live transcription by xAI.')
        start.click()
        assert page.evaluate('window.testTracks.length') == 0
        assent.check()

        # Explicit false must block before getUserMedia and session creation.
        cloud = speech.xai if comparing else speech
        cloud.connector = lambda *a, **k: Socket('false')
        start.click()
        expect(page.get_by_role('alert')).to_contain_text('zero data retention')
        assert page.evaluate('window.testTracks.length') == 0
        assert base+'/start' not in requests

        # Missing header is allowed only by the explicit, adult console confirmation.
        cloud.connector = lambda *a, **k: Socket('UNKNOWN')
        start.click()
        expect(page.locator('#recording-indicator')).to_have_text('Recording',timeout=30000)
        expect(page.locator('#session-mode')).to_have_text('Same audio · xAI and Moonshine' if comparing else 'xAI live transcription')
        expect(page.locator('#recording-clock')).to_have_text('0:01')
        assert page.locator('#input-level').get_attribute('value') != '-80'
        assert requests.index(base+'/family/audio-readiness') < requests.index(base+'/start')
        assert base+'/stream/chunk' in requests
        page.get_by_role('button', name='Pause', exact=True).click()
        expect(page.get_by_role('button', name='Resume', exact=True)).to_be_enabled()
        expect(page.locator('#recording-indicator')).to_have_text('Paused')
        assert page.evaluate('window.testTracks.every(track => track.readyState === "ended")')
        page.get_by_role('button', name='Resume', exact=True).click()
        expect(page.locator('#recording-indicator')).to_have_text('Recording')
        assert page.evaluate('window.testTracks.length') == 2
        page.get_by_role('button', name='Stop recording', exact=True).click()
        expect(page.locator('#recording-indicator')).to_have_text('Stopped')
        expect(page.get_by_role('button',name='New conversation')).to_be_enabled()
        if comparing:
            expect(page.locator('#xai-transcript')).to_contain_text('A final idea.')
            expect(page.locator('#comparison-metrics')).to_contain_text('confirmed by matching hashes')
            expect(page.locator('#comparison-metrics')).to_contain_text('Finished')
            if not native:expect(page.locator('#moonshine-transcript')).to_contain_text('fixture')
            expect(page.locator('#session-layout')).to_be_hidden()
            expect(page.get_by_role('button',name='Save comparison results')).to_be_visible()
            assert not page.evaluate('document.documentElement.scrollWidth > innerWidth')
        else:
            expect(page.locator('#turns')).to_contain_text('A final idea.')
            expect(page.locator('#turns')).to_contain_text('Speaker 1')
        assert page.evaluate('window.testTracks.every(track => track.readyState === "ended")')
        page.get_by_role('button', name='New conversation').click()
        expect(start).to_be_visible()
        if comparing:
            assert speech.captures == []
            expect(page.locator('#xai-transcript')).to_be_empty()
            expect(page.locator('#moonshine-transcript')).to_be_empty()

            # Reproduce a failing Stop: the exported result must include failure,
            # rather than the last successful LISTENING snapshot.
            from tests.test_speech_comparison import Capture, Provider
            from src.speech_errors import SpeechUnavailable
            import json
            class FailedFinal(Capture):
                def finish(self):
                    raise SpeechUnavailable('fixture finalization failure',code='FIXTURE_FINAL_FAILED')
            class FailedFinalProvider(Provider):
                def open_capture(self,*args):return FailedFinal()
            local=speech.moonshine
            speech.moonshine=FailedFinalProvider()
            assent.check();start.click()
            expect(page.locator('#recording-indicator')).to_have_text('Recording')
            expect(page.locator('#recording-clock')).to_have_text('0:01')
            page.get_by_role('button',name='Stop recording',exact=True).click()
            expect(page.get_by_role('button',name='New conversation')).to_be_enabled()
            expect(page.locator('#comparison-error')).to_contain_text('FIXTURE_FINAL_FAILED')
            expect(page.locator('#comparison-metrics')).to_contain_text('Incomplete')
            with page.expect_download() as download:
                page.get_by_role('button',name='Save comparison results').click()
            exported=json.loads(Path(download.value.path()).read_text())
            assert exported['comparison_status']=='INCOMPLETE'
            assert exported['errors'][0]['code']=='FIXTURE_FINAL_FAILED'
            assert exported['client_error']
            page.get_by_role('button',name='New conversation').click()
            speech.moonshine=local

        page.evaluate('''() => {
            navigator.mediaDevices.getUserMedia = async () => {
                throw new DOMException('Microphone denied in test', 'NotAllowedError');
            };
        }''')
        assent.check()
        stream_count = requests.count(base+'/stream/start')
        start.click()
        expect(page.get_by_role('alert')).to_contain_text('Allow microphone access in Edge')
        expect(page.get_by_role('button', name='Resume', exact=True)).to_be_enabled()
        assert requests.count(base+'/stream/start') == stream_count
        assert not errors, errors
        assert all(url.startswith(base) for url in requests), requests
        browser.close()
    print('PASS: recording UI; retention gate before microphone, consent, PCM transport, pause/resume, final text, stop and permission denial. No external audio/model calls. Comparison='+str(comparing)+', native Moonshine='+str(native)+'. Synthetic microphone only; no ASR accuracy measurement.')


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--comparison',action='store_true')
    parser.add_argument('--native-moonshine',action='store_true')
    parser.add_argument('--soniox',action='store_true')
    parser.add_argument('--coaching',action='store_true',help='Injected coaching with the Soniox UI; never a real model call.')
    parser.add_argument('--conundrum',action='store_true',help='Select a starting challenge before the synthetic Soniox conversation.')
    parser.add_argument('--experience',action='store_true',help='Customer-shaped entry flow; still synthetic providers only.')
    parser.add_argument('--generated',action='store_true',help='Inject a generated scenario fixture, preview, then start coaching.')
    parser.add_argument('--own-topic',action='store_true',help='Use an unchanged parent topic with no generation before coaching.')
    args=parser.parse_args()
    if args.coaching and not args.soniox:parser.error('--coaching requires --soniox')
    if args.conundrum and not args.soniox:parser.error('--conundrum requires --soniox')
    if args.generated and not (args.experience and args.coaching):parser.error('--generated requires --experience --coaching --soniox')
    if args.own_topic and not (args.experience and args.coaching):parser.error('--own-topic requires --experience --coaching --soniox')
    speech = XAILiveSpeech(allow_paid_api=True, key='fixture-not-a-key',
                          audio_enabled=True, console_zdr_confirmed=True)
    if args.soniox:
        from src.soniox_live import SonioxLiveSpeech
        speech=SonioxLiveSpeech(allow_paid_api=True,key='fixture-not-a-key',audio_enabled=True)
    if args.comparison:
        from src.speech_comparison import ComparisonSpeech
        from src.moonshine_live import MoonshineSpeech
        from tests.test_speech_comparison import Provider
        speech=ComparisonSpeech(speech,MoonshineSpeech() if args.native_moonshine else Provider())
    with closing(Repository('sqlite:///:memory:', initialize=True)) as repo:
        reasoner=None
        if args.coaching:
            from tests.test_soniox_coaching import fixture_reasoner
            reasoner=fixture_reasoner()
            if args.generated:
                from tests.test_session_starters import draft
                from copy import deepcopy
                original_request=reasoner.provider.request
                def request(value,**options):
                    if options.get('task')=='SESSION_CREATION':
                        return draft()
                    return original_request(value,**options)
                reasoner.provider.request=request
        app = FamilyService(repo, 'recording-ui-fixture', transcribe=speech, reasoner=reasoner, recording_test=True)
        with create_server('127.0.0.1', 0, TOKEN, app.rehearsal) as server:
            thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .025}, daemon=True)
            thread.start()
            try:
                if args.soniox:check_soniox_browser(f'http://127.0.0.1:{server.server_port}',speech,args.coaching,reasoner,args.conundrum,args.experience,args.generated,args.own_topic)
                else:check_browser(f'http://127.0.0.1:{server.server_port}', speech,args.comparison,args.native_moonshine)
            finally:
                server.shutdown()
                thread.join(timeout=3)
                app.close()
