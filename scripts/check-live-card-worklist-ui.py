"""Exercise compact card delivery in Edge with authored text and Soniox tokens."""
from contextlib import ExitStack, closing
import json
from pathlib import Path
import runpy
from secrets import token_hex
import sys
from threading import Thread

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import expect, sync_playwright
from src.family.companion import CompanionPilot
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from src.soniox_live import SonioxLiveSpeech
from tests.test_fast_live_worklist import Provider
from tests.test_soniox_coaching import fixture_reasoner
from tests.test_soniox_live import Socket, token


PARENT = 'Who should get to decide where the bones go?'
CHILD = 'I think the people who dug them up should get to decide.'
CARD = 'What could the diggers learn by asking someone who lives there?'
TOPIC = 'If you found a dinosaur skeleton, who should decide where the bones go?'


class LiveProvider(Provider):
    supports_role_attribution = True

    def __init__(self):
        super().__init__()
        self.message = CARD
        self.release.set()

    def request(self, packet, *, task, **options):
        if task == 'SPEAKER_ATTRIBUTION':
            return dict(state_version=packet['state_version'], opening_question=None,
                speaker_assignments=[dict(turn_id=row['turn_id'], speaker_id=row['speaker_id'],
                    role='PARENT' if row['speaker_id'].endswith(':0') else 'CHILD', confidence='HIGH')
                    for row in packet['session_evidence']])
        response = super().request(packet, task=task, **options)
        if task == 'LIVE_LEDGER' and 'prepared_investigation_id' in options['output_schema']['properties']:
            response['prepared_investigation_id'] = None
        return response

    def check_connection(self):
        return dict(enabled=True, code='LOCAL_FIXTURE', message='Local fixture')


class Voice(Socket):
    def __init__(self):
        super().__init__()
        self.bytes = 0

    def send(self, value):
        super().send(value)
        if isinstance(value, bytes):
            self.bytes += len(value)
            if self.bytes - len(value) < 64000 <= self.bytes:
                self.messages.put(json.dumps(dict(tokens=[
                    token(PARENT, '1', 0, 600, True),
                    token(' ' + CHILD, '2', 700, 1200, True),
                    dict(text='<end>', is_final=True),
                ])))


def exercise(browser, voice, output):
    reasoner = fixture_reasoner()
    reasoner.provider = LiveProvider()
    reasoner.fast_live = True
    reasoner.delivery_interval_ms = 20_000
    reasoner.replacement_enabled = reasoner.reference_delivery = True
    reasoner.durable_guidance = True
    speech = SonioxLiveSpeech(allow_paid_api=True, key='local-fixture', audio_enabled=True,
                              connector=lambda *a, **kw: Voice()) if voice else None
    with ExitStack() as stack:
        repo = stack.enter_context(closing(Repository('sqlite:///:memory:', initialize=True)))
        family = stack.enter_context(closing(FamilyService(repo, 'live-card-ui', reasoner=reasoner,
            transcribe=speech, family_voice=voice, guided_pilot=voice)))
        family.onboard(dict(context_consent_active=True, parent_name='Taylor', child_name='Sam', child_id='child'))
        family.companion = CompanionPilot(family, 'child')
        plan = family.rehearsal.session_starters.use_topic(dict(prompt=TOPIC), child_id='child')
        family.plans.save(dict(child_id='child', starter=dict(id=plan['item']['id'])))
        key = token_hex(16)
        server = stack.enter_context(create_server('127.0.0.1', 0, key, family.rehearsal))
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .025}, daemon=True)
        thread.start()
        stack.callback(thread.join, 3)
        stack.callback(server.shutdown)
        page = browser.new_page(viewport=dict(width=390, height=844))
        stack.callback(page.close)
        page.goto(f'http://127.0.0.1:{server.server_port}/library?companion=1#local-key={key}')
        page.locator('.agora-saved-plans').get_by_role('button', name=TOPIC, exact=True).click()
        page.get_by_role('button', name='Start together', exact=True).click()
        if voice:
            page.locator('#recording-assent').check()
            page.locator('#recording-coach').check()
            page.locator('#start-recording').click()
        else:
            for role, words in [('PARENT', PARENT), ('CHILD', CHILD)]:
                page.locator('#turn-role').select_option(role)
                page.locator('#turn-text').fill(words)
                page.locator('#turn-form button').click()
                expect(page.locator('#turns')).to_contain_text(words)
        page.evaluate('window.scrollTo(0,0)')
        lead = page.locator('.latest-live-point .talking-point-lead')
        expect(lead).to_have_text(CARD, timeout=12000)
        page.evaluate('window.scrollTo(0,0)')
        box = lead.bounding_box()
        assert box and box['y'] > 0 and box['y'] + box['height'] <= 844, box
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        expect(page.locator('.lc-opening-reference')).to_be_visible()
        assert page.locator('.lc-opening-reference').evaluate('element => !element.open')
        page.screenshot(path=str(output / ('voice-390.png' if voice else 'text-390.png')))
        # Inspect paint admission before moving the logical clock.
        page.wait_for_function("""async () => Boolean(document.querySelector('.latest-live-point .talking-point'))""")
        engine = family.rehearsal.engine
        from time import monotonic
        until = monotonic() + 5
        while monotonic() < until and not any(row.get('rendered_at_ms') is not None for row in engine.state.display_history):
            page.wait_for_timeout(35)
        assert any(row.get('rendered_at_ms') is not None for row in engine.state.display_history)
        if not voice:
            with engine.lock:
                source = next(turn for turn in engine.state.turns.values() if turn['speaker'] == 'CHILD')
                family.rehearsal.coaching_jobs._expire_live_cards(source['end_ms'] + 45_000)
            expect(lead).to_have_count(0)
            page.get_by_text('Earlier points', exact=True).click()
            expect(page.locator('#coaching-history')).to_contain_text(CARD)
        page.get_by_role('button', name='End conversation', exact=True).click()
        expect(page.locator('#live')).to_be_hidden()
        print(f"{'Soniox protocol fixture' if voice else 'typed text'}: full card at y={box['y']:.0f}–{box['y']+box['height']:.0f}, browser ACK.")


if __name__ == '__main__':
    out = Path('.local/live-coaching-worklist').resolve()
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True,
            args=['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'])
        try:
            exercise(browser, False, out)
            exercise(browser, True, out)
        finally:
            browser.close()
