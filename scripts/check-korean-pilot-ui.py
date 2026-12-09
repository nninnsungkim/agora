"""Run the Windows family pilot from an empty database to a reviewed voice session.

Real Edge, HTTP handlers, database, Soniox protocol adapter and Governor. All
audio packets and provider responses are authored, with no external connections.
"""
from contextlib import ExitStack, closing, contextmanager
import argparse
import json
from pathlib import Path
import re
import runpy
from secrets import token_hex
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from playwright.sync_api import expect, sync_playwright
from tests.ui_onboarding import finish_onboarding, open_details
from src.family.companion import CompanionPilot
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from src.soniox_live import SonioxLiveSpeech
from tests.test_soniox_coaching import FixtureProvider, fixture_reasoner
from tests.test_soniox_live import Socket, token

PARENT = '딱 한 가지 조건만 바꿀 수 있다면 뭘 바꾸고 싶어?'
CHILD = '나는 순서를 바꿔서 다시 해 보고 싶어.'
CARD = '순서를 바꾼 다음, 어떤 차이가 생기면 네 생각이 맞았다고 볼 수 있을까?'
REVIEW = '순서를 거꾸로 하면 결과가 얼마나 달라질까?'


class Stream(Socket):
    def __init__(self, configs, parent_words=None, child_words=None):
        super().__init__()
        self.received = 0
        self.configs = configs
        self.parent_words, self.child_words = parent_words, child_words

    def send(self, data):
        super().send(data)
        if isinstance(data, str) and data.startswith('{'):
            self.configs.append(json.loads(data))
        if isinstance(data, bytes):
            self.received += len(data)
            if self.received >= 64000 and not getattr(self, 'spoken', False):
                self.spoken = True
                self.messages.put(json.dumps(dict(tokens=[token(self.parent_words or PARENT, '0', 0, 400, True),
                    token(' '+(self.child_words or CHILD), '1', 500, 1250, True), dict(text='<end>', is_final=True)])))


class Provider(FixtureProvider):
    def __init__(self):
        super().__init__()
        self.seen = []

    def request(self, packet, *, task, **options):
        if task in ('SESSION_CREATION', 'COACHING', 'SESSION_REVIEW'):
            assert packet.get('language') == 'ko', (task, packet.keys())
            assert 'Korean' in options['prompt'], task
            self.seen.append(task)
        if task == 'SESSION_CREATION':
            prior = packet['previous_invitation']
            return dict(candidates=[dict(title='5분 동안 해 보는 ' + prior['title'],
                opening=prior['opening'], educational_opportunity='조건을 하나 바꾸고 어떤 차이가 나는지 비교해요.',
                session_guide=dict(minutes=5, materials=[], explore='아이에게 바꿔 보고 싶은 조건을 골라 달라고 해 보세요.',
                                   wrap_up='예상과 실제로 달라진 점을 하나 골라서 이야기해 보세요.'))])
        if task == 'SESSION_REVIEW':
            last = next(turn for turn in reversed(packet['transcript']) if turn['usable_evidence'] and turn['text']==CHILD)
            return dict(state_version=packet['state_version'], keep_doing=None, try_next_time=None,
                        revisit=dict(message=REVIEW, evidence_turn_ids=[last['turn_id']]))
        if task == 'COACHING' and 'guidance_stack' not in packet:
            return self.reason(packet)
        return super().request(packet, task=task, **options)

    def reason(self, packet):
        response = super().reason(packet)
        if response['guidance']:
            response['guidance']['message'] = CARD
        return response


@contextmanager
def family_window(pw, path, *, width=1440, guided_pilot=True, provider_factory=Provider,
                  parent_words=None, child_words=None, remote_tunnel=None, spoken_delivery=False,
                  microphone_fixture=None, local_tls=None, invite_code_entry=False, browser_context=None):
    with ExitStack() as stack:
        repo = stack.enter_context(closing(Repository('sqlite:///'+path.as_posix(), initialize=True)))
        configs = []
        speech = SonioxLiveSpeech(allow_paid_api=True, key='fixture', audio_enabled=True,
                                  connector=lambda *args, **kwargs: Stream(configs, parent_words, child_words))
        reasoner = fixture_reasoner()
        reasoner.spoken_delivery = spoken_delivery
        provider = reasoner.provider = provider_factory()
        if not guided_pilot:
            reasoner.delivery_interval_ms = 20_000
        family = stack.enter_context(closing(FamilyService(repo, 'pilot-test', reasoner=reasoner,
                                               transcribe=speech, family_voice=True, guided_pilot=guided_pilot,
                                               prepare_sessions=not guided_pilot)))
        family.companion = CompanionPilot(family, 'test-child')
        key = token_hex(16)
        from src.friend_invite import FriendInvite, PILOT_PAGE, INVITE_COOKIE
        invite = FriendInvite(600) if remote_tunnel or local_tls else None
        server = stack.enter_context(create_server('127.0.0.1', 0, key, family.rehearsal,
                                                    friend_invite=invite))
        if local_tls:
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(*local_tls)
            server.socket = tls.wrap_socket(server.socket, server_side=True)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        stack.callback(thread.join, 4)
        stack.callback(server.shutdown)
        base = f'{"https" if local_tls else "http"}://127.0.0.1:{server.server_port}'
        if remote_tunnel:
            tunnel_dir = Path(stack.enter_context(TemporaryDirectory(dir=path.parent)))
            base = stack.enter_context(remote_tunnel(server.server_port, tunnel_dir))
        if invite:
            invite.set_origin(base)
        browser_args = []
        if remote_tunnel:
            hostname = urlsplit(base).hostname
            # This Windows resolver can retain NXDOMAIN for newly minted URLs.
            # Resolve the relay's stable edge name and keep TLS/SNI on the real URL.
            response = subprocess.check_output(['curl.exe', '--silent', '--fail', '--max-time', '8',
                                                'https://dns.google/resolve?name=trycloudflare.com&type=A'])
            address = next((row['data'] for row in json.loads(response).get('Answer', [])
                            if row['type'] == 1), None)
            assert address, 'The new tunnel did not become visible in public DNS.'
            browser_args.append(f'--host-resolver-rules=MAP {hostname} {address}')
        if browser_context is None:
            browser = pw.chromium.launch(channel='msedge', headless=True, args=browser_args)
            stack.callback(browser.close)
            page = browser.new_page(viewport={'width':width, 'height':900}, ignore_https_errors=bool(local_tls))
        else:
            page = browser_context.new_page()
            stack.callback(page.close)
            page.set_viewport_size({'width':width, 'height':900})
        page.set_default_timeout(12000)
        errors = []
        entering_code = bool(invite and invite_code_entry)

        def check_response(response):
            path = response.url.removeprefix(base)
            if response.status >= 400 and not (entering_code and response.status == 403 and path == '/family/library'):
                errors.append(f'{response.status} {path}')

        page.on('pageerror', lambda exc: errors.append(str(exc)))
        page.on('response', check_response)
        page.on('request', lambda req: errors.append('external request') if not req.url.startswith(base) else None)
        mic = microphone_fixture or runpy.run_path(str(ROOT/'scripts/check-family-voice-ui.py'))['MIC']
        def fixture_microphone(route):
            if invite:
                source = (ROOT/'web/library-audio.js').read_text(encoding='utf-8')
                source = source.replace('export class BrowserMicrophone','class DeviceMicrophone')
                return route.fulfill(content_type='text/javascript', body=source+mic)
            response = route.fetch()
            assert response.ok
            source = response.text().replace('export class BrowserMicrophone','class DeviceMicrophone')
            route.fulfill(response=response, body=source+mic)
        page.route('**/library-audio.js', fixture_microphone)
        if invite:
            def status(path, origin, data, header):
                if local_tls:
                    name, value = header.split(': ', 1)
                    return str(page.request.post(base+path, data=data, headers={'Origin':origin, name:value}).status).encode()
                return subprocess.check_output(['curl.exe', '--silent', '--max-time', '10',
                    '--resolve', f'{hostname}:443:{address}', '--output', 'NUL', '--write-out', '%{http_code}',
                    '--header', f'Origin: {origin}', '--header', 'Content-Type: application/json',
                    '--header', header, '--data-binary', '@-', base+path], input=json.dumps(data).encode())

            deadline = monotonic() + 90
            response_status = status('/family/library', base, {}, f'X-Agora-Key: {key}')
            while response_status != b'403' and monotonic() < deadline:
                sleep(2)
                response_status = status('/family/library', base, {}, f'X-Agora-Key: {key}')
            assert response_status == b'403', response_status
            invitation_url = base + PILOT_PAGE
            if not invite_code_entry:
                invitation_url += '#invite=' + invite.secret
            for _ in range(3):
                page_status = page.goto(invitation_url).status
                if page_status == 200:
                    break
                sleep(2)
            assert page_status == 200, page_status
            if invite_code_entry:
                form = page.locator('#connection')
                expect(form).to_be_visible()
                assert invite.cookie is None
                assert page.reload().ok
                expect(form).to_be_visible()
                assert invite.cookie is None
                form.locator('#key').fill(invite.secret)
                with page.expect_response('**/pilot/accept') as accepted:
                    form.get_by_role('button').click()
                assert accepted.value.ok
                entering_code = False
            try:
                expect(page.locator('#onboarding:visible, #workspace:visible')).to_have_count(1, timeout=25_000)
            except AssertionError:
                print('Invitation browser diagnostics:', errors, page.locator('#error').inner_text(), flush=True)
                raise
            cookies = {cookie['name']:cookie for cookie in page.context.cookies()}
            cookie = cookies[INVITE_COOKIE]
            assert cookie['httpOnly'] and cookie['secure'] and cookie['sameSite'] == 'Strict'
            assert invite.secret not in page.url and not page.evaluate('document.cookie.includes("__Host-agora-pilot")')
            assert status('/family/library', 'https://other.example', {}, f'Cookie: {INVITE_COOKIE}={cookie["value"]}') == b'403'
            assert status('/pilot/accept', base, {'invite':invite.secret}, 'X-Test: Reuse') == b'403'
            assert page.reload().ok
            expect(page.locator('#onboarding:visible, #workspace:visible')).to_have_count(1, timeout=25_000)
        else:
            page.goto(base+'/library?companion=1#local-key='+key)
        try:
            yield page, family, provider, configs
        except Exception:
            print('Browser diagnostics:', errors, page.locator('body').inner_text()[:1400], flush=True)
            raise
        assert not errors, errors


def main(output, *, width=1440):
    output.mkdir(parents=True, exist_ok=True)
    result = dict(mode='AUTHORED_ASR_AND_MODEL_FIXTURES', paid_calls=0)
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        path = Path(directory)/'family.db'
        with family_window(pw, path, width=width) as (page, family, provider, _):
            language = page.locator('#family-language')
            expect(language).to_have_value('en')
            language.select_option('ko')
            expect(page.locator('html')).to_have_attribute('lang','ko')
            finish_onboarding(page, '도윤', '유나')
            choices = page.locator('.agora-review-link')
            expect(choices).to_have_count(3)
            labels = choices.evaluate_all("(nodes) => nodes.map(node => node.getAttribute('aria-label'))")
            assert all(re.search('[가-힣]', label.split(' — ')[-1]) for label in labels), labels
            result['recommendations'] = labels
            page.screenshot(path=str(output/'home.png'))
            choices.nth(1).click()
            original = page.locator('#plan-title').inner_text()
            open_details(page.locator('.agora-plan-editor'))
            page.get_by_role('textbox', name='어떻게 바꿀까요?', exact=True).fill('준비물 없이 5분으로 줄여 줘.')
            with page.expect_response('**/family/plans/revise') as changed:
                page.get_by_role('button', name='이렇게 바꾸기', exact=True).click()
            assert changed.value.ok, changed.value.text()
            expect(page.locator('#plan-title')).to_have_text('5분 동안 해 보는 ' + original)
            with page.expect_response('**/family/plans/save') as saved:
                page.get_by_role('button', name='계획 저장', exact=True).click()
            plan = saved.value.json()['plan']
            assert plan['brief']['language']=='ko' and plan['brief']['session_guide']['minutes']==5
            assert provider.seen == ['SESSION_CREATION']
            result['edited_plan'] = plan['title']
        with family_window(pw, path, width=width) as (page, family, provider, configs):
            expect(page.locator('#family-language')).to_have_value('ko')
            expect(page.locator('html')).to_have_attribute('lang','ko')
            page.locator('.agora-saved-plans').get_by_role('button', name=plan['title'], exact=True).click()
            page.get_by_role('button', name='함께 시작', exact=True).click()
            expect(page.locator('#plan-title:visible, #companion-recording-title:visible')).to_have_text(plan['title'])
            page.locator('#recording-assent').check()
            page.locator('#recording-coach').check()
            open_details(page.locator('#recording-extras'))
            page.locator('#recording-review').check()
            page.locator('#start-recording').click()
            expect(page.locator('#turns')).to_contain_text(CHILD, timeout=20000)
            expect(page.locator('#coaching')).to_contain_text(CARD, timeout=22000)
            assert configs[-1]['language_hints']==['ko'] and configs[-1]['language_hints_strict']
            assert family.rehearsal.engine.state.session_brief['saved_plan']['version']==plan['version']
            page.screenshot(path=str(output/'live.png'))
            page.locator('#end').click()
            review = page.locator('#session-review-content')
            expect(review).to_contain_text(REVIEW, timeout=16000)
            review.locator('summary').first.click()
            expect(review.locator('blockquote').first).to_contain_text(CHILD)
            page.screenshot(path=str(output/'review.png'))
            assert 'COACHING' in provider.seen and 'SESSION_REVIEW' in provider.seen, provider.seen
            with page.expect_response('**/recording/session/review/plan') as opened:
                review.get_by_role('button', name='이어서 할 대화 계획하기', exact=True).click()
            assert opened.value.ok, opened.value.text()
            expect(page.locator('.agora-plan-detail')).to_contain_text(REVIEW)
            open_details(page.locator('.agora-plan-editor'))
            expect(page.get_by_role('textbox', name='어떻게 바꿀까요?', exact=True)).to_be_visible()
            assert provider.seen.count('SESSION_REVIEW') == 1 and provider.seen.count('SESSION_CREATION') == 0
            with page.expect_response('**/family/plans/save') as saved_followup:
                page.locator('.agora-plan-detail').get_by_role('button', name='계획 저장', exact=True).click()
            follow_up = saved_followup.value.json()['plan']
            assert follow_up['opening']==REVIEW and len(follow_up['source_refs'])==1
            assert family.repo.source('pilot-test',follow_up['source_refs'][0]['source_id'])['text']==CHILD
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
            page.screenshot(path=str(output/'follow-up.png'))
            result['saved_follow_up'] = follow_up['opening']
            page.locator('[data-view="note"]').click()
            expect(page.locator('#voice-note')).to_be_hidden()
            original_note = '모래시계를 뒤집는 순서를 바꾸면 어떨까?'
            page.get_by_label('메모 내용', exact=True).fill(original_note)
            page.get_by_role('button', name='메모 저장', exact=True).click()
            expect(page.locator('#note-status')).to_have_text('메모를 저장했습니다.')
            page.locator('[data-view="history"]').click()
            history = page.locator('#history')
            expect(history.locator('h1')).to_have_text('가족 기록')
            history.locator('#timeline .record').filter(has_text=original_note).click()
            correction = page.get_by_label('원문 수정')
            correction.fill(original_note+' 방금 든 생각이야.')
            with page.expect_response('**/family/library'):
                history.get_by_role('button', name='새로고침', exact=True).click()
            expect(correction).to_have_value(original_note+' 방금 든 생각이야.')
            # An unsaved correction must never replace quoted evidence.
            expect(history.locator('#detail pre')).to_have_text(original_note)
            # Use the server's real pagination with one row, so the older spoken
            # turn is reachable through search but absent from the current page.
            page.route('**/family/library', lambda route: route.continue_(
                post_data=json.dumps(dict(route.request.post_data_json, limit=1))))
            history.get_by_role('button', name='새로고침', exact=True).click()
            expect(history.locator('#timeline .record')).to_have_count(1)
            history.locator('#question').fill('조건만')
            history.locator('#search button').click()
            with page.expect_response('**/family/source') as original_turn:
                history.locator('#search-results .record').filter(has_text=PARENT).click()
            assert original_turn.value.ok
            expect(history.locator('#detail pre')).to_have_text(PARENT)
            page.unroute('**/family/library')
            page.locator('[data-view="companion"]').click()
            page.locator('#family-language').select_option('en')
            expect(page.locator('html')).to_have_attribute('lang','en')
            expect(page.get_by_role('list', name='Ready to explore')).to_be_visible()
            result.update(card=CARD, review=REVIEW, evidence_turn=CHILD, app='Microsoft Edge on Windows',
                          preference_survived_restart=True, saved_plan_started=True, switched_to_english=True)
    (output/'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print('PASS: recommendation, edit, save, restart, speech, guidance, end, review, follow-up, switch back.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'.local/korean-pilot-ui')
    parser.add_argument('--width',type=int,default=1440)
    args = parser.parse_args()
    main(args.output, width=args.width)
