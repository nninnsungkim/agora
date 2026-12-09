"""Edge regression for the companion consent boundary and isolated live path.

The selected opening and both speech responses are authored fixtures. The
browser uses a synthetic microphone. No microphone hardware or provider calls.
"""
from contextlib import ExitStack, closing
from argparse import ArgumentParser
import json
from pathlib import Path
from secrets import token_hex
import sys
from threading import Event, Thread

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import expect, sync_playwright
from tests.ui_onboarding import open_details

from src.family.companion import CompanionPilot
from src.family.companion_fixture import MAP_EVIDENCE, MAP_OPENING, PILOT_CHILD, PILOT_FAMILY, seed_companion_fixture
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from src.soniox_live import SonioxLiveSpeech
from tests.test_session_starters import Provider
from tests.test_soniox_coaching import fixture_reasoner
from tests.test_parent_chat import ModelFixture as ChatFixture
from tests.test_soniox_live import Socket, token


PARENT_REQUEST = 'Lunar eclipses, but no textbook angle'
OPENINGS = [
    dict(title='The night the Moon changes', opening='If the Moon darkened while you were biking home, what would you look at to tell whether it was passing behind clouds?', session_guide=None, educational_opportunity=None),
    dict(title='A shadow you can map', opening='Put a ball in front of a lamp. Where could a marble go to disappear from the light?',
         educational_opportunity='Decide how to move the objects to check where the shadow falls.',
         session_guide=dict(minutes=8, materials=['Lamp', 'Ball', 'Marble'],
             explore='Have the child choose the marble’s first position. If it is dark, let them move only the ball and watch what changes.',
             wrap_up='Swap roles. The child arranges the objects and asks you to predict where the shadow falls.')),
    dict(title='Two towns watching', opening='Two friends are on opposite sides of Earth. What would you draw to work out whether both can see the eclipse?', session_guide=None, educational_opportunity=None),
]
PARENT_WORDS = 'Could the ball cast a shadow there?'
LEARNER_WORDS = 'I can move the marble until the bright part disappears.'
RESUMED_CHILD = 'This time I want to move only the lamp.'
RESUMED_PARENT = 'Show me where it was before.'
CARD = 'What would change your mind?'
UNVERIFIED = 'The old investigation should stay off screen.'


class TrialSocket(Socket):
    """Send native-confidence partial and final Soniox events from fake PCM."""

    def __init__(self, allow_first_finals):
        super().__init__()
        self.audio_bytes = 0
        self.allow_first_finals = allow_first_finals
        self.first_finals_sent = False
        self.pause_at_byte = None
        self.resumed_words_sent = False

    def send(self, value):
        super().send(value)
        if not isinstance(value, bytes):
            if value and json.loads(value).get('type') == 'finalize':
                self.pause_at_byte = self.audio_bytes
                self.messages.put(json.dumps(dict(tokens=[dict(text='<fin>', is_final=True)])))
            return
        previous = self.audio_bytes
        self.audio_bytes += len(value)
        if not previous:
            self.messages.put(json.dumps(dict(tokens=[token('Could', '1', 0, 100)])))
        if not self.first_finals_sent and self.audio_bytes >= 64000 and self.allow_first_finals.is_set():
            self.first_finals_sent = True
            self.messages.put(json.dumps(dict(tokens=[
                token(PARENT_WORDS, '1', 0, 400, True),
                token(' ' + LEARNER_WORDS, '2', 450, 900, True),
                dict(text='<end>', is_final=True),
            ])))
        if (self.pause_at_byte is not None and not self.resumed_words_sent
                and self.audio_bytes - self.pause_at_byte >= 32000):
            self.resumed_words_sent = True
            start = self.pause_at_byte // 32
            self.messages.put(json.dumps(dict(tokens=[
                token(RESUMED_CHILD, '2', start, start + 420, True),
                token(' ' + RESUMED_PARENT, '1', start + 450, start + 900, True),
                dict(text='<end>', is_final=True),
            ])))


def main(screenshot=None, session_actions=None):
    sockets = []
    allow_first_finals = Event()

    def fixture_connect(*args, **kwargs):
        socket = TrialSocket(allow_first_finals)
        sockets.append(socket)
        return socket

    key = token_hex(16)
    with ExitStack() as stack:
        family_repo = stack.enter_context(closing(Repository('sqlite:///:memory:', initialize=True)))
        adult_repo = stack.enter_context(closing(Repository('sqlite:///:memory:', initialize=True)))
        reasoner = fixture_reasoner()
        chat_fixture = ChatFixture()
        chat_fixture.output['answer'] = 'Try moving the marble around the edge and have them predict where the light returns.'
        coaching_request = reasoner.provider.request
        def fixture_request(packet, *, task, **options):
            if task == 'PARENT_CHAT':
                return chat_fixture.request(packet, task=task, **options)
            return coaching_request(packet, task=task, **options)
        reasoner.provider.request = fixture_request
        speech = SonioxLiveSpeech(allow_paid_api=True, key='fixture-not-a-key',
                                  audio_enabled=True, connector=fixture_connect)
        family = FamilyService(family_repo, PILOT_FAMILY)
        stack.callback(family.close)
        adult = FamilyService(adult_repo, 'isolated-audio-fixture',
                              transcribe=speech, reasoner=reasoner, recording_test=True)
        stack.callback(adult.close)
        seed_companion_fixture(family)
        generator = Provider()
        generator.result = dict(candidates=OPENINGS)
        family.rehearsal.session_starters.provider = generator
        family.companion = CompanionPilot(family, PILOT_CHILD, recording=adult.rehearsal)
        family.companion.inbox({})
        before = {(row['id'], row['revision']) for row in family.library()['sources']}
        server = stack.enter_context(create_server('127.0.0.1', 0, key, family.rehearsal,
                                                   recording=adult.rehearsal))
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .025}, daemon=True)
        thread.start()
        try:
            base = f'http://127.0.0.1:{server.server_port}'
            if session_actions is None:
                check_edge(base, key, generator, reasoner, family, adult, sockets, allow_first_finals, screenshot)
            else:
                session_actions.write_text(json.dumps(check_session_actions(base, key, adult), indent=2),
                                           encoding='utf-8')
        finally:
            server.shutdown()
            thread.join(timeout=3)
        assert any(socket.audio_bytes for socket in sockets)
        assert not adult_repo.status(adult.family_id)['consent']
        assert before == {(row['id'], row['revision']) for row in family.library()['sources']}
    if session_actions is None:
        print('PASS: selected opening, first follow-up, live card handoff, private chat, pause with zero PCM, '
              'resumed speaker IDs and roles, retirement without restarting, and export in Edge (authored providers).')
    else:
        print('PASS: real Edge reload and simulated device loss paused the same session; only the parent ended it.')


def check_edge(base, key, generator, reasoner, family, adult, sockets, allow_first_finals, screenshot=None):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='msedge', headless=True, args=[
            '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream',
        ])
        page = browser.new_page(viewport={'width': 1366, 'height': 768})
        requests, errors = [], []
        page.on('request', lambda request: requests.append(request.url))
        page.on('pageerror', lambda error: errors.append(str(error)))
        view_url = base + '/recording/session/view'
        stage = 'hold-initial'

        def staged_view(route):
            response = route.fetch()
            if not response.ok:
                route.fulfill(response=response)
                return
            value = response.json()
            card = value.get('presentation', {}).get('card')
            if card:
                value['verify_scheduled_display'] = True
                card['scheduled_talking_point'] = True
                verified_id = route.request.post_data_json.get('verify_display_id')
                if stage == 'release' and verified_id == card['display_id']:
                    value['verified_display_id'] = verified_id
                elif stage == 'hold-replacement':
                    card.update(display_id='unverified-replacement', delivery_status='ISSUED')
                    card['guidance']['message'] = UNVERIFIED
                elif stage == 'retire':
                    value['presentation']['card'] = None
            route.fulfill(response=response, json=value)

        def is_verification(response):
            return response.url == view_url and bool(response.request.post_data_json.get('verify_display_id'))

        page.route(view_url, staged_view)
        page.add_init_script("""
            window.testTracks = [];
            window.testCoachingMessages = [];
            window.addEventListener('DOMContentLoaded', () => {
                new MutationObserver(records => {
                    for (const record of records) {
                        for (const node of record.addedNodes) {
                            if (node instanceof Element && node.dataset.guidanceMessage) {
                                window.testCoachingMessages.push(node.dataset.guidanceMessage);
                            }
                        }
                    }
                }).observe(document.getElementById('coaching'), { childList: true });
            });
            const getMedia = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
            navigator.mediaDevices.getUserMedia = async (...args) => {
                if (window.denyNextMic) {
                    window.denyNextMic = false;
                    throw new DOMException('Fixture microphone permission denied', 'NotAllowedError');
                }
                const stream = await getMedia(...args);
                window.testTracks.push(...stream.getAudioTracks());
                return stream;
            };
        """)
        page.goto(base + '/library?companion=1#local-key=' + key)
        invite = page.get_by_role('list', name='Ready to explore')
        expect(invite).to_contain_text(MAP_OPENING)
        expect(invite.get_by_role('link', name='Review & save — ', exact=False)).to_have_count(3)
        assert not generator.calls
        page.get_by_role('textbox', name='Your topic').fill(PARENT_REQUEST)
        open_details(page.locator('.agora-planning-settings'))
        page.get_by_role('button', name='Suggest openings').click()
        expect(invite.get_by_role('link', name='Review & save — ', exact=False)).to_have_count(3)
        for candidate in OPENINGS:
            expect(invite).to_contain_text(candidate['opening'])

        (packet, kwargs), = generator.calls
        assert kwargs['task'] == 'SESSION_CREATION'
        assert packet['parent_request'] == PARENT_REQUEST
        relevant = family._starter_context(PILOT_CHILD, PARENT_REQUEST)
        assert packet.get('child_context', []) == [{key: row[key] for key in ('record_kind','text','basis')} for row in relevant]
        assert 'previous_invitation' not in packet
        assert MAP_OPENING not in str(packet)
        assert reasoner.provider.snapshots == []

        chosen = OPENINGS[1]
        invite.get_by_role('link', name='Review & save — '+chosen['title'], exact=True).click()
        with page.expect_response(base + '/recording/prepare') as prepared:
            page.get_by_role('button', name='Start together', exact=True).click()
        expect(page.locator('#companion-recording-starting-point')).to_contain_text(chosen['opening'])
        expect(page.locator('#companion-recording-starting-point').get_by_text('Start here', exact=True)).to_be_visible()
        opening_plan = prepared.value.json()['opening_guide']
        assert opening_plan['opening'] == chosen['opening']
        assert opening_plan['follow_up']
        expect(page.locator('#companion-recording-follow-up')).to_contain_text(opening_plan['follow_up'])
        guide = page.locator('#companion-recording-guide')
        guide.get_by_text('Session guide · about 8 min', exact=True).click()
        expect(guide.get_by_text(chosen['session_guide']['wrap_up'], exact=True)).to_be_visible()
        expect(page.locator('#companion-recording-controls')).to_be_visible()
        expect(page.locator('#session-participants')).to_be_hidden()
        assert not page.locator('#recording-settings').evaluate('(node) => node.open')
        expect(page.locator('#recording-form')).to_be_visible()
        assert page.locator('#start-recording').evaluate(r"""button => {
            const luminance = rgb => {
                const [r,g,b] = rgb.match(/[\d.]+/g).slice(0,3).map(value => {
                    const v = Number(value) / 255;
                    return v <= .04045 ? v/12.92 : ((v+.055)/1.055)**2.4;
                });
                return .2126*r + .7152*g + .0722*b;
            };
            const style = getComputedStyle(button);
            const a = luminance(style.color), b = luminance(style.backgroundColor);
            return (Math.max(a,b)+.05)/(Math.min(a,b)+.05) >= 4.5;
        }""")
        expect(page.locator('.recording-controls')).not_to_have_css('backdrop-filter', 'none')
        if screenshot:
            screenshot.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(screenshot.with_name(screenshot.stem + '-setup' + screenshot.suffix)))
        assent = page.locator('#recording-assent')
        coach = page.locator('#recording-coach')
        expect(assent).not_to_be_checked()
        expect(coach).not_to_be_checked()
        assert page.evaluate('testTracks.length') == 0
        assert base + '/recording/family/audio-readiness' not in requests
        assert base + '/recording/start' not in requests
        assert not family.rehearsal.engine and not adult.rehearsal.engine
        assert prepared.value.ok
        rejected = page.request.post(base + '/recording/start', headers={'X-Agora-Key': key}, data=dict(
            input_kind='ADULT_AUDIO', adult_script_consent=False, share_recording_transcript=True,
            starter=dict(id=prepared.value.json()['starter_id']),
        ))
        assert rejected.status == 400 and 'all adults agree' in rejected.json()['error']
        assert not adult.rehearsal.engine

        page.evaluate('window.denyNextMic = true')
        assent.check()
        coach.check()
        page.locator('#start-recording').click()
        expect(page.get_by_role('alert')).to_contain_text('Allow microphone access in Edge')
        assert adult.rehearsal.engine.state.controls['paused']
        assert requests.count(base + '/recording/prepare') == 1
        assert base + '/recording/stream/start' not in requests
        assert page.evaluate('testTracks.length') == 0

        page.get_by_role('button',name='Resume',exact=True).click()
        expect(page.locator('#recording-indicator')).to_have_text('Recording', timeout=15000)
        expect(page.locator('#session-mode')).to_have_text('Soniox live transcription · Live coaching')
        launch = page.locator('.lc-opening')
        expect(launch.get_by_role('heading', name='Start here', exact=True)).to_be_visible()
        expect(launch).to_contain_text(chosen['opening'])
        expect(launch).to_contain_text(opening_plan['follow_up'])
        expect(page.locator('#coaching')).to_be_empty()
        assert not reasoner.provider.snapshots
        assert base + '/recording/guidance/rendered' not in requests
        if screenshot:
            screenshot.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(screenshot.with_name(screenshot.stem + '-start' + screenshot.suffix)))
        allow_first_finals.set()
        expect(page.locator('#turns')).to_contain_text(LEARNER_WORDS, timeout=5000)
        expect(page.locator('#turns')).to_contain_text('Speaker 2')
        expect(page.locator('#conversation-transcript')).to_have_attribute('open', '')
        assert page.locator('#turns .session-turn').count() >= 2
        page.locator('#turns .session-turn').last.evaluate("(node) => window.testUnchangedTurn = node")
        assert page.wait_for_event('response', predicate=is_verification, timeout=10000).ok
        expect(page.locator('#coaching')).to_be_empty()
        assert base + '/recording/guidance/rendered' not in requests
        expect(launch).to_be_hidden()
        stage = 'release'
        expect(page.locator('#coaching')).to_contain_text(CARD, timeout=10000)
        expect(launch).to_be_hidden()
        flow, center, chat = [page.locator(selector) for selector in ('.lc-flow', '.lc-center', '.lc-chat')]
        for panel in (flow, center, chat):
            expect(panel).to_be_visible()
        left, middle, right = [panel.bounding_box() for panel in (flow, center, chat)]
        assert left['x'] < middle['x'] < right['x'] and max(left['y'],middle['y'],right['y']) - min(left['y'],middle['y'],right['y']) < 2
        expect(page.locator('.lc-knowledge')).to_have_count(0)
        assert flow.locator('slot[name="transcript"]').evaluate(
            '(slot) => slot.assignedElements()[0].contains(document.getElementById("turns"))')
        expect(page.locator('#turns .session-turn').filter(has_text=LEARNER_WORDS)).to_have_count(1)
        expect(flow.get_by_text(LEARNER_WORDS, exact=True)).to_have_count(0)
        with page.expect_response(base + '/recording/session/chat') as invitation:
            chat.get_by_role('button', name='Help them ask a question').click()
        assert invitation.value.ok
        expect(chat).to_contain_text('How could I help my child ask the next question?')
        expect(page.locator('#turns')).not_to_contain_text('How could I help my child ask the next question?')
        question = 'How could I help without moving the marble for them?'
        composer = chat.get_by_role('textbox', name='Message to Agora')
        composer.fill(question)
        with page.expect_response(base + '/recording/session/chat') as reply:
            composer.press('Enter')
        assert reply.value.ok
        expect(chat).to_contain_text('predict where the light returns')
        expect(page.locator('#turns')).not_to_contain_text(question)
        if screenshot:
            screenshot.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(screenshot))
        expect(center).not_to_have_css('backdrop-filter', 'none')
        page.emulate_media(forced_colors='active')
        expect(center).to_have_css('backdrop-filter', 'none')
        expect(page.locator('#coaching')).to_contain_text(CARD)
        page.emulate_media(forced_colors='none')
        page.set_viewport_size({'width': 390, 'height': 844})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert center.bounding_box()['y'] < flow.bounding_box()['y']
        page.set_viewport_size({'width': 1366, 'height': 768})
        page.get_by_text('Diagnostics', exact=True).click()
        expect(page.locator('#coach-health-summary')).to_contain_text('1 cards displayed', timeout=5000)
        assert page.locator('#turns .session-turn').last.evaluate("(node) => node === window.testUnchangedTurn")
        assert base + '/recording/stream/chunk' in requests
        assert requests.index(base + '/recording/family/audio-readiness') < requests.index(base + '/recording/start')
        assert requests.index(base + '/recording/start') < requests.index(base + '/recording/stream/start')
        assert base + '/start' not in requests
        assert len(reasoner.provider.snapshots) >= 2
        for packet in reasoner.provider.snapshots:
            assert packet['session_brief']['opening'] == chosen['opening']
            assert packet['session_brief']['title'] == chosen['title']
            assert packet['session_brief']['session_guide'] == chosen['session_guide']
            assert not packet.get('family_context')
            assert MAP_EVIDENCE not in str(packet)

        stage = 'hold-replacement'
        verification = page.wait_for_event('response', predicate=is_verification, timeout=10000)
        assert verification.request.post_data_json['verify_display_id'] == 'unverified-replacement'
        expect(page.locator('#coaching')).to_contain_text(CARD)
        expect(chat).to_contain_text(question)
        assert 'Georgia' not in page.locator('#coaching .talking-point-lead').evaluate('(node) => getComputedStyle(node).fontFamily')
        expect(page.locator('#coaching')).not_to_contain_text(UNVERIFIED)
        stage = 'retire'
        expect(page.locator('#coaching')).to_be_empty()
        expect(launch).to_be_hidden()
        assert page.evaluate('window.testCoachingMessages') == [CARD]
        # The browser microphone stops, while a single Soniox diarization context survives.
        page.get_by_role('button', name='Pause', exact=True).click()
        expect(page.locator('#recording-indicator')).to_have_text('Paused')
        expect(page.locator('#speaker-continuity')).to_contain_text('Microphone off.')
        expect(page.get_by_role('button', name='Resume', exact=True)).to_be_enabled()
        expect(launch).to_be_hidden()
        active_sockets = [socket for socket in sockets if socket.audio_bytes]
        assert len(active_sockets) == 1
        provider = active_sockets[0]
        assert provider.pause_at_byte is not None and not provider.closed
        assert page.evaluate('testTracks.length > 0 && testTracks.every(t => t.readyState === "ended")')
        silent_byte_count = provider.audio_bytes
        chunk_url = base + '/recording/stream/chunk'
        paused_chunks = requests.count(chunk_url)
        # Let two actual view polls complete while the user's microphone is off.
        for _ in range(2):
            page.wait_for_event('response', predicate=lambda r: r.url == view_url)
        assert requests.count(chunk_url) == paused_chunks and provider.audio_bytes == silent_byte_count
        page.get_by_role('button', name='Resume', exact=True).click()
        expect(page.locator('#recording-indicator')).to_have_text('Recording', timeout=10000)
        expect(page.locator('#turns')).to_contain_text(RESUMED_CHILD, timeout=10000)
        expect(page.locator('#turns')).to_contain_text(RESUMED_PARENT)
        expect(launch).to_be_hidden()
        for before, after, number, role in ((LEARNER_WORDS, RESUMED_CHILD, 2, 'CHILD'),
                                            (PARENT_WORDS, RESUMED_PARENT, 1, 'PARENT')):
            expect(page.locator('#turns .session-turn').filter(has_text=after)).to_contain_text(f'Speaker {number}')
            engine = adult.rehearsal.engine
            with engine.lock:
                turns = {turn['text']: turn for turn in engine.state.turns.values()}
                assert turns[after]['speaker_id'] == turns[before]['speaker_id']
                assert turns[after]['speaker'] == turns[before]['speaker'] == role
        assert [socket for socket in sockets if socket.audio_bytes] == [provider]
        page.unroute(view_url, staged_view)

        page.locator('#end').click()
        expect(page.locator('#recording-indicator')).to_have_text('Stopped', timeout=10000)
        assert page.evaluate('testTracks.every(t => t.readyState === "ended")')
        with page.expect_download() as pending:
            page.get_by_role('button', name='Save conversation and coaching', exact=True).click()
        exported = json.loads(Path(pending.value.path()).read_text(encoding='utf-8'))
        assert exported['raw_audio_included'] is False
        assert question not in json.dumps(exported)
        assert exported['session_brief']['opening'] == chosen['opening']
        assert exported['coaching']['displays'][0]['delivery_status'] == 'RENDER_CONFIRMED'
        page.get_by_role('button', name='Back to ideas', exact=True).click()
        expect(invite).to_contain_text(chosen['opening'])
        assert not family.rehearsal.engine and not adult.rehearsal.engine
        assert requests.count(base + '/recording/start') == 1
        assert requests.count(base + '/recording/stream/start') == 2
        assert all(url.startswith(base) for url in requests)
        assert not errors, errors
        browser.close()


def check_session_actions(base, key, adult):
    """Observe the control actions that the real page sends in an isolated Edge profile."""
    controls, errors = [], []
    stage = 'start'
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='msedge', headless=True)
        page = browser.new_page(viewport={'width':1366, 'height':768})
        page.set_default_timeout(11000)
        page.on('pageerror', lambda error: errors.append(str(error)))
        def capture(request):
            assert request.url.startswith(base + '/'), request.url
            if request.url == base + '/recording/control':
                payload = request.post_data_json
                controls.append(dict(stage=stage, action=payload['action'], session_id=payload['session_id']))
        page.on('request', capture)
        # No OS permission or input device. The generated track supplies silence
        # to the real audio worklet and allows us to signal a device loss.
        page.add_init_script("""
          window.syntheticInputs = [];
          navigator.mediaDevices.getUserMedia = async () => {
            const context = new AudioContext();
            const output = context.createMediaStreamDestination();
            const signal = context.createConstantSource();
            signal.offset.value = 0; signal.connect(output); signal.start();
            await context.resume();
            window.syntheticInputs.push({context, signal, track:output.stream.getAudioTracks()[0]});
            return output.stream;
          };
        """)
        page.goto(base+'/library?companion=1#local-key='+key)
        page.get_by_role('list', name='Ready to explore').get_by_role('button').first.click()
        page.locator('#recording-assent').check()
        page.locator('#start-recording').click()
        indicator = page.locator('#recording-indicator')
        expect(indicator).to_have_text('Recording')
        page.wait_for_event('request', predicate=lambda r: r.url==base+'/recording/stream/chunk')
        sid = adult.rehearsal.engine.state.session_id
        stage = 'real-page-reload'
        page.reload()
        expect(indicator).to_have_text('Paused')
        assert adult.rehearsal.current(sid).state.controls['paused']
        assert page.evaluate('syntheticInputs.length') == 0
        stage = 'parent-resumes-after-reload'
        page.get_by_role('button', name='Resume', exact=True).click()
        expect(indicator).to_have_text('Recording')
        stage = 'device-disconnect'
        with page.expect_response(base+'/recording/control') as disconnected:
            page.evaluate("syntheticInputs.at(-1).track.dispatchEvent(new Event('ended'))")
        assert disconnected.value.ok
        expect(indicator).to_have_text('Paused')
        assert adult.rehearsal.current(sid).state.controls['paused']
        assert page.evaluate("syntheticInputs.every(input => input.track.readyState === 'ended')")
        stage = 'parent-resumes-after-disconnect'
        page.get_by_role('button', name='Resume', exact=True).click()
        expect(indicator).to_have_text('Recording')
        stage = 'parent-stops-recording'
        page.locator('#end').click()
        expect(indicator).to_have_text('Stopped')
        assert adult.rehearsal.current(sid) is not None
        stage = 'parent-ends-session'
        with page.expect_response(base+'/recording/control') as reply:
            page.get_by_role('button', name='Back to ideas', exact=True).click()
        assert reply.value.ok and reply.value.json().get('ended')
        assert adult.rehearsal.phase == 'ended'
        assert {row['session_id'] for row in controls} == {sid}
        for label in ('real-page-reload', 'device-disconnect'):
            assert [x['action'] for x in controls if x['stage']==label] and all(
                x['action']=='pause' for x in controls if x['stage']==label), controls
        for label in ('parent-resumes-after-reload', 'parent-resumes-after-disconnect'):
            assert [x['action'] for x in controls if x['stage']==label] == ['resume'], controls
        assert [x['stage'] for x in controls if x['action']=='end'] == ['parent-ends-session'], controls
        # In a second session exercise the actual frame-limit handler, serving
        # only this Edge page a shorter cutoff. The product source stays intact.
        def short_limit(route):
            response = route.fetch()
            original = 'export const CAPTURE_LIMIT_MS = 15 * 60_000;'
            assert original in response.text()
            route.fulfill(response=response, body=response.text().replace(original,
                          'export const CAPTURE_LIMIT_MS = 2000;'))
        page.route(base+'/live.mjs', short_limit)
        stage = 'start-second-session'
        page.reload()
        page.get_by_role('list', name='Ready to explore').get_by_role('button').first.click()
        page.locator('#recording-assent').check()
        page.locator('#start-recording').click()
        expect(indicator).to_have_text('Recording')
        second = adult.rehearsal.engine.state.session_id
        assert second != sid
        stage = 'recording-limit'
        with page.expect_response(base+'/recording/control') as timed_pause:
            expect(indicator).to_have_text('Stopped')
        assert timed_pause.value.ok and adult.rehearsal.current(second).state.controls['paused']
        assert adult.rehearsal.phase == 'live'
        assert [x['action'] for x in controls if x['session_id']==second] == ['pause'], controls
        stage = 'parent-ends-second-session'
        with page.expect_response(base+'/recording/control') as close:
            page.get_by_role('button', name='Back to ideas', exact=True).click()
        assert close.value.json().get('ended')
        assert not errors, errors
        browser.close()
    return dict(browser='Windows Edge', audio='Generated silence; no microphone device or OS permission',
                external_provider_calls=0, second_session_test_capture_limit_ms=2000,
                session_phase_after_end=adult.rehearsal.phase, control_requests=controls)


if __name__ == '__main__':
    parser = ArgumentParser()
    parser.add_argument('--screenshot', type=Path)
    parser.add_argument('--session-actions', type=Path, help='Run just the parent-only end smoke and save its control log.')
    args = parser.parse_args()
    main(args.screenshot, args.session_actions)
