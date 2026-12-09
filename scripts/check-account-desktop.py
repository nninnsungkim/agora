"""Exercise the hosted account path across two gateway processes with offline providers."""
from contextlib import ExitStack, contextmanager
from functools import partial
from multiprocessing import get_context
import os
from pathlib import Path
from secrets import token_urlsafe
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts/desktop')]
from playwright.sync_api import expect, sync_playwright
from src.beta_gateway import create_beta_server
from src.family import beta_runtime
from src.ede.guided_reasoner import GuidedReasoner
from src.timely_sessions import TimelySessions
from tests.ui_onboarding import finish_onboarding
from rehearsal import SampleCoach, SampleSocket, SampleSpeech, SampleWorkbench


class FossilSocket(SampleSocket):
    def send(self, data):
        super().send(data)
        if isinstance(data, str) and data.startswith('{'):
            self.words = ('Where would you put the fossil?',
                          'The museum. Everyone could see it there.')


class AccountCoach(SampleCoach):
    """Match the configured role, fast-card and review contracts with authored evidence."""
    supports_role_attribution = True
    supports_joint_live_state = True
    card = 'Who might still miss seeing the fossil at the museum?'
    review = 'How could someone who cannot visit the museum still see the fossil?'

    def request(self, packet, *, task, output_schema, **options):
        if task == 'SPEAKER_ATTRIBUTION':
            result = dict.fromkeys(output_schema['properties'])
            result['state_version'] = packet['state_version']
            result['speaker_assignments'] = [
                dict(turn_id=turn['turn_id'], speaker_id=turn['speaker_id'],
                     role='PARENT' if turn['text'].startswith('Where would') else 'CHILD', confidence='HIGH')
                for turn in packet['session_evidence'] if turn['speaker'] not in ('CHILD','PARENT')]
            return result
        if task == 'LIVE_CARD':
            result = dict.fromkeys(output_schema['properties'])
            child = next((turn for turn in reversed(packet['session_evidence'])
                          if turn['speaker'] == 'CHILD' and 'Everyone could see' in turn['text']), None)
            if child:
                result['card'] = dict(message=self.card, evidence_turn_ids=[child['turn_id']],
                                      kind='COUNTEREXAMPLE', practice='critical_thinking')
                if 'context_source_ids' in output_schema['properties']['card']['properties']:
                    result['card']['context_source_ids'] = []
            return result
        if task == 'DISCUSSION_SCOPE':
            result = {key:[] if spec.get('type')=='array' else None
                      for key,spec in output_schema['properties'].items()}
            return {**result, 'state_version':packet['state_version']}
        if task == 'SESSION_REVIEW':
            result = super().request(packet, task=task, output_schema=output_schema, **options)
            if result['revisit']:
                result['revisit']['message'] = self.review
            return result
        result = super().request(packet, task=task, output_schema=output_schema, **options)
        if task == 'LIVE_LEDGER' and 'prepared_investigation_id' in output_schema['properties']:
            result['prepared_investigation_id'] = None
        return result


def serve(directory, port, ready, stop):
    # Restore the real gateway, startup/onboarding, engine, jobs and persisted
    # family data. Only the paid services and public news fetch are substituted.
    # Exercise configured-account behavior without inheriting a usable credential.
    os.environ['OPENAI_API_KEY'] = 'offline-fixture'
    os.environ.pop('SONIOX_API_KEY', None)
    with ExitStack() as resources:
        def coach(**kwargs):
            return GuidedReasoner(provider=AccountCoach(), **{**kwargs, 'enable_search':False})
        def speech(**kwargs):
            adapter = SampleSpeech()
            adapter.connector = lambda *args, **opts: FossilSocket()
            return adapter
        resources.enter_context(patch.object(beta_runtime, 'GuidedReasoner', coach))
        resources.enter_context(patch.object(beta_runtime, 'SonioxLiveSpeech', speech))
        resources.enter_context(patch.object(beta_runtime, 'account_codex_runner', lambda **kw: SampleWorkbench()))
        resources.enter_context(patch.object(beta_runtime, 'LLMCompiler', lambda **kw: None))
        feed = TimelySessions(fetch=lambda: [])
        resources.callback(feed.close)
        server = resources.enter_context(create_beta_server('127.0.0.1', port, Path(directory),
            open_household=partial(beta_runtime.open_household, timely_sessions=feed, account_workbench=True),
            account_mode=True, allow_local_origin=True))
        server.set_origin(f'http://localhost:{server.server_port}')
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        ready.send(server.server_port)
        ready.close()
        try:
            stop.wait(180)
        finally:
            server.shutdown()
            worker.join()


@contextmanager
def running(directory, port):
    ctx = get_context('spawn')
    reader, writer = ctx.Pipe(duplex=False)
    stop = ctx.Event()
    process = ctx.Process(target=serve, args=(directory, port, writer, stop))
    process.start()
    writer.close()
    try:
        if not reader.poll(25):
            raise TimeoutError('Account gateway did not start.')
        yield reader.recv()
    finally:
        reader.close()
        stop.set()
        process.join(15)
        if process.is_alive():
            process.terminate()
            process.join()
        assert process.exitcode == 0


def api(page, path, payload):
    status, result = page.evaluate("""async ([path, data]) => {
        const res = await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},
            body:JSON.stringify(data)});
        return [res.status,await res.json()];
    }""", [path, payload])
    assert status == 200, (path, status, result.get('code'))
    return result


def sign_in(page, email, password):
    page.get_by_label('Parent email').fill(email)
    page.locator('input[type=password]').fill(password)
    page.get_by_role('button', name='Sign in', exact=True).click()


def test_client(pw, origin):
    browser = pw.chromium.launch(channel='msedge', headless=True,
        args=['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'])
    context = browser.new_context(permissions=['microphone'], locale='en-US',
                                  viewport={'width': 1200, 'height': 850})
    page = context.new_page()
    page.set_default_timeout(16000)
    page.goto(origin + '/account')
    return browser, page


def verify():
    email, password = 'parent@example.test', token_urlsafe(24)
    output = os.environ.get('AGORA_EDGE_SCREENSHOTS')
    screenshots = Path(output) if output else None
    if screenshots:
        screenshots.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='agora-account-edge-') as data, sync_playwright() as pw:
        with running(data, 0) as port:
            origin = f'http://localhost:{port}'
            browser, page = test_client(pw, origin)
            try:
                if screenshots:
                    expect(page.get_by_role('heading', name='Parent sign-in')).to_be_visible()
                    assert page.locator('.account-brand img').evaluate('(img) => img.decode().then(() => img.naturalWidth)') == 192
                    page.screenshot(path=str(screenshots/'account.png'))
                page.get_by_role('button', name='Create a parent account').click()
                page.get_by_label('Parent email').fill(email)
                page.locator('input[type=password]').fill(password)
                page.get_by_role('button', name='Create account', exact=True).click()
                page.get_by_role('button', name='I saved the code. Open Agora').click()
                flow = page.locator('#onboarding-flow')
                expect(flow.get_by_role('heading').first).to_be_visible()
                if flow.locator('[name=onboarding-age]').count():
                    finish_onboarding(page, 'Casey', 'Maya')
                else:
                    flow.locator('input[name=onboarding-child]').fill('Maya')
                    flow.get_by_role('checkbox').last.check()
                    flow.locator('button[type=submit]').click()
                expect(page.locator('#workbench-open')).to_be_visible()
                if screenshots:
                    expect(page.locator('.agora-session').first).to_be_visible()
                    assert page.locator('.app-header').evaluate("(header) => getComputedStyle(header).backgroundColor") == 'rgb(16, 36, 62)'
                    page.screenshot(path=str(screenshots/'family-home.png'))
                child = page.locator('#workbench-child').input_value()
                plan = api(page, '/family/plans/save', {'child_id':child,'starter':{'id':'EA247'}})['plan']
                page.locator('#workbench-open').click()
                page.get_by_role('textbox', name='What would you like to make?').fill('Build a bridge counter.')
                page.get_by_role('button', name='Send', exact=True).click()
                frame = page.frame_locator('iframe[title="Bridge counter"]')
                frame.get_by_role('button', name='Count').click()
                expect(frame.locator('#result')).to_have_text('8')
                if screenshots:
                    page.screenshot(path=str(screenshots/'child-workbench.png'))
                forbidden = page.evaluate("async()=> (await fetch('/family/library',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})).status")
                assert forbidden in (401,403)
                print('PASS registration, family setup, saved plan, sandboxed working project, child device boundary.', flush=True)
            finally:
                browser.close()
        with running(data, port):
            browser, page = test_client(pw, origin)
            try:
                sign_in(page, email, password)
                expect(page.locator('#workbench-open')).to_be_visible()
                assert page.locator('#workbench-child').input_value() == child
                assert api(page, '/family/plans/open', {'child_id':child,'plan_id':plan['plan_id'],
                           'version':plan['version']})['plan'] == plan
                page.locator('#workbench-open').click()
                page.get_by_role('button', name='Build a bridge counter.', exact=True).click()
                frame = page.frame_locator('iframe[title="Bridge counter"]')
                frame.get_by_role('button', name='Count').click()
                expect(frame.locator('#result')).to_have_text('8')
                print('PASS fresh browser + gateway restart, identical plan, reopened project still works.', flush=True)
                page.goto(origin + '/account')
                sign_in(page, email, password)
                page.locator('.agora-saved-plans button').filter(has_text=plan['title']).first.click()
                page.get_by_role('button', name='Start together', exact=True).click()
                page.locator('#recording-assent').check()
                latest_view = {}
                def remember_view(response):
                    if response.url.endswith('/session/view') and response.ok:
                        status = response.json().get('status', {})
                        latest_view.update(error=status.get('error'), reasons=status.get('reason_codes'))
                page.on('response', remember_view)
                page.locator('#start-recording').click()
                expect(page.locator('#turns')).to_contain_text('Everyone could see it there.', timeout=25000)
                try:
                    expect(page.locator('#coaching')).to_contain_text(AccountCoach.card, timeout=25000)
                except AssertionError:
                    print('Coaching job status:', latest_view, flush=True)
                    raise
                if screenshots:
                    page.screenshot(path=str(screenshots/'live-coaching.png'))
                    page.set_viewport_size({'width':480, 'height':850})
                    expect(page.get_by_text(AccountCoach.card, exact=True)).to_be_visible()
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
                    page.screenshot(path=str(screenshots/'live-coaching-480.png'))
                page.locator('#end').click()
                expect(page.locator('#session-review-content')).to_contain_text(AccountCoach.review, timeout=15000)
                if screenshots:
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
                    page.screenshot(path=str(screenshots/'review-480.png'))
                print('PASS saved plan → microphone capture → sample transcription → visible coaching → parent End → review.', flush=True)
            finally:
                browser.close()


if __name__ == '__main__':
    verify()
