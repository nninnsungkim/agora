"""Fictional invitations can launch a separate adult rehearsal on the same origin."""
import importlib.util
import json
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

if importlib.util.find_spec('sqlalchemy') is None:
    raise unittest.SkipTest('Optional Family Context dependencies are absent.')

from src.family.companion import CompanionPilot
from src.family.companion_fixture import MAP_EVIDENCE, PILOT_CHILD, PILOT_FAMILY, seed_companion_fixture
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server


class ReadySpeech:
    mode = 'SONIOX_STT_LIVE_SERVICE'

    def readiness(self):
        return dict(enabled=True, provider=self.mode, message='Fixture Soniox')


class CompanionRecordingTests(unittest.TestCase):
    def setUp(self):
        self.family = self.service(PILOT_FAMILY)
        seed_companion_fixture(self.family)
        self.family.companion = CompanionPilot(self.family, PILOT_CHILD)
        self.adult = self.service('isolated-adults', recording_test=True, transcribe=ReadySpeech())
        self.server = create_server('127.0.0.1', 0, 'companion-test', self.family.rehearsal,
                                    recording=self.adult.rehearsal)
        self.thread = Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        self.choice = self.post('/companion/inbox', {})['messages'][0]['choices'][0]

    def service(self, name, **kwargs):
        repo = Repository('sqlite:///:memory:', initialize=True)
        self.addCleanup(repo.close)
        service = FamilyService(repo, name, **kwargs)
        self.addCleanup(service.close)
        return service

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def post(self, path, payload):
        request = Request(self.url+path, data=json.dumps(payload).encode(),
                          headers={'Content-Type': 'application/json', 'X-Agora-Key': 'companion-test'})
        with urlopen(request, timeout=3) as response:
            return json.load(response)

    def reject(self, path, payload, expected=400):
        with self.assertRaises(HTTPError) as error:
            self.post(path, payload)
        with error.exception as response:
            self.assertEqual(response.code, expected)

    def prepare(self, choice=None, child=PILOT_CHILD):
        return self.post('/recording/prepare', dict(starter={'id': (choice or self.choice)['id']}, child_id=child))

    def start(self, prepared, *, assent=True):
        return self.post('/recording/start', dict(
            starter={'id': prepared['starter_id']}, input_kind='ADULT_AUDIO', adult_script_consent=assent,
        ))

    def test_bridge_retains_only_the_selected_setup_in_the_adult_rehearsal(self):
        self.assertTrue(self.post('/family/library', {})['companion_recording'])
        changed = self.family.companion.reply(dict(text='Something about soccer', request_id='soccer-request'))
        choice = changed['messages'][-1]['choices'][0]
        preview = self.prepare(choice)
        self.assertEqual(preview['session_brief']['opening'], choice['opening'])
        self.assertTrue(preview['recording_library']['recording_test'])
        self.assertIsNone(self.adult.rehearsal.engine)

        started = self.start(preview)
        brief = started['session_brief']
        self.assertEqual(brief['opening'], choice['opening'])
        self.assertEqual(brief['parent_request'], '')
        self.assertEqual(brief['origin'], 'COMPANION_SESSION_STARTER')
        self.assertFalse(self.adult.rehearsal.engine.state.family_context)
        self.assertIsNone(self.adult.rehearsal.context_session)
        self.assertIsNone(self.family.rehearsal.engine)
        self.assertEqual(len(self.post('/family/library', {})['sources']), 31)

        key = {'session_id': started['session_id']}
        self.post('/recording/session/view', key)
        private_view = self.post('/recording/session/view', dict(key, include_parent_chat=True))['parent_chat']
        self.assertFalse(private_view['enabled'])
        self.assertEqual(private_view['messages'], [])
        self.reject('/recording/session/chat', dict(key, question='Where could we go next?'), expected=403)
        self.reject('/session/chat', dict(key, question='Which session owns this?'))
        self.reject('/session/view', key)
        self.reject('/recording/family/note', {'text': 'No persistent audio writes.'}, expected=404)
        self.post('/recording/control', dict(key, action='end'))

    def test_assent_and_one_time_preparation_are_required(self):
        preview = self.prepare()
        with self.assertRaises(HTTPError) as error:
            self.start(preview, assent=False)
        error.exception.close()
        self.assertIsNone(self.adult.rehearsal.engine)
        started = self.start(preview)
        self.post('/recording/control', {'session_id': started['session_id'], 'action': 'end'})
        with self.assertRaises(HTTPError) as repeated:
            self.start(preview)
        repeated.exception.close()

    def test_moon_session_keeps_prepared_cards_after_windows_handoff(self):
        moon = next(choice for choice in self.post('/companion/inbox', {})['messages'][-1]['choices']
                    if choice['title'] == 'A route on the Moon')
        preview = self.prepare(moon)
        cards = preview['session_brief']['prepared_investigations']
        self.assertEqual(len(cards), 3)
        started = self.start(preview)
        self.assertEqual(started['session_brief']['prepared_investigations'], cards)
        self.assertFalse(self.adult.rehearsal.engine.state.family_context)
        self.post('/recording/control', {'session_id': started['session_id'], 'action': 'end'})

    def test_source_correction_and_revocation_invalidate_pending_previews(self):
        preview = self.prepare()
        def guide(prepared):
            return self.post('/recording/preparation/status', {'starter_id':prepared['starter_id']})['opening_guide']
        self.assertEqual(guide(preview), preview['opening_guide'])
        source = next(row for row in self.family.library()['sources'] if row['text'] == MAP_EVIDENCE)
        self.family.note(dict(record_id=source['id'], revision=source['revision'], text='I meant the bus map.'))
        self.assertIsNone(guide(preview))
        with self.assertRaises(HTTPError) as stale:
            self.start(preview)
        stale.exception.close()
        self.assertIsNone(self.adult.rehearsal.engine)

        fallback = self.post('/companion/inbox', {})['messages'][0]['choices'][0]
        preview = self.prepare(fallback)
        self.family.onboard(dict(context_consent_active=False))
        self.assertIsNone(guide(preview))
        with self.assertRaises(HTTPError) as revoked:
            self.start(preview)
        revoked.exception.close()
        self.assertIsNone(self.adult.rehearsal.engine)

    def test_superseded_preview_cannot_read_the_next_selections_guide(self):
        first = self.prepare()
        choices = self.post('/companion/inbox', {})['messages'][-1]['choices']
        second = self.prepare(next(c for c in choices if c['id'] != self.choice['id']))
        old = self.post('/recording/preparation/status', {'starter_id':first['starter_id']})
        self.assertEqual(old['status'], 'DISCARDED')
        self.assertIsNone(old['opening_guide'])
        current = self.post('/recording/preparation/status', {'starter_id':second['starter_id']})
        self.assertEqual(current['opening_guide'], second['opening_guide'])

    def test_the_two_sessions_cannot_start_while_the_other_is_active(self):
        text = dict(starter={'id': self.choice['id']}, input_kind='SYNTHETIC_TEXT',
                    child_id=PILOT_CHILD, adult_script_consent=True)
        started = self.post('/start', text)
        self.reject('/recording/prepare', dict(starter=text['starter'], child_id=PILOT_CHILD))
        self.post('/control', {'session_id': started['session_id'], 'action': 'end'})
        started = self.start(self.prepare())
        self.reject('/start', text)
        self.post('/recording/control', {'session_id': started['session_id'], 'action': 'end'})
