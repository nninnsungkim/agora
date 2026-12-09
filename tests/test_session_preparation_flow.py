"""Selected-session preparation integration with authored transport responses.

No model, network, microphone, recognition quality or learning outcome is tested.
Event barriers prove preparation does not serialize recording or live generation.
"""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from io import BytesIO
import json
from threading import Event, Lock
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from src.ede.contracts import empty_attentive_guidance
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.reasoner import OpenAIReasoner, ProviderError
from src.ede.presentation import automatic_set_count
from src.iphone_experiment import Rehearsal
from src.session_preparation import material_from_output, opening_guide
from src.soniox_live import SonioxLiveSpeech
from tests.test_coaching_preparation import event
from tests.test_session_starters import draft
from tests.test_soniox_live import Socket


def prepared_output():
    return dict(investigations=[
        dict(distinction='Distance and travel time can differ.',
             compare='Imagine two routes of different lengths and speeds.',
             leave_to_child='Decide what to measure before choosing a route.',
             skip_when='The family has already compared travel times.'),
        dict(distinction='A useful observation could change a decision.',
             compare='Imagine getting just one new observation before choosing.',
             leave_to_child='Choose which uncertainty to investigate.',
             skip_when='The family has already chosen useful evidence.'),
        dict(distinction='A plan can preserve options under uncertainty.',
             compare='Imagine an unexpected delay on each possible route.',
             leave_to_child='Invent a way to keep another option available.',
             skip_when='The family has already planned for that uncertainty.'),
    ])


class PipelineProvider:
    model = 'AUTHORED_PIPELINE_FIXTURE_NOT_A_MODEL'
    prompt = 'Authored pipeline output, never a model response.'
    max_output_tokens = 2000

    def __init__(self):
        self.calls = 0
        self.telemetry = []
        self.requests = []
        self.lock = Lock()
        self.preparation_started = Event()
        self.preparation_release = Event()
        self.coaching_started = Event()
        self.preparation_error = None
        self.offer_card = False
        self.offer_plan = False
        self.card_message = 'Choose one observation that could change your prediction.'
        self.card_opportunity = 'An authored fixture comparison remains open.'
        self.change = None

    def request(self, value, *, task='COACHING', **options):
        with self.lock:
            self.calls += 1
            self.requests.append((task, deepcopy(value), deepcopy(options)))
        if task == 'PRESESSION_PREPARATION':
            self.preparation_started.set()
            if not self.preparation_release.wait(5):
                raise AssertionError('Test did not release preparation')
            if self.preparation_error:
                raise self.preparation_error
            return prepared_output()
        if task == 'SESSION_CREATION':
            return draft()
        if task != 'COACHING':
            raise AssertionError('Unexpected additional model task: '+task)
        self.coaching_started.set()
        result = dict(empty_attentive_guidance(value), speaker_assignments=[],
                      guidance_change=deepcopy(self.change))
        if 'guidance_stack' in value:
            result.pop('guidance_change')
            result.pop('retire_display_id')
            result['stack_updates'] = None
        elif self.change:
            result['retire_display_id'] = value.get('active_display_id') or value['active_guidance']['display_id']
        if 'prepared_investigation_id' in (options.get('output_schema') or {}).get('properties', {}):
            result['prepared_investigation_id'] = None
        if self.offer_card or self.offer_plan:
            tid = value.get('latest_turn_id') or value['latest_turn']['turn_id']
            if self.offer_card:
                result['guidance'] = dict(message=self.card_message,
                                          evidence_turn_ids=[tid], confidence='HIGH')
            result['learning_update'] = dict(plan=dict(
                opportunity=self.card_opportunity,
                intended_child_action='Choose what evidence could change the prediction.',
                evidence_turn_ids=[tid]), review=None)
        return result

    def reason(self, value):
        return self.request(value, task='COACHING')

    def check_connection(self):
        return dict(enabled=True, code='OFFLINE_FIXTURE', message='Offline connection fixture.')

    def count(self, task):
        with self.lock:
            return sum(kind == task for kind, _, _ in self.requests)


class PreparationFlowFixtures:
    def reasoner(self, provider):
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'OFFLINE_NOT_A_KEY'}):
            result = GuidedReasoner(allow_paid_api=True, enable_search=False,
                delivery_interval_ms=20000, prepare_while_speaking=False)
        result.provider = provider
        return result

    @staticmethod
    def speech():
        speech = SonioxLiveSpeech(allow_paid_api=True, key='offline-fixture', audio_enabled=True,
                                  connector=lambda *args, **kwargs: Socket())
        speech.verified = True
        return speech

    def app(self, *, enabled=True, audio=False):
        provider = PipelineProvider()
        app = Rehearsal(reasoner=self.reasoner(provider),
                        transcribe=self.speech() if audio else None, prepare_sessions=enabled)

        def cleanup():
            provider.preparation_release.set()
            if app.live:
                app.live.release()
            if app.coaching_jobs:
                app.coaching_jobs.close()
            if app.engine:
                app.engine.close()
            app.session_preparer.close()

        self.addCleanup(cleanup)
        return app, provider

    @staticmethod
    def selection(app, text='Which route would you choose on the Moon?'):
        selected = app.session_starters.use_topic(dict(prompt=text))
        return dict(id=selected['item']['id']), selected['brief']

    def wait_until(self, predicate, message='Preparation did not settle'):
        until = monotonic() + 2
        while monotonic() < until:
            if predicate():
                return
            sleep(.001)
        self.fail(message)

    def await_ready(self, app):
        self.wait_until(lambda: app.preparation_status()['status'] in
                        ('READY', 'READY_AUTHORED', 'ERROR', 'DISCARDED'))


class SessionPreparationFlowTests(PreparationFlowFixtures, unittest.TestCase):
    def test_opening_offers_one_complete_next_move_and_never_an_unearned_branch(self):
        brief = dict(opening='Which route would you take?', session_guide=dict(explore='Compare travel times.'))
        material = [dict(move='Since you want the other rover to go first, what should it do?'),
                    dict(compare='A study proves this route is best. Would you agree?'),
                    dict(compare='Suppose the shorter route is slower. What would you measure?')]
        self.assertEqual(opening_guide(brief, material)['follow_up'], material[2]['compare'])
        self.assertEqual(opening_guide(brief, material[:2])['follow_up'], 'Compare travel times.')
        self.assertEqual(opening_guide({'opening':brief['opening']}, material[:2])['follow_up'], None)
        self.assertIsNone(opening_guide({}))
        self.assertEqual(opening_guide(dict(origin='PARENT_TOPIC',parent_request='Why does a shadow move?'))['opening'],
                         'Why does a shadow move?')

    def test_opening_lives_outside_delivery_and_disappears_on_participation_or_topic_change(self):
        app, provider = self.app(enabled=False)
        selected = app.session_starters.use_topic(dict(prompt='Which route would you take?'))
        started = app.begin(True, 'SYNTHETIC_TEXT', starter={'id':selected['item']['id']})
        sid = started['session_id']
        self.assertEqual(started['opening_guide']['opening'], 'Which route would you take?')
        self.assertEqual(app.view(sid, include_turns=True)['opening_guide'], started['opening_guide'])
        self.assertEqual(app.engine.state.display_history, [])
        app.engine.controls(paused=True)
        self.assertIsNone(app.view(sid, include_turns=True)['opening_guide'])
        app.engine.controls(paused=False)
        app.engine.discussion_boundary = dict(turn_id='new', start_ms=100, state_version=1)
        self.assertIsNone(app.view(sid, include_turns=True)['opening_guide'])
        self.assertEqual(provider.calls, 0)

    def test_only_selected_candidate_warms_once_and_polling_makes_no_more_requests(self):
        app, provider = self.app()
        created = app.session_starters.generate(dict(prompt='Boats', request_id='three-choices'))
        selected = created['candidates'][1]
        app.warm_preparation(selected['brief'])
        self.assertTrue(provider.preparation_started.wait(1))
        for _ in range(8):
            app.warm_preparation(selected['brief'])
            app.poll_preparation()
        self.assertEqual(provider.count('PRESESSION_PREPARATION'), 1)
        packet = next(value for task, value, _ in provider.requests if task == 'PRESESSION_PREPARATION')
        self.assertEqual(packet['session_brief']['opening'], selected['brief']['opening'])
        self.assertNotIn(created['candidates'][0]['brief']['opening'], str(packet))
        self.assertNotIn(created['candidates'][2]['brief']['opening'], str(packet))
        self.assertNotIn('session_evidence', packet)
        self.assertNotIn('latest_turn', packet)
        provider.preparation_release.set()
        self.await_ready(app)
        for _ in range(8):
            app.poll_preparation()
        self.assertEqual(provider.count('PRESESSION_PREPARATION'), 1)

    def test_reselecting_cancels_only_the_superseded_queued_preparation(self):
        app, provider = self.app()
        _, first_brief = self.selection(app, 'First selected question about a route.')
        _, second_brief = self.selection(app, 'Second selected question about a river.')
        _, third_brief = self.selection(app, 'Third selected question about a shadow.')
        first = app.warm_preparation(first_brief)
        self.assertTrue(provider.preparation_started.wait(1))
        second = app.warm_preparation(second_brief)
        self.assertEqual(second['status'], 'QUEUED')
        third = app.warm_preparation(third_brief)
        self.assertEqual(app.session_preparer.status(second['id'])['status'], 'DISCARDED')
        self.assertEqual(app.session_preparer.status(first['id'])['status'], 'PREPARING')
        self.assertEqual(third['status'], 'QUEUED')
        provider.preparation_release.set()
        self.wait_until(lambda: app.session_preparer.status(third['id'])['status'] == 'READY')
        requested = [value['session_brief']['parent_request'] for task, value, _ in provider.requests
                     if task == 'PRESESSION_PREPARATION']
        self.assertEqual(requested, [first_brief['parent_request'], third_brief['parent_request']])
        self.assertEqual(app.session_preparer.status(second['id'])['status'], 'DISCARDED')

    def test_begin_without_preview_starts_once_and_returns_while_preparation_is_blocked(self):
        app, provider = self.app()
        selection, _ = self.selection(app)
        started = app.begin(True, 'SYNTHETIC_TEXT', starter=selection)
        self.assertTrue(provider.preparation_started.wait(1))
        self.assertFalse(provider.preparation_release.is_set())
        self.assertEqual(app.phase, 'live')
        self.assertEqual(app.engine.state.turns, {})
        self.assertNotIn('prepared_investigations', started['session_brief'])
        for _ in range(5):
            app.poll_preparation()
        self.assertEqual(provider.count('PRESESSION_PREPARATION'), 1)
        provider.preparation_release.set()
        self.wait_until(lambda: bool(app.poll_preparation()['in_use']))
        snapshot = app.engine.state.snapshot(100)
        snapshot['delivery_policy'] = dict(cadence_is_target=True)
        packet = app.reasoner.build_context(snapshot)
        self.assertEqual(packet['prepared_investigations']['available'], material_from_output(prepared_output()))
        self.assertEqual(packet['session_evidence'], [])
        self.assertEqual(app.engine.state.display_history, [])

    def test_soniox_capture_and_existing_coach_do_not_wait_for_preparation(self):
        app, provider = self.app(audio=True)
        selection, _ = self.selection(app)
        started = app.begin(True, 'ADULT_AUDIO', starter=selection)
        self.assertTrue(provider.preparation_started.wait(1))
        app.start_stream(started['session_id'], 'offline-stream', 'AUTO', compact_response=True)
        self.assertIsNotNone(app.live)
        self.assertFalse(provider.preparation_release.is_set())
        app.engine.push(event('parent', 'What makes that route better?', role='PARENT', start=100))
        app.engine.push(event('child', 'I think the shorter route will be faster.', start=300))
        app.coaching_jobs.submit(500)
        self.assertIsNotNone(app.coaching_jobs.future)
        app.coaching_jobs.future.result(timeout=1)
        self.assertTrue(provider.coaching_started.is_set())
        self.assertFalse(provider.preparation_release.is_set())
        self.assertEqual(provider.count('PRESESSION_PREPARATION'), 1)
        self.assertEqual(provider.count('COACHING'), 1)
        self.assertEqual(app.audio_operations[0]['received_bytes'], 0)

    def test_late_ready_material_fences_old_draft_without_erasing_independent_active_card(self):
        app, provider = self.app()
        selection, _ = self.selection(app)
        app.begin(True, 'SYNTHETIC_TEXT', starter=selection)
        self.assertTrue(provider.preparation_started.wait(1))
        app.engine.push(event('child', 'I would compare two routes.', start=100))
        provider.offer_card = True
        result = app.engine.decide(300)
        self.assertTrue(result.get('issued'), result)
        app.engine.acknowledge_render(result['display_id'], 350)
        provider.offer_card = False
        old_draft = app.engine.prepare(400)
        old_message = app.engine.state.active_card['guidance']['message']
        provider.preparation_release.set()
        self.await_ready(app)
        app.poll_preparation()
        self.assertTrue(app.preparation_status()['in_use'])
        self.assertEqual(app.engine.state.active_card['display_id'], result['display_id'])
        self.assertEqual(app.engine.state.active_card['guidance']['message'], old_message)
        stale = app.engine.commit(old_draft, 500)
        self.assertFalse(stale.get('issued'))
        self.assertEqual(stale['error'], 'REFERENCE_DEPENDENCY_CHANGED')
        self.assertEqual(app.engine.state.active_card['display_id'], result['display_id'])
        self.assertEqual(len(app.engine.state.display_history), 1)

    def test_ready_material_waits_until_existing_ready_candidate_is_consumed(self):
        app, provider = self.app()
        selection, _ = self.selection(app)
        app.begin(True, 'SYNTHETIC_TEXT', starter=selection)
        self.assertTrue(provider.preparation_started.wait(1))
        app.engine.push(event('child', 'I would compare two routes.', start=100))
        candidate = app.engine.prepare(300)
        app.coaching_jobs.ready_candidate = candidate
        provider.preparation_release.set()
        self.await_ready(app)
        app.poll_preparation()
        self.assertFalse(app.preparation_status()['in_use'])
        self.assertNotIn('prepared_investigations', app.engine.state.session_brief)
        self.assertIs(app.coaching_jobs.ready_candidate, candidate)
        app.coaching_jobs.ready_candidate = None
        app.poll_preparation()
        self.assertTrue(app.preparation_status()['in_use'])

    def test_ready_pool_attaches_at_worker_idle_before_next_generation_despite_continuing_speech(self):
        app, provider = self.app()
        selection, _ = self.selection(app)
        app.begin(True, 'SYNTHETIC_TEXT', starter=selection)
        self.assertTrue(provider.preparation_started.wait(1))
        app.engine.push(event('child-1', 'I would compare the two routes.', start=100))
        provider.offer_card = True
        issued = app.engine.decide(300)
        self.assertTrue(issued.get('issued'), issued)
        app.engine.acknowledge_render(issued['display_id'], 350)
        message = app.engine.state.active_card['guidance']['message']
        provider.offer_card = False

        # The first generation has completed, but its result is deliberately
        # still pending consumption. Preparation must wait for that boundary.
        jobs = app.coaching_jobs
        jobs.submit(500)
        jobs.future.result(timeout=1)
        provider.preparation_release.set()
        self.await_ready(app)
        self.assertFalse(app.preparation_status()['in_use'])
        app.engine.push(event('parent-2', 'Which difference would you check first?',
                              role='PARENT', start=5000))
        app.engine.push(event('child-2', 'I could see how slowly it goes through the craters.', start=5300))

        # One worker pump consumes the old result, attaches the ready pool,
        # and captures the next snapshot. No independent UI poll is needed.
        jobs.pump(5500)
        self.assertTrue(app.preparation_status()['in_use'])
        self.assertIsNotNone(jobs.future)
        jobs.future.result(timeout=1)
        latest = [value for task, value, _ in provider.requests if task == 'COACHING'][-1]
        self.assertEqual(latest['prepared_investigations']['available'], material_from_output(prepared_output()))
        self.assertEqual(latest['latest_turn_id'], 'child-2')
        self.assertEqual([turn['turn_id'] for turn in latest['session_evidence']],
                         ['child-1', 'parent-2', 'child-2'])
        self.assertEqual(app.engine.state.active_card['display_id'], issued['display_id'])
        self.assertEqual(app.engine.state.active_card['guidance']['message'], message)
        self.assertEqual(len(app.engine.state.display_history), 1)
        self.assertEqual(provider.count('PRESESSION_PREPARATION'), 1)

    def test_new_topic_or_participation_stop_prevents_late_preparation_delivery(self):
        for stop in ('topic', 'participation', 'consent'):
            with self.subTest(stop=stop):
                app, provider = self.app()
                selection, _ = self.selection(app)
                app.begin(True, 'SYNTHETIC_TEXT', starter=selection)
                self.assertTrue(provider.preparation_started.wait(1))
                if stop == 'topic':
                    app.engine.push(event('old-inquiry', 'The shorter route might be faster.', start=100))
                    app.engine.push(event('pivot', 'Different question. Why is the glass wet?',
                                          role='PARENT', start=300))
                else:
                    app.engine.controls(**({'child_wants_stop': True} if stop == 'participation'
                                           else {'consent_active': False}))
                provider.preparation_release.set()
                self.await_ready(app)
                app.poll_preparation()
                self.assertFalse(app.preparation_status()['in_use'])
                self.assertNotIn('prepared_investigations', app.engine.state.session_brief)
                self.assertEqual(app.engine.state.display_history, [])
                self.assertEqual(provider.count('COACHING'), 0)

    def test_failed_preparation_is_observable_without_retry_or_canned_fallback(self):
        app, provider = self.app()
        provider.preparation_error = ProviderError('PROVIDER_CONNECTION_ERROR')
        selection, _ = self.selection(app)
        app.begin(True, 'SYNTHETIC_TEXT', starter=selection)
        provider.preparation_release.set()
        self.await_ready(app)
        for _ in range(8):
            app.poll_preparation()
        self.assertEqual(app.preparation_status()['status'], 'ERROR')
        self.assertEqual(app.preparation_status()['error'], 'PROVIDER_CONNECTION_ERROR')
        self.assertNotIn('prepared_investigations', app.engine.state.session_brief)
        self.assertEqual(app.engine.state.display_history, [])
        self.assertEqual(provider.count('PRESESSION_PREPARATION'), 1)

    def test_disabled_automatic_preparation_never_uses_configured_provider_credit(self):
        app, provider = self.app(enabled=False)
        selection, brief = self.selection(app)
        self.assertEqual(app.warm_preparation(brief)['status'], 'UNAVAILABLE')
        app.begin(True, 'SYNTHETIC_TEXT', starter=selection)
        for _ in range(5):
            app.poll_preparation()
        self.assertEqual(provider.count('PRESESSION_PREPARATION'), 0)
        self.assertFalse(app.preparation_status()['in_use'])

    def test_authored_pool_remains_available_with_automatic_preparation_disabled(self):
        app, provider = self.app(enabled=False)
        material = material_from_output(prepared_output())
        with app.session_starters.lock:
            chosen = app.session_starters._remember('Moon routes', 'A Moon route',
                'Which route would you choose?', prepared_investigations=material)
        self.assertEqual(app.warm_preparation(chosen['brief'])['status'], 'READY_AUTHORED')
        opened = app.begin(True, 'SYNTHETIC_TEXT', starter={'id': chosen['item']['id']})
        self.assertEqual(opened['session_brief']['prepared_investigations'], material)
        self.assertEqual(provider.count('PRESESSION_PREPARATION'), 0)

    def test_coaching_off_does_not_automatically_start_preparation(self):
        app, provider = self.app()
        selection, _ = self.selection(app)
        opened = app.begin(True, 'SYNTHETIC_TEXT', starter=selection, coaching_enabled=False)
        for _ in range(4):
            app.poll_preparation()
        self.assertNotEqual(opened['coach_mode'], 'REAL_LLM')
        self.assertEqual(provider.count('PRESESSION_PREPARATION'), 0)
        self.assertEqual(app.preparation_status()['status'], 'NOT_REQUESTED')


@unittest.skipUnless(find_spec('sqlalchemy'), 'Optional Family Context dependencies are absent.')
class FamilySessionPreparationFlowTests(PreparationFlowFixtures, unittest.TestCase):
    def empty_voice_family(self):
        from src.family.repository import Repository
        from src.family.service import FamilyService

        repo = Repository('sqlite:///:memory:', initialize=True)
        provider = PipelineProvider()
        family = FamilyService(repo, 'catalog-family-preparation', family_voice=True,
            transcribe=self.speech(), reasoner=self.reasoner(provider), prepare_sessions=True)

        def cleanup():
            provider.preparation_release.set()
            family.close()
            repo.close()

        self.addCleanup(cleanup)
        family.onboard(dict(context_consent_active=True, parent_name='Parent',
                            child_name='Child', child_id='catalog-child'))
        return family, provider

    def family_recording(self):
        from src.companion_recording import CompanionRecording
        from src.family.companion import CompanionPilot
        from src.family.companion_fixture import PILOT_CHILD, PILOT_FAMILY, seed_companion_fixture
        from src.family.repository import Repository
        from src.family.service import FamilyService

        family_repo = Repository('sqlite:///:memory:', initialize=True)
        adult_repo = Repository('sqlite:///:memory:', initialize=True)
        family = FamilyService(family_repo, PILOT_FAMILY)
        seed_companion_fixture(family)
        family.companion = CompanionPilot(family, PILOT_CHILD)
        provider = PipelineProvider()
        adult = FamilyService(adult_repo, 'isolated-session-preparation', recording_test=True,
            transcribe=self.speech(), reasoner=self.reasoner(provider), prepare_sessions=True)
        family.companion.recording = adult.rehearsal
        bridge = CompanionRecording(family.rehearsal, adult.rehearsal)
        choice = family.companion.inbox({})['messages'][-1]['choices'][0]

        def cleanup():
            provider.preparation_release.set()
            adult.close()
            family.close()
            adult.rehearsal.session_preparer.close()
            family.rehearsal.session_preparer.close()
            adult_repo.close()
            family_repo.close()

        self.addCleanup(cleanup)
        return family, adult, bridge, provider, choice, PILOT_CHILD

    def start_bridge(self, bridge, preview):
        return bridge.start(dict(starter={'id': preview['starter_id']}, input_kind='ADULT_AUDIO',
            adult_script_consent=True, share_recording_transcript=True))

    def test_actual_companion_preview_warms_recorder_once_and_handoff_keeps_it(self):
        family, adult, bridge, provider, choice, child = self.family_recording()
        preview = bridge.prepare(dict(starter={'id': choice['id']}, child_id=child))
        self.assertTrue(provider.preparation_started.wait(1))
        self.assertEqual(preview['opening_guide']['opening'], choice['opening'])
        for _ in range(4):
            repeated = bridge.prepare(dict(starter={'id': choice['id']}, child_id=child))
            self.assertEqual(repeated['starter_id'], preview['starter_id'])
        self.assertIsNone(adult.rehearsal.engine)
        self.assertIsNone(family.rehearsal.engine)
        started = self.start_bridge(bridge, preview)
        self.assertFalse(provider.preparation_release.is_set())
        self.assertEqual(adult.rehearsal.phase, 'live')
        self.assertEqual(started['session_brief']['opening'], choice['opening'])
        self.assertEqual(started['opening_guide'], preview['opening_guide'])
        provider.preparation_release.set()
        self.wait_until(lambda: adult.rehearsal.poll_preparation()['in_use'])
        self.assertEqual(provider.count('PRESESSION_PREPARATION'), 1)
        self.assertEqual(len(adult.rehearsal.engine.state.session_brief['prepared_investigations']), 3)
        self.assertEqual(adult.rehearsal.engine.state.family_context, [])
        prep_input = next(value for task, value, _ in provider.requests if task == 'PRESESSION_PREPARATION')
        self.assertEqual(prep_input['family_context'], [])
        self.assertEqual(prep_input['session_brief']['parent_request'], '')

    def test_ready_preview_and_live_session_share_one_parent_sayable_comparison(self):
        _, adult, bridge, provider, choice, child = self.family_recording()
        response = prepared_output()
        next_move = 'Suppose one road closed after you drew the map. What would you change?'
        response['investigations'][1]['compare'] = next_move
        with patch(__name__+'.prepared_output', return_value=response):
            preview = bridge.prepare(dict(starter={'id':choice['id']}, child_id=child))
            self.assertTrue(provider.preparation_started.wait(1))
            self.assertNotEqual(preview['opening_guide']['follow_up'], next_move)
            provider.preparation_release.set()
            self.wait_until(lambda: bridge.preview_status(preview['starter_id'])['status'] == 'READY')
        guide = bridge.preview_status(preview['starter_id'])['opening_guide']
        self.assertEqual(guide, dict(opening=choice['opening'], follow_up=next_move))
        started = self.start_bridge(bridge, preview)
        self.assertEqual(started['opening_guide'], guide)
        self.assertEqual(adult.rehearsal.view(started['session_id'], include_turns=True)['opening_guide'], guide)
        self.assertIsNone(bridge.preview_status(preview['starter_id'])['opening_guide'])
        self.assertEqual(provider.calls, 1)
        self.assertEqual(adult.rehearsal.engine.state.display_history, [])

    def test_catalog_conundrum_family_voice_preview_warms_and_starts_without_a_starter_id(self):
        from src.companion_recording import CompanionRecording
        from src.conundrums import prepare
        from src.family.companion import CompanionPilot

        family, provider = self.empty_voice_family()
        app = family.rehearsal
        family.companion = CompanionPilot(family, 'catalog-child')
        # An invitation created by the previous catalog can still be used. The
        # shared published feed no longer surfaces English-only draft works.
        inbox = family.companion.inbox({})
        self.assertFalse(any(c['id'].startswith('LA') for r in inbox['feed_rows'] for c in r['items']))
        expected = prepare({'id': 'LA031'})
        choice = dict(id=expected['conundrum_id'], title=expected['title'],
                      opening=f"{expected['situation']} {expected['question']}")
        family.companion._append('companion', 'Earlier invitation', [choice])
        self.assertNotIn('starter_id', expected)
        bridge = CompanionRecording(app, app)
        preview = bridge.prepare(dict(starter={'id': choice['id']}, child_id='catalog-child'))
        self.assertEqual(preview['opening_guide']['opening'], expected['kid_opening'])
        self.assertTrue(preview['opening_guide']['original_opening'].startswith(expected['situation']))
        self.assertEqual(preview['opening_guide']['follow_up'], expected['investigation'])
        self.assertTrue(provider.preparation_started.wait(1))
        opened = self.start_bridge(bridge, preview)
        self.assertEqual(opened['session_brief'], expected)
        self.assertEqual(opened['opening_guide'], preview['opening_guide'])
        self.assertEqual(app.engine.state.session_brief['conundrum_id'], choice['id'])
        self.assertEqual(app.engine.state.turns, {})
        provider.preparation_release.set()
        self.wait_until(lambda: app.poll_preparation()['in_use'])
        self.assertEqual(provider.count('PRESESSION_PREPARATION'), 1)
        packet = next(value for task, value, _ in provider.requests if task == 'PRESESSION_PREPARATION')
        self.assertEqual(packet['session_brief']['opening'], expected['kid_opening'])
        self.assertEqual(packet['session_brief']['situation'], expected['situation'])

    def test_conundrum_preparation_revalidates_the_selected_approach_and_setting(self):
        from src.conundrums import prepare

        family, provider = self.empty_voice_family()
        app = family.rehearsal
        selection = dict(id='LA022', approach='draw', setting='games')
        expected = prepare(selection)
        brief = app.prepare_starter(selection, child_id='catalog-child')
        app.warm_preparation(brief, **app.preparation_inputs(brief, child_id='catalog-child'))
        self.assertTrue(provider.preparation_started.wait(1))
        opened = app.begin_context(dict(adult_script_consent=True, input_kind='ADULT_AUDIO',
            child_id='catalog-child', child_assent=True, share_recording_transcript=True,
            starter=selection))
        self.assertEqual(opened['session_brief'], expected)
        provider.preparation_release.set()
        self.wait_until(lambda: app.poll_preparation()['in_use'])
        self.assertEqual(app.engine.state.session_brief['approach'], 'draw')
        self.assertEqual(app.engine.state.session_brief['setting'], 'games')
        self.assertEqual(app.engine.state.session_brief['first_move'], expected['first_move'])
        self.assertEqual(provider.count('PRESESSION_PREPARATION'), 1)
        packet = next(value for task, value, _ in provider.requests if task == 'PRESESSION_PREPARATION')
        self.assertEqual(packet['session_brief']['opening'], expected['first_move'])
        self.assertEqual(packet['session_brief']['situation'], expected['situation'])

    def test_generic_starter_does_not_reuse_another_childs_warm_context(self):
        from src.family.repository import Repository
        from src.family.service import FamilyService

        repo = Repository('sqlite:///:memory:', initialize=True)
        provider = PipelineProvider()
        family = FamilyService(repo, 'two-child-preparation', reasoner=self.reasoner(provider),
                               prepare_sessions=True)

        def cleanup():
            provider.preparation_release.set()
            family.close()
            repo.close()

        self.addCleanup(cleanup)
        family.onboard(dict(context_consent_active=True, parent_name='Parent',
                            child_name='Avery', child_id='child-a'))
        repo.add_person(family.family_id, 'CHILD', 'Blair', 'child-b')
        app = family.rehearsal
        selection = {'id': 'EA003'}
        brief = app.prepare_starter(selection, child_id='child-a')

        def context(child_id, *args, **kwargs):
            return [dict(record_kind='INTEREST_TOPIC', text='Private context for '+child_id,
                         basis='PARENT_REPORTED', source_refs=[])]

        with patch.object(family, '_starter_context', side_effect=context):
            first = app.warm_preparation(brief, **app.preparation_inputs(brief, child_id='child-a'))
            self.assertTrue(provider.preparation_started.wait(1))
            app.begin_context(dict(adult_script_consent=True, input_kind='SYNTHETIC_TEXT',
                                   child_id='child-b', starter=selection))
            self.assertNotEqual(app.preparation_status()['id'], first['id'])
            provider.preparation_release.set()
            self.wait_until(lambda: app.poll_preparation()['in_use'])
        inputs = [value for task, value, _ in provider.requests if task == 'PRESESSION_PREPARATION']
        self.assertEqual(len(inputs), 2)
        self.assertEqual(inputs[0]['family_context'][0]['text'], 'Private context for child-a')
        self.assertEqual(inputs[1]['family_context'][0]['text'], 'Private context for child-b')
        self.assertEqual(app.context_session['child_id'], 'child-b')

    def test_family_source_changes_and_revocation_prevent_late_recorder_material(self):
        from src.family.companion_fixture import MAP_EVIDENCE
        for change in ('correction', 'delete', 'withdraw'):
            with self.subTest(change=change):
                family, adult, bridge, provider, choice, child = self.family_recording()
                preview = bridge.prepare(dict(starter={'id': choice['id']}, child_id=child))
                self.assertTrue(provider.preparation_started.wait(1))
                self.start_bridge(bridge, preview)
                token = adult.rehearsal.active_preparation['token']
                # Wait for the dispatched job itself after invalidation, so
                # this checks a genuinely late completion rather than a poll.
                pending = adult.rehearsal.session_preparer._records[token]['future']
                source = next(item for item in family.library()['sources'] if item['text'] == MAP_EVIDENCE)
                if change == 'correction':
                    family.note(dict(record_id=source['id'], revision=source['revision'],
                                     text='I meant the bus map, not the bike route.'))
                elif change == 'delete':
                    family.erase(dict(record_id=source['id'], revision=source['revision']))
                else:
                    family.onboard(dict(context_consent_active=False))
                self.assertEqual(family.rehearsal.preparation_status()['status'], 'NOT_REQUESTED')
                self.assertEqual(adult.rehearsal.preparation_status()['status'], 'NOT_REQUESTED')
                provider.preparation_release.set()
                pending.result(timeout=2)
                adult.rehearsal.poll_preparation()
                self.assertFalse(adult.rehearsal.preparation_status()['in_use'])
                self.assertNotIn('prepared_investigations', adult.rehearsal.engine.state.session_brief)
                self.assertEqual(adult.rehearsal.engine.state.display_history, [])

    def test_source_deletion_erases_untagged_derived_cards_learning_and_export_but_keeps_exposure_times(self):
        from src.family.companion_fixture import MAP_EVIDENCE

        family, adult, bridge, provider, choice, child = self.family_recording()
        preview = bridge.prepare(dict(starter={'id': choice['id']}, child_id=child))
        self.assertTrue(provider.preparation_started.wait(1))
        opened = self.start_bridge(bridge, preview)
        app = adult.rehearsal
        engine = app.engine
        engine.push(event('child-1', 'I would compare the two routes.', start=100))
        provider.offer_card = True
        independent_message = 'An independent comparison before preparation.'
        provider.card_message = independent_message
        old = engine.decide(300)
        self.assertTrue(old.get('issued'), old)
        engine.acknowledge_render(old['display_id'], 350)
        provider.offer_card = False
        provider.preparation_release.set()
        self.wait_until(lambda: app.poll_preparation()['in_use'])

        # Deliberately leave prepared_investigation_id null, as an imperfect
        # generator can use material without reporting its dependency ID.
        private_text = 'Source-derived private observation about the hidden route.'
        engine.push(event('child-2', 'What else could the map leave out?', start=600))
        provider.offer_card = True
        provider.card_message = private_text
        provider.card_opportunity = private_text
        provider.change = dict(relation='EXTENDS', evidence_turn_ids=['child-2'],
            contribution='A fixture comparison informed by prepared material.',
            advantage='An authored additional uncertainty to investigate.')
        snapshot = engine.state.snapshot(800)
        snapshot['delivery_policy'] = dict(cadence_is_target=True)
        pending = engine.prepare_snapshot(snapshot)
        derived = engine.commit(pending, 850)
        self.assertTrue(derived.get('issued'), derived)
        engine.acknowledge_render(derived['display_id'], 900)
        record = engine.state.display_history[-1]
        self.assertNotIn('prepared_investigation_id', record)
        provider.offer_card = False
        provider.change = None
        provider.offer_plan = True
        plan_snapshot = engine.state.snapshot(1000)
        plan_snapshot['delivery_policy'] = dict(cadence_is_target=True)
        plan_only = engine.commit(engine.prepare_snapshot(plan_snapshot), 1050)
        self.assertEqual(plan_only['decision'], 'WAIT', plan_only)
        self.assertIsNone(plan_only.get('error'))
        self.assertIsNone(engine.state.learning_history[-1]['display_id'])
        # A legacy runtime annotation may also survive a restored checkpoint;
        # it is not a permitted new v1.5 model-output field.
        engine.state.interaction_context = dict(summary=private_text, evidence_turn_ids=['child-2'],
                                               based_on_state_version=engine.state.version)
        provider.offer_plan = False
        self.assertIn(private_text, json.dumps(engine.state.snapshot(950)))
        self.assertIn(private_text, json.dumps(app.export_recording(opened['session_id'])))
        times = [(row['display_id'], row['issued_at_ms'], row['rendered_at_ms'])
                 for row in engine.state.display_history]
        count = automatic_set_count(engine.state.display_history, 1000)
        provider.offer_card = False
        provider.change = None
        source = next(item for item in family.library()['sources'] if item['text'] == MAP_EVIDENCE)
        family.erase(dict(record_id=source['id'], revision=source['revision']))

        # A previously prepared answer can still reach commit after the source
        # was erased. Its content must also stay out of persisted diagnostics.
        late = engine.commit(pending, 1090)
        self.assertFalse(late['displayed'])
        self.assertEqual(late['error'], 'SESSION_PREPARATION_INVALIDATED')
        self.assertEqual([r['display_id'] for r in engine.presentation(1000)['guidance_stack']],
                         [old['display_id']])
        self.assertNotIn(private_text, json.dumps(engine.state.snapshot(1000)))
        self.assertNotIn(private_text, json.dumps(app.export_recording(opened['session_id'])))
        self.assertNotIn(private_text, json.dumps(engine.state.learning_history))
        self.assertNotIn(private_text, json.dumps(engine.state.decisions))
        self.assertIsNone(engine.state.interaction_context)
        self.assertEqual([(row['display_id'], row['issued_at_ms'], row['rendered_at_ms'])
                          for row in engine.state.display_history], times)
        self.assertEqual(automatic_set_count(engine.state.display_history, 1000), count)
        self.assertEqual(engine.state.display_history[0]['guidance']['message'], independent_message)
        self.assertNotIn('guidance', engine.state.display_history[1])
        self.assertTrue(engine.state.display_history[1]['invalidated'])

    def test_checkpoint_restore_drops_ephemeral_preparation_but_keeps_authored_and_legacy_briefs(self):
        from src.family.repository import Repository
        from src.family.service import FamilyService

        for kind in ('automatic', 'authored', 'legacy'):
            with self.subTest(kind=kind):
                repo = Repository('sqlite:///:memory:', initialize=True)
                family = FamilyService(repo, 'restore-preparation-'+kind)
                try:
                    family.onboard(dict(context_consent_active=True, parent_name='Parent',
                                        child_name='Child', child_id='restore-child'))
                    app = family.rehearsal
                    selection, canonical = self.selection(app)
                    opened = app.begin_context(dict(adult_script_consent=True, input_kind='SYNTHETIC_TEXT',
                                                   child_id='restore-child', starter=selection))
                    checkpoint = repo.session(family.family_id, opened['session_id'])['checkpoint']
                    saved_brief = deepcopy(canonical)
                    if kind != 'legacy':
                        saved_brief['prepared_investigations'] = material_from_output(prepared_output())
                    if kind == 'automatic':
                        saved_brief['session_preparation'] = dict(id='process-local-guard',
                            origin='LLM_OPTIONAL_PRESESSION_MATERIAL',
                            evidence_status='HYPOTHETICAL_NOT_OBSERVED_OR_VERIFIED')
                    checkpoint['session_brief'] = saved_brief
                    repo.checkpoint(family.family_id, opened['session_id'], checkpoint)
                    app.forget()
                    restored = app.restore(opened['session_id'])
                    self.assertTrue(restored['restored'])
                    brief = app.engine.state.session_brief
                    if kind == 'automatic':
                        self.assertEqual(brief, canonical)
                        self.assertNotIn('prepared_investigations', brief)
                        self.assertNotIn('session_preparation', brief)
                    else:
                        self.assertEqual(brief, saved_brief)
                    self.assertEqual(app.engine.state.turns, {})
                finally:
                    family.close()
                    repo.close()

    def test_family_voice_preparation_uses_its_authenticated_history_without_current_speech(self):
        from src.companion_recording import CompanionRecording
        from src.family.companion import CompanionPilot
        from src.family.companion_fixture import PILOT_CHILD, PILOT_FAMILY, seed_companion_fixture
        from src.family.repository import Repository
        from src.family.service import FamilyService

        repo = Repository('sqlite:///:memory:', initialize=True)
        provider = PipelineProvider()
        family = FamilyService(repo, PILOT_FAMILY, family_voice=True, transcribe=self.speech(),
                               reasoner=self.reasoner(provider), prepare_sessions=True)

        def cleanup():
            provider.preparation_release.set()
            family.close()
            repo.close()

        self.addCleanup(cleanup)
        seed_companion_fixture(family)
        family.companion = CompanionPilot(family, PILOT_CHILD)
        bridge = CompanionRecording(family.rehearsal, family.rehearsal)
        choice = family.companion.inbox({})['messages'][-1]['choices'][0]
        preview = bridge.prepare(dict(starter={'id': choice['id']}, child_id=PILOT_CHILD))
        self.assertTrue(provider.preparation_started.wait(1))
        packet = next(value for task, value, _ in provider.requests if task == 'PRESESSION_PREPARATION')
        exact = {tuple(ref.values()) for ref in choice['source_refs']}
        grounding = [row for row in family._starter_context(PILOT_CHILD)
                     if any(tuple(ref.values()) in exact for ref in row['source_refs'])]
        related = family._starter_context(PILOT_CHILD, choice['opening'])
        allowed = [*grounding, *(row for row in related if row not in grounding)][:3]
        self.assertTrue(packet['family_context'])
        self.assertEqual(packet['family_context'], [{key: row[key] for key in ('record_kind', 'text', 'basis')}
                                                  for row in allowed])
        self.assertNotIn('session_evidence', packet)
        self.assertNotIn('source_refs', str(packet))
        self.start_bridge(bridge, preview)
        provider.preparation_release.set()
        self.wait_until(lambda: family.rehearsal.poll_preparation()['in_use'])
        self.assertEqual(family.rehearsal.context_session['child_id'], PILOT_CHILD)


class SessionPreparationBudgetTests(unittest.TestCase):
    @staticmethod
    def provider(limit):
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'OFFLINE_NOT_A_KEY', 'EDE_MODEL': 'OFFLINE'}, clear=True):
            return OpenAIReasoner(allow_paid_api=True, max_calls=limit, stream=False)

    @staticmethod
    def invoke(provider, task):
        return provider.request(dict(state_version=0), prompt='Offline transport check',
            output_schema=dict(type='object'), max_output_tokens=32, task=task)

    @staticmethod
    def response():
        result = BytesIO(json.dumps(dict(status='completed', model='OFFLINE', usage={},
            output=[dict(content=[dict(type='output_text', text='{}')])])).encode())
        result.headers = {'Content-Type': 'application/json'}
        return result

    def test_one_shared_request_limit_counts_inflight_preparation_before_coaching(self):
        provider = self.provider(1)
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        sent = []

        def transport(request, **kwargs):
            sent.append(request)
            entered.set()
            if not release.wait(3):
                raise AssertionError('Budget test did not release HTTP fixture')
            return self.response()

        with patch('src.ede.reasoner.urlopen', side_effect=transport):
            with ThreadPoolExecutor(max_workers=2) as pool:
                prep = pool.submit(self.invoke, provider, 'PRESESSION_PREPARATION')
                self.assertTrue(entered.wait(1))
                coaching = pool.submit(self.invoke, provider, 'COACHING')
                try:
                    with self.assertRaisesRegex(ProviderError, 'CALL_BUDGET_EXHAUSTED'):
                        coaching.result(timeout=1)
                    self.assertEqual(provider.calls, 1)
                    self.assertEqual(len(sent), 1)
                finally:
                    release.set()
                self.assertEqual(prep.result(timeout=1), {})

    def test_budget_reservation_does_not_lock_entire_preparation_http_request(self):
        provider = self.provider(2)
        both_entered, release = Event(), Event()
        self.addCleanup(release.set)
        sent, lock = [], Lock()

        def transport(request, **kwargs):
            with lock:
                sent.append(request)
                if len(sent) == 2:
                    both_entered.set()
            if not release.wait(3):
                raise AssertionError('Concurrent HTTP fixtures never released')
            return self.response()

        with patch('src.ede.reasoner.urlopen', side_effect=transport):
            with ThreadPoolExecutor(max_workers=2) as pool:
                prep = pool.submit(self.invoke, provider, 'PRESESSION_PREPARATION')
                coaching = pool.submit(self.invoke, provider, 'COACHING')
                try:
                    self.assertTrue(both_entered.wait(1), 'Budget lock serialized the full HTTP operations')
                    self.assertEqual(provider.calls, 2)
                finally:
                    release.set()
                self.assertEqual(prep.result(timeout=1), {})
                self.assertEqual(coaching.result(timeout=1), {})
        self.assertEqual(len(sent), 2)


if __name__ == '__main__':
    unittest.main()
