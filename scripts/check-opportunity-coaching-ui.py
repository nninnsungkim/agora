"""Compare completed-turn and in-speech preparation on the same Edge replay."""
import argparse
from collections import deque
from contextlib import ExitStack, closing
import json
from pathlib import Path
from secrets import token_hex
import sys
from threading import Thread

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import expect, sync_playwright

from src.ede.contracts import empty_attentive_guidance
from src.ede.prepared_cards import SCHOOLYARD_SHADE
from src.family.companion import CompanionPilot
from src.family.companion_fixture import PILOT_CHILD, PILOT_FAMILY, seed_companion_fixture
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from src.soniox_live import SonioxLiveSpeech
from tests.test_soniox_coaching import FixtureProvider, fixture_reasoner
from tests.test_soniox_live import Socket, token


TURNS = [
    (400, 3500, '1', 'You know how those tables get roasting at lunch? If school had one shade shelter, where would you put it?'),
    (4050, 6500, '2', 'By the swings. The seat was so hot today.'),
    (7600, 9950, '1', "What about where you eat lunch? There's no shade there either."),
    (10900, 15100, '2', "Couldn't we just put wheels on it? Actually, no. The gate's too narrow."),
    (16100, 18000, '1', "The shade shelter could stay on the playground side of the gate."),
    (18800, 22100, '2', "Couldn't we just put wheels on it so we can move it?"),
    (24800, 27500, '1', 'Hang on. What if the kids at the swings want it at the same time as the lunch tables?'),
    (28600, 32000, '2', 'Are they even out there when we eat? Wait, can I draw it?'),
    (33900, 35900, '1', "Sure. There's a pencil by your elbow."),
    (37600, 41200, '2', "I'm trying to draw the school fence. The swings are over here, I think."),
    (44700, 47600, '1', "Okay, there's the playground and the lunch benches. Where would the shade shelter go?"),
    (48400, 51500, '2', 'Maybe we could put it in the middle so both groups can use it.'),
    (53500, 55700, '1', 'What if somebody only has like five minutes left?'),
    (57100, 60000, '2', "I'd try the fence corner then. I could see which kids get there before the bell."),
    (62000, 63800, '1', 'New question. Are we having pasta tonight?'),
]
REVERSAL = TURNS[3][3]
OPPORTUNITIES = {
    'school-shade-wheels': TURNS[5][3],
    'school-shade-shared': TURNS[11][3],
}
LIBRARY_SCRIPT = Path(__file__).resolve().parents[1] / 'web' / 'library.js'
AUDIO_SCRIPT = LIBRARY_SCRIPT.with_name('library-audio.js')
REPLAY_MICROPHONE = """
export class BrowserMicrophone {
    constructor(onBuffer) {
        this.onBuffer = onBuffer;
        this.diagnostics = {frames: 0, context_sample_rate: 16000};
    }
    async start() {
        const started = performance.now();
        this.timer = setInterval(() => {
            // Follow elapsed time even if a browser timer wakes a little late.
            const target = Math.floor((performance.now() - started) * 16);
            const frames = target - this.diagnostics.frames;
            if (frames < 320) return;
            this.diagnostics.frames = target;
            this.onBuffer({data: new ArrayBuffer(frames * 2), channels: 1, sampleRate: 16000});
        }, 40);
    }
    async stop() {
        clearInterval(this.timer);
    }
}
"""


def track_capture_clock(page):
    """Sample the client clock when PCM enters the real browser transport."""
    source = LIBRARY_SCRIPT.read_text(encoding='utf-8')
    anchor = 'audioClock.frames+=frames;'
    assert source.count(anchor) == 1
    instrumented = source.replace(anchor, anchor +
        '\n      (window.replayAudioClocks ??= []).push({frames: audioClock.frames, at: now});')
    page.route('**/library.js', lambda route: route.fulfill(
        body=instrumented, content_type='text/javascript'))
    audio = AUDIO_SCRIPT.read_text(encoding='utf-8')
    audio = audio.replace('export class BrowserMicrophone', 'class DeviceBrowserMicrophone')
    page.route('**/library-audio.js', lambda route: route.fulfill(
        body=audio + REPLAY_MICROPHONE, content_type='text/javascript'))


def captured_at(clocks, end_ms):
    target_frame = end_ms * 16
    row = next(row for row in clocks if row['frames'] >= target_frame)
    return row['at'] - (row['frames'] - target_frame) / 16


class DialogueSocket(Socket):
    """Timed provider tokens over the fake browser microphone, with visible partials."""

    def __init__(self):
        super().__init__()
        self.frames = 0
        self.schedule = deque()
        for start, end, speaker, text in TURNS:
            words = text.split()
            tokens = [token(word if index == 0 else ' ' + word, speaker,
                            start + (end - start) * index // len(words),
                            start + (end - start) * (index + 1) // len(words))
                      for index, word in enumerate(words)]
            confirmed = 0
            for index, word in enumerate(tokens, 1):
                # Confirm the preceding word while the newest word is still provisional.
                prefix = [dict(item, is_final=True) for item in tokens[confirmed:index - 1]]
                self.schedule.append((word['end_ms'], [*prefix, word]))
                confirmed = index - 1
            completed = [dict(word, is_final=True) for word in tokens[confirmed:]]
            completed.append(dict(text='<end>', is_final=True))
            self.schedule.append((end + 140, completed))

    def send(self, value):
        super().send(value)
        if not isinstance(value, bytes):
            return
        self.frames += len(value) // 2
        while self.schedule and self.schedule[0][0] <= self.frames // 16:
            _, tokens = self.schedule.popleft()
            self.messages.put(json.dumps(dict(tokens=tokens)))


class OpportunityFixture(FixtureProvider):
    max_output_tokens = 1000

    def __init__(self):
        super().__init__()
        self.scope_requests = 0

    def request(self, packet, *, task, **kwargs):
        if task == 'COACHING':
            return dict(self.reason(packet), prepared_investigation_id=None)
        if task == 'DISCUSSION_SCOPE':
            self.scope_requests += 1
            return dict(state_version=packet['state_version'], changed_at_turn_id=None, recap_turn_id=None)
        return super().request(packet, task=task, **kwargs)

    def reason(self, packet):
        if any(turn['speaker'] == 'OTHER' for turn in packet['session_evidence']):
            return super().reason(packet)
        self.snapshots.append(packet)
        return dict(empty_attentive_guidance(packet), speaker_assignments=[])


def check(page, base, key, adult, reasoner):
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    track_capture_clock(page)
    page.goto(base + '/library?companion=1#local-key=' + key)
    page.evaluate("""() => {
        window.guidanceFrames = {};
        const guidance = document.getElementById('coaching');
        new MutationObserver(() => {
            const id = guidance.querySelector('[data-display-id]')?.dataset.displayId;
            if (id && !guidance.closest('[hidden]') && !(id in window.guidanceFrames)) {
                window.guidanceFrames[id] = null;
                requestAnimationFrame(() => requestAnimationFrame(() => {
                    if (guidance.querySelector('[data-display-id]')?.dataset.displayId === id &&
                            !guidance.closest('[hidden]') && !document.hidden) {
                        window.guidanceFrames[id] = performance.now();
                    }
                }));
            }
        }).observe(guidance, {childList: true, subtree: true});
    }""")
    page.get_by_role('link', name='Review & save — ' + SCHOOLYARD_SHADE['title'], exact=True).click()
    page.get_by_role('button', name='Start together', exact=True).click()
    for control in ('recording-assent', 'recording-coach'):
        page.locator('#' + control).check()
    page.locator('#start-recording').click()
    card = page.locator('#coaching')
    reversal_prepared_at = None
    if reasoner.prepare_while_speaking:
        # Watch the server's buffered candidate during the reversal, while Edge is still blank.
        for _ in range(400):
            jobs = adult.rehearsal.coaching_jobs
            draft = jobs.speech_preparation if jobs else None
            if draft and draft['option']['id'] == 'school-shade-wheels':
                reversal_prepared_at = draft['prepared_at_ms']
                break
            page.wait_for_timeout(50)
        assert reversal_prepared_at is not None, 'The reversal did not exercise the buffered candidate.'
    expect(page.locator('#turns')).to_contain_text(REVERSAL, timeout=25000)
    expect(card).to_be_empty()
    assert page.evaluate('Object.keys(window.guidanceFrames)') == []
    for index, option in enumerate(SCHOOLYARD_SHADE['prepared_investigations']):
        expect(card).to_contain_text(option['move'], timeout=45000)
        expect(card).to_contain_text('From the session plan')
        page.get_by_text('Diagnostics', exact=True).click()
        expect(page.locator('#coach-health-summary')).to_contain_text(f'{index + 1} cards displayed')
        page.get_by_text('Diagnostics', exact=True).click()
        if index == 0:
            expect(page.locator('#turns')).to_contain_text('I think.', timeout=38000)
            expect(card).to_contain_text(option['move'])
    expect(page.locator('#turns')).to_contain_text('before the bell.', timeout=15000)
    expect(card).to_contain_text(SCHOOLYARD_SHADE['prepared_investigations'][1]['move'])
    expect(page.locator('#turns')).to_contain_text('Are we having pasta tonight?', timeout=10000)
    expect(card).to_be_empty()
    app = adult.rehearsal
    state = app.engine.state
    completed = [turn for turn in state.turns.values() if turn['transcript_status'] in ('FINAL', 'CORRECTED')]
    assert [turn['text'] for turn in completed] == [text for _, _, _, text in TURNS]
    assert not any(decision.get('error') for decision in state.decisions)
    cards = state.display_history
    clocks = page.evaluate('window.replayAudioClocks')
    frames = page.evaluate('window.guidanceFrames')
    timing_samples = []
    for _ in range(5):
        before = app.now()
        browser_now = page.evaluate('performance.now()')
        after = app.now()
        timing_samples.append((after - before, (before + after) / 2 - browser_now))
    _, browser_to_server = min(timing_samples)
    source_end = {text: end for _, end, _, text in TURNS}
    assert [card['prepared_investigation_id'] for card in cards] == [
        option['id'] for option in SCHOOLYARD_SHADE['prepared_investigations']]
    rows = []
    for record in cards:
        timing = record['delivery_timing']
        assert record['delivery_status'] == 'RENDER_CONFIRMED'
        trigger = state.turns[timing['turn_id']]
        assert trigger['speaker'] == 'CHILD'
        option_id = record['prepared_investigation_id']
        assert trigger['text'] == OPPORTUNITIES[option_id]
        speech_end = captured_at(clocks, source_end[trigger['text']])
        painted_at = frames[record['display_id']]
        assert painted_at is not None
        if reasoner.prepare_while_speaking:
            assert timing['speech_prepared_at_ms'] < timing['final_received_at_ms'], timing
            preparation_lead = round(speech_end - (timing['speech_prepared_at_ms'] - browser_to_server))
        else:
            assert 'speech_prepared_at_ms' not in timing
            preparation_lead = None
        rows.append(dict(id=option_id, trigger=trigger['text'], card=record['guidance']['message'],
                         speech_end_to_display_ms=round(painted_at - speech_end),
                         prepared_before_speech_end_ms=preparation_lead, **timing))
    assert list(frames) == [record['display_id'] for record in cards]
    assert all(row['last_model_call_ms'] is None for row in rows)
    slots = app.coaching_jobs.cadence.slots
    first, second = (record['rendered_at_ms'] for record in cards)
    assert any(slot['status'] == 'SKIPPED' and first < slot['finished_at_ms'] < second
               for slot in slots), slots
    assert not page.locator('#capture-error').is_visible()
    assert not errors, errors
    page.get_by_role('button', name='Stop recording', exact=True).click()
    expect(page.locator('#recording-indicator')).to_have_text('Stopped')
    with page.expect_download() as pending:
        page.get_by_role('button', name='Save conversation and coaching', exact=True).click()
    exported = json.loads(Path(pending.value.path()).read_text(encoding='utf-8'))
    transcript_timings = exported['browser_transcription_measurements']
    assert len(transcript_timings) == len(TURNS), transcript_timings
    display_timings = exported['browser_display_measurements']
    assert len(display_timings) == len(cards), display_timings
    for timing in display_timings:
        end_to_final = timing['estimated_audio_end_to_final_ms']
        final_to_paint = timing['estimated_final_to_paint_ms']
        assert min(end_to_final, final_to_paint) >= 0, timing
        assert abs(end_to_final + final_to_paint - timing['estimated_audio_end_to_paint_ms']) <= 1, timing
        assert any(row['turn_id'] == timing['turn_id'] for row in transcript_timings), timing
    within_target = sum(0 <= row['speech_end_to_display_ms'] <= 2000 for row in rows)
    return dict(cards=rows, slots=slots, completed_turns=len(completed),
                reversal=dict(text=REVERSAL, prepared_at_ms=reversal_prepared_at, displayed=False),
                useful_opportunities=len(OPPORTUNITIES), useful_within_2s=within_target,
                partial_updates=sum(event['event_type']=='TRANSCRIPT_PARTIAL' for event in state.events),
                coaching_requests=len(reasoner.provider.snapshots),
                exported_transcript_timings=len(transcript_timings), exported_display_timings=display_timings,
                scope_requests=reasoner.provider.scope_requests, audio='clocked synthetic PCM and injected Soniox tokens',
                outcome='authored follow-ups, no measured family outcome')


def run(prepare_while_speaking):
    key = token_hex(16)
    with sync_playwright() as playwright, ExitStack() as stack:
        family_repo = stack.enter_context(closing(Repository('sqlite:///:memory:', initialize=True)))
        adult_repo = stack.enter_context(closing(Repository('sqlite:///:memory:', initialize=True)))
        reasoner = fixture_reasoner()
        reasoner.delivery_interval_ms = 20000
        reasoner.prepare_while_speaking = prepare_while_speaking
        reasoner.provider = OpportunityFixture()
        speech = SonioxLiveSpeech(allow_paid_api=True, key='fixture-not-a-key', audio_enabled=True,
                                  connector=lambda *args, **kwargs: DialogueSocket())
        family = FamilyService(family_repo, PILOT_FAMILY)
        stack.callback(family.close)
        adult = FamilyService(adult_repo, 'schoolyard-opportunity-ui', reasoner=reasoner,
                              transcribe=speech, recording_test=True)
        stack.callback(adult.close)
        seed_companion_fixture(family)
        family.companion = CompanionPilot(family, PILOT_CHILD, recording=adult.rehearsal)
        server = stack.enter_context(create_server('127.0.0.1', 0, key, family.rehearsal, recording=adult.rehearsal))
        worker = Thread(target=server.serve_forever, kwargs={'poll_interval': .025}, daemon=True)
        worker.start()
        stack.callback(worker.join, 3)
        stack.callback(server.shutdown)
        browser = playwright.chromium.launch(channel='msedge', args=[
            '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream',
        ])
        stack.callback(browser.close)
        page = browser.new_page(viewport={'width': 1120, 'height': 780})
        try:
            result = check(page, f'http://127.0.0.1:{server.server_port}', key, adult, reasoner)
        except Exception:
            diagnostics = {name: page.locator('#' + name).text_content(timeout=1000)
                           for name in ('recording-indicator','capture-error','session-status','error')}
            diagnostics['stream'] = adult.rehearsal.closed_stream
            print(json.dumps(diagnostics, default=str), flush=True)
            raise
        result['mode'] = 'DURING_SPEECH' if prepare_while_speaking else 'AFTER_FINAL'
        print(json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=('compare', 'before', 'after'), default='compare')
    mode = parser.parse_args().mode
    if mode != 'after':
        run(False)
    if mode != 'before':
        run(True)
