import json
import importlib.util
import queue
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

if importlib.util.find_spec('sqlalchemy') is None:
    raise unittest.SkipTest('Optional Family Context dependencies are required.')

from src.family.planning_voice import PlanningVoiceGateway, TOKEN_LIMIT, voice_request
from src.family.planning_budget import PlanningBudget, PlanningLimit
from src.family.repository import Repository


SDP = 'v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\nm=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n'


class Socket:
    def __init__(self):
        self.events = queue.Queue()
        self.closed = threading.Event()

    def recv(self, timeout):
        try:
            return json.dumps(self.events.get(timeout=timeout))
        except queue.Empty:
            raise TimeoutError

    def close(self):
        self.closed.set()


class PlanningVoiceTest(unittest.TestCase):
    def setUp(self):
        self.socket = Socket()
        self.create = Mock(return_value=('rtc_example', SDP))
        self.hangup = Mock()
        self.gateway = PlanningVoiceGateway('test-only', True, create=self.create,
            monitor=lambda *_: self.socket, hangup=self.hangup)
        self.addCleanup(self.gateway.close_all)
        self.args = dict(scope_id=('family', 'child', 'draft'), sdp=SDP, language='ko',
            draft_context={'title': 'A lunch vote', 'turns': []}, processing_consent=True)

    def test_server_selects_model_vad_and_scope_and_only_returns_call_description(self):
        result = self.gateway.open(**self.args)
        self.assertEqual(set(result), {'sdp', 'call_id', 'max_seconds'})
        key, scope, offer, config = self.create.call_args.args
        self.assertEqual((scope, offer), (self.args['scope_id'], SDP))
        self.assertEqual(config['model'], 'gpt-realtime-2.1')
        self.assertIn('A lunch vote', config['instructions'])
        self.assertEqual(config['audio']['input']['transcription']['language'], 'ko')
        self.assertTrue(config['audio']['input']['turn_detection']['interrupt_response'])
        self.assertEqual(config['tools'][0]['name'], 'request_plan')
        self.assertNotIn(key, json.dumps(result))
        self.assertFalse(self.gateway.close(scope_id=('other', 'child', 'draft'), call_id='rtc_example')['closed'])
        with self.assertRaises(ValueError):
            self.gateway.open(**self.args)
        self.assertTrue(self.gateway.close(scope_id=scope, call_id='rtc_example')['closed'])
        self.hangup.assert_called_once_with(key, 'rtc_example')

    def test_paid_permission_explicit_processing_consent_and_audio_only_sdp_fail_closed(self):
        for delta in ({'processing_consent': False}, {'processing_consent': 1},
                      {'sdp': 'not an offer'}, {'sdp': SDP + 'm=video 9 UDP/DTLS\r\n'}):
            with self.assertRaises(ValueError):
                self.gateway.open(**{**self.args, **delta})
        self.gateway.enabled = False
        with self.assertRaises(ValueError):
            self.gateway.open(**self.args)
        self.create.assert_not_called()

    def test_server_stops_paid_connection_at_token_threshold_without_client_ack(self):
        self.gateway.open(**self.args)
        self.socket.events.put({'type': 'response.done', 'response': {'usage': {'total_tokens': TOKEN_LIMIT}}})
        self.assertTrue(self.socket.closed.wait(3))
        self.hangup.assert_called_once_with('test-only', 'rtc_example')

    def test_unmonitored_call_is_never_returned(self):
        self.gateway.monitor = Mock(side_effect=OSError('test'))
        with self.assertRaisesRegex(ValueError, 'Could not connect'):
            self.gateway.open(**self.args)
        self.assertIsNone(self.gateway.active)
        self.hangup.assert_called_once_with('test-only', 'rtc_example')

    def test_withdrawal_during_negotiation_discards_answer(self):
        def withdraw(*_):
            self.gateway.close_all()
            return 'rtc_example', SDP
        self.gateway.create = withdraw
        with self.assertRaises(ValueError):
            self.gateway.open(**self.args)
        self.assertIsNone(self.gateway.active)
        self.hangup.assert_called_once_with('test-only', 'rtc_example')

    def test_route_rechecks_draft_and_releases_request_lock_during_connect_and_close(self):
        lock = threading.Lock()
        family = SimpleNamespace(family_id='family', _planning_voice=self.gateway, language='ko',
            planning_dialogue=Mock(), worker=SimpleNamespace(live_session=lambda: False))
        checks = []
        family.planning_dialogue.voice_context.side_effect = lambda p: (
            checks.append(lock.locked()) or {'version': len(checks)})
        self.gateway.create = lambda *_: (self.assertFalse(lock.locked()) or 'rtc_example', SDP)
        payload = {'child_id': 'child', 'draft_id': 'draft', 'sdp': SDP, 'processing_consent': True}
        with lock, self.assertRaisesRegex(ValueError, 'plan changed'):
            voice_request(family, payload, '/family/planning/voice/open', lock)
        self.assertEqual(checks, [True, True])
        self.hangup.assert_called_once_with('test-only', 'rtc_example')

    def test_isolated_windows_companion_uses_its_authorized_planning_workshop(self):
        from src.ede.reasoner import OpenAIReasoner
        provider = OpenAIReasoner.__new__(OpenAIReasoner)
        provider.api_key = 'fixture'
        draft = Mock()
        draft.workshop.provider = provider
        draft.voice_context.return_value = {'version': 1}
        family = SimpleNamespace(family_id='family', language='en', planning_budget=Mock(),
            rehearsal=SimpleNamespace(reasoner=None), planning_dialogue=draft,
            worker=SimpleNamespace(live_session=lambda: False))
        lock = threading.Lock()
        with lock, patch.object(PlanningVoiceGateway, 'open', return_value={'call_id':'local'}) as opened:
            voice_request(family, {'child_id':'child','draft_id':'draft','processing_consent':True},
                          '/family/planning/voice/open', lock)
        self.assertTrue(family._planning_voice.enabled)
        self.assertIs(family._planning_voice.budget, family.planning_budget)
        opened.assert_called_once()
        del family._planning_voice
        draft.workshop.provider = SimpleNamespace(api_key='fixture', mode='REAL_LLM')
        with lock, self.assertRaisesRegex(ValueError, 'unavailable'):
            voice_request(family, {'child_id':'child','draft_id':'draft','sdp':SDP,'processing_consent':True},
                          '/family/planning/voice/open', lock)
        family.planning_budget.reserve_voice.assert_not_called()


class DurableVoiceBudgetTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Repository('sqlite:///:memory:', initialize=True)
        self.addCleanup(self.repo.close)

    def budget(self):
        account = PlanningBudget(self.repo, shared_path=Path(self.temp.name)/'service.sqlite')
        self.addCleanup(account.close)
        return account

    def test_reconnect_and_restart_do_not_replenish_voice_or_charge_final_plan_entitlement(self):
        first, restarted = self.budget(), self.budget()
        first.voice_calls = restarted.voice_calls = 2
        for account, key in ((first, 'one'), (restarted, 'two')):
            account.reserve_voice('family', key, seconds=240, micro_usd=100000)
            with self.assertRaisesRegex(PlanningLimit, 'ALREADY_ACTIVE'):
                restarted.reserve_voice('family', 'other-tab', seconds=240, micro_usd=100000)
            account.end_voice('family', key, seconds=1)
        with self.assertRaisesRegex(PlanningLimit, 'DAILY_LIMIT'):
            first.reserve_voice('family', 'three', seconds=240, micro_usd=100000)
        self.assertEqual(first.status('family')['remaining'], first.limit)
        restarted.reserve_voice('second-family', 'four', seconds=240, micro_usd=100000)

    def test_estimated_cost_and_seconds_limited_independently_and_service_cap_is_shared(self):
        a = self.budget()
        a.voice_seconds, a.voice_cost, a.voice_service_cost = 300, 100, 150
        a.reserve_voice('family', 'one', seconds=240, micro_usd=80)
        a.end_voice('family', 'one', seconds=100)
        for seconds, cost in [(240, 1), (180, 21)]:
            with self.assertRaisesRegex(PlanningLimit, 'DAILY_LIMIT'):
                a.reserve_voice('family', 'denied', seconds=seconds, micro_usd=cost)
        with self.assertRaisesRegex(PlanningLimit, 'DAILY_LIMIT'):
            a.reserve_voice('second-family', 'too-much', seconds=200, micro_usd=71)
        a.reserve_voice('second-family', 'within-budget', seconds=200, micro_usd=70)

    def test_gateway_reserves_before_provider_and_unknown_monitor_cost_is_held(self):
        budget, opens, sock = self.budget(), Mock(return_value=('rtc_test', SDP)), Mock(side_effect=OSError())
        gateway = PlanningVoiceGateway('test', True, budget=budget, create=opens, monitor=sock, hangup=Mock())
        args = dict(scope_id=('family','child','draft'), language='en', sdp=SDP, draft_context={},
                    processing_consent=True)
        budget.voice_calls = 0
        with self.assertRaisesRegex(PlanningLimit, 'DAILY_LIMIT'):
            gateway.open(**args)
        opens.assert_not_called()
        budget.voice_calls = 1
        with self.assertRaisesRegex(ValueError, 'Could not connect'):
            gateway.open(**args)
        self.assertIsNone(gateway.active)
        with self.assertRaisesRegex(PlanningLimit, 'DAILY_LIMIT'):
            gateway.open(**args)
        self.assertEqual(opens.call_count, 1)


class PlanningVoiceRouteTest(unittest.TestCase):
    def test_authenticated_voice_draft_to_family_withdrawal(self):
        from secrets import token_hex
        from urllib.error import HTTPError
        from urllib.request import Request, urlopen
        from src.iphone_experiment import create_server
        from src.family.companion_fixture import PILOT_FAMILY, PILOT_CHILD, seed_companion_fixture
        from src.family.service import FamilyService

        repo = Repository('sqlite:///:memory:', initialize=True)
        self.addCleanup(repo.close)
        family = FamilyService(repo, PILOT_FAMILY)
        self.addCleanup(family.close)
        seed_companion_fixture(family)
        key, socket, create, end = token_hex(16), Socket(), Mock(return_value=('rtc_test', SDP)), Mock()
        family._planning_voice = PlanningVoiceGateway('fixture', True, budget=family.planning_budget,
            create=create, monitor=lambda *_: socket, hangup=end)
        server = create_server('127.0.0.1', 0, key, family.rehearsal)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        def post(path, data, *, token=key):
            request = Request(f'http://127.0.0.1:{server.server_port}/family/' + path,
                data=json.dumps(data).encode(), headers={'X-Agora-Key': token, 'Content-Type':'application/json'})
            with urlopen(request, timeout=3) as response:
                return json.load(response)
        draft = post('planning/open', dict(child_id=PILOT_CHILD))['draft']
        body = dict(child_id=PILOT_CHILD, draft_id=draft['id'], version=draft['version'],
                    sdp=SDP, processing_consent=True)
        for delta, token in [({}, 'denied'), ({'version': -1}, key), ({'child_id':'not-this-child'}, key)]:
            with self.assertRaises(HTTPError) as denied:
                post('planning/voice/open', {**body, **delta}, token=token)
            denied.exception.close()
        create.assert_not_called()
        answer = post('planning/voice/open', body)
        self.assertEqual(answer['sdp'], SDP)
        self.assertEqual(create.call_args.args[-1]['model'], 'gpt-realtime-2.1')
        turn = post('planning/turn', dict(child_id=PILOT_CHILD, draft_id=draft['id'], version=draft['version'],
            request_id='spoken', text='Could we use a book instead?', role='parent', channel='voice'))
        self.assertEqual(turn['draft']['turns'][-1]['text'], 'Could we use a book instead?')
        saved_request = None
        for index, (words, eligible) in enumerate((
            ('Sounds good.', False), ('좋네!', False), ('그걸로 십 분짜리 계획을 만들어 줘.', True),
            ('Wait, leave the ending open.', True),
        )):
            request = dict(child_id=PILOT_CHILD, draft_id=draft['id'], version=turn['draft']['version'],
                           request_id=f'spoken-{index}', text=words, role='parent', channel='voice')
            turn = post('planning/turn', request)
            self.assertEqual(turn['plan_request_allowed'], eligible)
            self.assertFalse(turn['plan_requested'])  # A separate explicit spoken tool match is required.
            if index == 2:
                saved_request = request
        self.assertFalse(post('planning/turn', saved_request)['plan_request_allowed'])
        self.assertNotEqual(family.rehearsal.phase, 'live')
        family.onboard(dict(context_consent_active=False))
        end.assert_called_once_with('fixture','rtc_test')
        self.assertFalse(post('planning/voice/close', dict(child_id=PILOT_CHILD, draft_id=draft['id'],
                                                            call_id=answer['call_id']))['closed'])
