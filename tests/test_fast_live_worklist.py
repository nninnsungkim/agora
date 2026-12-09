"""Logical-clock checks for the live card path, without provider traffic."""
from concurrent.futures import Future
from io import BytesIO
import json
from threading import Event, Lock, Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.ede.contracts import empty_attentive_guidance
from src.ede.fast_card import generate
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.reasoner import OpenAIReasoner, ProviderError
from src.iphone_experiment import Rehearsal
from src.session_starters import SessionWorkshop
from tests.test_guided_events import event


class Provider:
    prompt = 'Offline fixture.'
    max_output_tokens = 2000
    mode = 'REAL_LLM'

    def __init__(self):
        self.release = Event()
        self.ledger_started = Event()
        self.fast_packets = []
        self.kind = 'ELICIT'
        self.message = 'Who might have a reason to see it differently?'

    def request(self, packet, *, task, **options):
        if task == 'LIVE_CARD':
            self.fast_packets.append(packet)
            child = next(t for t in reversed(packet['session_evidence']) if t['speaker'] == 'CHILD')
            return dict(card=dict(message=self.message, kind=self.kind,
                                  evidence_turn_ids=[child['turn_id']]))
        if task == 'LIVE_LEDGER':
            self.ledger_started.set()
            if not self.release.wait(3):
                raise AssertionError('Ledger was never released.')
            result = empty_attentive_guidance(packet)
            result.pop('retire_display_id')
            return {**result, 'speaker_assignments': [], 'stack_updates': None}
        if task == 'DISCUSSION_SCOPE':
            return dict(state_version=packet['state_version'], changed_at_turn_id=None, recap_turn_id=None)
        raise AssertionError(task)


class FastLiveTests(unittest.TestCase):
    def setUp(self):
        self.clock = 0
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'offline'}):
            self.reasoner = GuidedReasoner(allow_paid_api=True, enable_search=False, fast_live=True, max_calls=None)
        self.provider = self.reasoner.provider = Provider()
        self.app = Rehearsal(reasoner=self.reasoner)
        patcher = patch.object(self.app, 'now', side_effect=lambda: self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.sid = self.app.begin(True, 'SYNTHETIC_TEXT', 'Who should keep the fossil?')['session_id']
        self.jobs = self.app.coaching_jobs
        self.addCleanup(self.jobs.close)
        self.addCleanup(self.provider.release.set)

    def say(self, at, tid, role, wording):
        self.clock = at
        self.app.ingest(self.sid, event(self.sid, event_id=tid, event_type='TRANSCRIPT_FINAL',
            turn_id=tid, speaker=role, speaker_id=role.lower(), role_source='MANUAL_INPUT',
            start_ms=at-500, end_ms=at, text=wording, speaker_confidence=1), include_diagnostics=False)

    def test_ready_plan_clue_issues_on_the_help_final_with_both_sources(self):
        clue = 'What if you slide a scrap under the paper bridge before adding coins?'
        route = dict(id='prepared-a1234567890bcdef', small_hint=clue,
                     help_trigger=dict(question='How can we stop the paper bridge from bending?',
                                       intent='METHOD', cues=['paper bridge', 'bending']))
        state = self.app.engine.state
        state.session_brief = {'prepared_investigations':[route]}
        self.jobs.refresh_prepared_investigations()
        self.say(1000, 'parent', 'PARENT', 'How could we fix the paper bridge before it starts bending?')
        self.say(2400, 'child', 'CHILD', 'I dunno.')
        card = state.active_card
        self.assertEqual(card['guidance']['message'], clue)
        self.assertEqual(card['guidance']['evidence_turn_ids'], ['parent','child'])
        self.assertEqual(card['guidance_source'], 'PREPARED_SESSION')
        self.assertEqual(card['prepared_investigation_id'], 'stuck_help_' + route['id'])
        self.assertEqual(card['issued_at_ms'], 2400)
        self.assertEqual(self.provider.fast_packets, [])
        self.assertIsNone(self.jobs.future)

    def test_ready_comparison_issues_on_a_confirmed_child_claim(self):
        from tests.test_prepared_transfer import CASES, option_for

        fixture = CASES[0]
        route = option_for(fixture)
        route['possibilities'][0]['contrast'] = dict(same='Same magnet', change='Material',
            first_case='Steel washer', second_case='Aluminum can')
        state = self.app.engine.state
        state.session_brief = {'prepared_investigations':[route]}
        self.jobs.refresh_prepared_investigations()
        self.say(1000, 'parent', 'PARENT', fixture[1])
        self.say(2400, 'claim', 'CHILD', 'The magnet from our fridge today sticks to all metals.')
        card = state.active_card
        self.assertEqual(card['guidance']['message'], fixture[3])
        self.assertEqual(card['guidance']['evidence_turn_ids'], ['claim'])
        self.assertEqual(card['guidance_source'], 'PREPARED_SESSION')
        self.assertEqual(card['prepared_investigation_id'], route['id'])
        self.assertEqual(card['issued_at_ms'], 2400)
        self.assertEqual(self.provider.fast_packets, [])
        self.assertIsNone(self.jobs.future)

    def test_prepared_material_is_available_when_the_child_refers_to_a_shared_object(self):
        question = 'What do you hear if you clap close to the wall, then farther away?'
        state = self.app.engine.state
        state.session_brief = {'prepared_investigations': [dict(
            id='prepared-a1234567890bcdef', compare=question,
            skip_when='They have tried clapping from two distances.',
            resource=dict(kind='TRY', anchor_terms=['wall', 'echo'], focus_terms=['distance'],
                cases=dict(same='same wall and clap', change='distance',
                           first_case='close to wall', second_case='farther away'),
                already=['clapped from two distances']))]}
        self.jobs.refresh_prepared_investigations()
        self.say(1000, 'p1', 'PARENT', 'What do you hear when you clap near the wall?')
        self.say(2400, 'c1', 'CHILD', 'It sounds kind of weird over here.')
        self.jobs.future.result(timeout=2)
        self.assertEqual(self.provider.fast_packets[0]['plan']['prepared_material'][0]['question'], question)

    def first_card(self):
        self.say(1000, 'p1', 'PARENT', 'Who should keep the fossil?')
        self.say(2400, 'c1', 'CHILD', 'I think the people who found it should get to pick.')
        self.jobs.future.result(timeout=2)
        self.clock = 2500
        self.jobs.pump(self.clock)
        card = self.app.engine.state.active_card
        self.assertEqual(card['kind'], 'ELICIT')
        self.app.engine.acknowledge_render(card['display_id'], 2520)
        return self.app.engine.state.display_history[-1]

    def test_local_move_while_paid_draft_waits_records_its_terminal_disposition(self):
        self.first_card()
        self.provider.message = 'What might the finder lose if the fossil is moved?'
        self.say(3200, 'c2', 'CHILD', 'The people who found the bones might lose something.')
        self.jobs.future.result(timeout=2)
        self.jobs.pump(3250)
        pending_slot = self.jobs.cadence.slot
        work = self.jobs.ready_candidate['work_timing']['work_id']
        self.say(4800, 'c-stop', 'CHILD', 'Can we stop now?')
        self.assertEqual(self.app.engine.state.active_card['kind'], 'CLOSE')
        self.assertEqual([(row['reason'], row['display_id']) for row in pending_slot.get('fast_draft_outcomes', [])
                          if row['work_id'] == work], [('SUPERSEDED_BY_PREPARED_MOVE', None)])

    def test_conclusive_scope_failure_is_not_relabelled_as_unconfirmed(self):
        candidate, _ = self.echo_candidate()
        candidate['error'] = 'DRAFT_PREMISE_CHANGED'
        self.assertFalse(self.jobs._scope_pending(candidate, self.clock))
        self.assertEqual(candidate['error'], 'DRAFT_PREMISE_CHANGED')
        self.assertFalse(self.app.engine.commit(candidate, self.clock).get('issued'))

    def test_fast_card_issues_and_ages_while_background_work_is_pending(self):
        card = self.first_card()
        self.assertTrue(self.provider.ledger_started.wait(2))
        self.assertFalse(self.jobs.ledger_future.done())
        self.assertEqual(self.provider.fast_packets[0]['visible_points'], [])
        self.clock = 47400
        self.jobs.pump(self.clock)
        state = self.app.engine.state
        self.assertIsNone(state.active_card)
        earlier = next(row for row in state.display_history if row['display_id'] == card['display_id'])
        self.assertEqual(earlier['retirement_reason'], 'LIVE_CARD_AGED')
        self.assertEqual(earlier['guidance'], card['guidance'])
        self.assertFalse(earlier['invalidated'])

    def test_duplicate_wait_reuses_only_actual_null_then_dispatches_the_new_child_idea(self):
        # Exact wording of model-generated Bmr007 display 17, replayed at controlled times.
        message = 'What did you notice that made it seem like the first speaker reasserted the floor?'
        before = FastLiveTests()
        before.setUp()
        self.addCleanup(before.doCleanups)
        before.jobs.recent_null.for_slot = lambda send, guard, now: send

        def replay(case):
            original_request = case.provider.request
            waits = []

            def answer(packet, *, task, **options):
                if task == 'LIVE_CARD' and packet['session_evidence'][-1]['turn_id'] == 'c1':
                    waits.append(packet['state_version'])
                    return {'card': None}
                return original_request(packet, task=task, **options)

            def finish_work(at):
                case.jobs.future.result(timeout=2)
                case.clock = at + 30
                case.jobs.pump(case.clock)

            case.provider.message = message
            case.provider.request = answer
            case.say(1000, 'p', 'PARENT', 'How do we count the overlaps?')
            case.say(13700, 'c1', 'CHILD', 'I counted that as a two-person overlap.')
            finish_work(13700)
            for at in (15300, 16500, 17700):
                case.say(at, str(at), 'OTHER', 'Mm-hm.')
                finish_work(at)
            self.assertFalse(case.app.engine.state.display_history)
            case.say(18700, 'c2', 'CHILD', 'started speaking and then the f- the first person reasserted the floor kind of thing.')
            finish_work(18700)
            card = case.app.engine.state.active_card
            case.app.engine.acknowledge_render(card['display_id'], 18740)
            self.assertEqual(card['guidance']['message'], message)
            self.assertEqual(card['guidance']['evidence_turn_ids'], ['c2'])
            self.assertEqual(case.reasoner.card_kind, 'ELICIT')
            return (len(waits), case.jobs.recent_null.hits, card['issued_at_ms'],
                    card['guidance'], case.app.engine.state.display_history[-1]['rendered_at_ms'])

        baseline, optimized = replay(before), replay(self)
        self.assertEqual(baseline[:2], (4, 0))
        self.assertEqual(optimized[:2], (1, 3))
        self.assertEqual(baseline[2:], optimized[2:])

    def test_retires_after_four_completed_child_turns(self):
        card = self.first_card()
        for index in range(4):
            self.say(3000 + index * 500, f'c-new-{index}', 'CHILD', f'Here is another thought {index}.')
        self.assertFalse(any(row['display_id'] == card['display_id'] and row['stack_active']
                            for row in self.app.engine.state.display_history))

    def test_option_before_the_child_tries_is_withheld(self):
        self.provider.kind = 'OPTION'
        self.provider.message = 'Let the city borrow it.'
        self.say(1000, 'p1', 'PARENT', 'Who keeps the fossil?')
        self.say(2400, 'c1', 'CHILD', 'I think it depends.')
        self.jobs.future.result(timeout=2)
        self.jobs.pump(2500)
        self.assertEqual(len(self.provider.fast_packets), 1)
        self.assertFalse(self.app.engine.state.display_history)

    def test_stuck_help_needs_words_and_goes_through_the_same_engine(self):
        self.app.engine.state.session_brief = {'title': 'Fossil'}
        self.say(1000, 'p1', 'PARENT', 'Who keeps the fossil?')
        self.say(2000, 'c1', 'CHILD', 'Um…')
        self.assertFalse(self.app.engine.state.display_history)
        if self.jobs.future:
            self.jobs.future.result(timeout=2)
        self.say(3000, 'c2', 'CHILD', "Then, um, I don't know.")
        card = self.app.engine.state.active_card
        self.assertEqual(card['kind'], 'ELICIT')
        self.assertEqual(card['guidance_source'], 'PREPARED_SESSION')
        self.assertEqual(card['guidance']['evidence_turn_ids'], ['c2'])

    def test_korean_stuck_and_repeat_without_a_provider(self):
        from src.ede.prepared_cards import choose_stuck_help
        state = self.app.engine.state
        state.language = 'ko'
        self.assertIn('하나', choose_stuck_help({'text': '음, 잘 모르겠어.'}, state)['move'])
        self.assertIsNone(choose_stuck_help({'text': '음.'}, state))
        self.assertFalse(self.provider.fast_packets)

    def test_explicit_help_and_exit_are_distinct(self):
        from src.ede.child_signals import child_signal
        for phrase in ("I don't know. Just tell me the answer.", 'I give up.', 'I have no idea.',
                       'No clue.', 'idk', "I can't think of anything.", "What's the answer?",
                       '잘 모르겠는데.', '모르겠다.', '생각이 안 나.', '알려줘.', '답 뭐야?'):
            with self.subTest(phrase=phrase):
                self.assertEqual(child_signal(phrase), 'HELP_REQUEST')
        for phrase in ('Can I go play now?', 'Can we have pizza now?', 'I want to stop.', '그만할래.'):
            with self.subTest(phrase=phrase):
                self.assertEqual(child_signal(phrase), 'CLOSE')
        for phrase in ("I don't want to sell it.", 'They should stop digging.',
                       'No more museums…', '그만큼', 'Um…'):
            with self.subTest(phrase=phrase):
                self.assertIsNone(child_signal(phrase))

    def test_dinosaur_glossary_revision_and_close_use_actual_child_words(self):
        self.say(1000, 'p15', 'PARENT', 'Hmm, what if more people voted for one head, but then they found a new '
                 'fragment that fit the other head. What would you want the museum to show?')
        self.say(3000, 'c16', 'CHILD', "What's a fragment?")
        state = self.app.engine.state
        definition = state.active_card
        self.assertEqual(definition['kind'], 'DEFINE')
        self.assertEqual(definition['guidance']['evidence_turn_ids'], ['p15', 'c16'])
        self.assertIn('people voted for one head, but they found a new fragment that fit the other head',
                      definition['guidance']['message'])
        self.app.engine.acknowledge_render(definition['display_id'], 3030)
        self.say(5000, 'c20', 'CHILD', 'The other head gets a red X. No wait, a question mark.')
        notice = state.active_card
        self.assertEqual(notice['kind'], 'NOTICE')
        self.assertEqual(notice['issued_at_ms'], 5000)
        self.assertIn('“a question mark', notice['guidance']['message'])
        self.app.engine.acknowledge_render(notice['display_id'], 5030)
        self.say(7030, 'c23', 'CHILD', 'Can I go play now?')
        close = state.active_card
        self.assertEqual(close['kind'], 'CLOSE')
        self.assertEqual(close['issued_at_ms'], 7030)
        self.assertFalse(any(row.get('stack_active') for row in state.display_history[:-1]))
        self.assertNotIn('?', close['guidance']['message'])
        self.assertEqual(close['guidance']['evidence_turn_ids'], ['c20', 'c23'])
        self.assertFalse(self.app.engine.closed)
        self.assertFalse(self.provider.fast_packets)

    def test_superseded_card_does_not_return(self):
        first = self.first_card()
        self.say(4000, 'c-next', 'CHILD', 'First I would make it red. No wait, blue.')
        engine = self.app.engine
        second = engine.state.active_card
        self.assertEqual(second['kind'], 'NOTICE')
        self.assertEqual(second['issued_at_ms'], 4000)
        engine.acknowledge_render(second['display_id'], 4030)
        rows = engine.state.display_history
        self.assertEqual(rows[0]['display_id'], first['display_id'])
        self.assertEqual(rows[0]['retirement_reason'], 'SUPERSEDED')
        with engine.lock:
            self.jobs._expire_live_cards(54_000)
        self.assertIsNone(engine.state.active_card)

    def check_child_request_during_gap(self, words, language, kind, expected):
        previous = self.first_card()
        state = self.app.engine.state
        state.language = language
        received = previous['rendered_at_ms'] + 2000
        self.say(received, 'c-help', 'CHILD', words)
        card = state.active_card
        self.assertEqual(card['kind'], kind)
        self.assertIn('c-help', card['guidance']['evidence_turn_ids'])
        self.assertEqual(card['guidance_source'], 'PREPARED_SESSION')
        self.assertIn(expected, card['guidance']['message'])
        self.assertLessEqual(card['issued_at_ms'] - received, 3000)
        self.assertFalse(self.app.engine.closed)

    def test_english_help_during_reading_time(self):
        self.check_child_request_during_gap("I don't know.", 'en', 'ELICIT', 'part')

    def test_korean_help_during_reading_time(self):
        self.check_child_request_during_gap('몰라.', 'ko', 'ELICIT', '하나')

    def test_close_during_reading_time(self):
        self.check_child_request_during_gap('Can we stop now?', 'en', 'CLOSE', 'stop')

    def test_definition_during_reading_time(self):
        self.check_child_request_during_gap("What's a fragment?", 'en', 'DEFINE', 'broken piece')

    def test_ordinary_local_followup_keeps_reading_time(self):
        previous = self.first_card()
        self.say(3600, 'p2', 'PARENT', 'Which one do you pick?')
        self.say(4520, 'c2', 'CHILD', 'The blue one.')
        self.jobs.pump(8519)
        self.assertEqual(self.app.engine.state.active_card['display_id'], previous['display_id'])
        self.clock = 8520
        self.jobs.pump(self.clock)
        card = self.app.engine.state.active_card
        self.assertEqual(card['guidance']['message'], 'What made you pick that one?')
        self.assertEqual(card['issued_at_ms'] - previous['rendered_at_ms'], 6000)

    def test_waiting_view_releases_mutation_lock_and_limits_concurrent_readers(self):
        from src.iphone_experiment import Handler
        jobs = self.jobs
        pending = Future()
        jobs.future = pending
        self.addCleanup(pending.cancel)
        lock = Lock()
        handler = SimpleNamespace(server=SimpleNamespace(request_lock=lock), rehearsal=self.app)
        state = self.app.engine.state
        packet = json.dumps(dict(wait_for_coach=True, session_id=self.sid, after_state_version=state.version,
                                 after_presentation_revision=state.presentation_revision))
        waiting = Event()
        observed = []
        def finish_generation():
            if waiting.wait(1):
                with lock:
                    observed.append(jobs.wait_for_view((pending,), .01))
                    pending.set_result(None)
        worker = Thread(target=finish_generation)
        from concurrent.futures import wait as wait_for_future
        def observe_wait(*args, **kwargs):
            waiting.set()
            return wait_for_future(*args, **kwargs)
        with patch('src.coaching_jobs.wait', side_effect=observe_wait):
            worker.start()
            self.assertTrue(Handler._wait_for_coaching_view(handler, packet))
            worker.join(1)
        self.assertFalse(worker.is_alive())
        self.assertEqual(observed, [False])
        jobs.future = None
        with patch.object(jobs, 'view_futures') as active:
            Handler._wait_for_coaching_view(handler, packet.replace(self.sid, 'another-session'))
            active.assert_not_called()

    def test_prepares_next_turn_in_gap_and_preserves_it_across_a_parent_handoff(self):
        first = self.first_card()
        self.provider.message = 'What might the finder lose if the fossil is moved?'
        self.say(3100, 'c2', 'CHILD', 'The people who found the bones might lose something.')
        self.assertEqual(self.jobs.cadence.slot['gap_draft_basis']['turn_id'], 'c2')
        self.jobs.future.result(timeout=2)
        self.jobs.pump(3150)
        self.assertIsNotNone(self.jobs.ready_candidate)
        self.say(4100, 'p2', 'PARENT', 'Go on.')
        self.jobs.pump(8519)
        self.assertEqual(self.jobs.release_in(8519), 1)
        self.assertEqual(self.app.engine.state.active_card['display_id'], first['display_id'])
        self.clock = 8520
        self.jobs.pump(self.clock)
        card = self.app.engine.state.active_card
        self.assertEqual(card['guidance']['message'], self.provider.message)
        self.assertEqual(card['issued_at_ms'] - self.app.engine.state.display_history[0]['rendered_at_ms'], 6000)
        self.assertEqual([p['session_evidence'][-1]['turn_id'] for p in self.provider.fast_packets], ['c1','c2'])

    def test_new_child_answer_replaces_a_speculative_draft_without_double_dispatch(self):
        self.first_card()
        self.app.engine.state.controls['context_consent_active'] = True
        self.provider.message = 'What might the finder lose if the fossil is moved?'
        self.say(3200, 'c2', 'CHILD', 'The people who found the bones might lose something.')
        self.jobs.future.result(timeout=2)
        self.jobs.pump(3250)
        self.provider.message = 'Who could make a copy without damaging the original?'
        self.say(4800, 'c3', 'CHILD', 'A copy for the town would let the museum borrow it.')
        self.jobs.future.result(timeout=2)
        self.jobs.pump(4900)
        self.assertEqual(self.jobs.cadence.slot['superseded_gap_draft']['previous_turn_id'], 'c2')
        self.jobs.pump(8519)
        self.assertEqual(len(self.app.engine.state.display_history), 1)
        self.clock = 8520
        self.jobs.pump(self.clock)
        card = self.app.engine.state.active_card
        self.assertEqual(card['guidance']['message'], self.provider.message)
        self.assertEqual(card['guidance']['evidence_turn_ids'], ['c3'])
        self.assertEqual([p['session_evidence'][-1]['turn_id'] for p in self.provider.fast_packets],
                         ['c1','c2','c3'])

    def replay_split_minute(self, scope_field=None):
        """Archived ICSI Bmr007 draft #35; only the scope verdict and clock are fixtures."""
        self.first_card()
        message = 'What would your script do with one minute that starts clear and then gets overlapped?'
        checked = []
        request = self.provider.request

        def archived(packet, *, task, **options):
            if task == 'LIVE_CARD':
                self.provider.fast_packets.append(packet)
                if packet['session_evidence'][-1]['turn_id'] != 't24':
                    return {'card': None}
                return dict(card=dict(message=message, evidence_turn_ids=['t24'],
                                      kind='COUNTEREXAMPLE', practice='critical_thinking'))
            if task == 'DISCUSSION_SCOPE' and packet.get('candidate_message') == message:
                checked.append([t['turn_id'] for t in packet['new_turns']])
                verdict = dict(state_version=packet['state_version'], changed_at_turn_id=None, recap_turn_id=None)
                if scope_field:
                    verdict[scope_field] = 't25'
                return verdict
            return request(packet, task=task, **options)

        self.provider.request = archived
        self.say(3200, 't24', 'CHILD', 'which divides things into individual minutes,')
        self.jobs.future.result(timeout=2)
        self.jobs.pump(3250)
        self.assertIsNotNone(self.jobs.ready_candidate)
        words = {'changed_at_turn_id': 'Another question is whether the speakers met before.',
                 'recap_turn_id': "We mark the minute as mixed if it switches.",
                 'draft_premise_changed_at_turn_id': "Wait, we actually count seconds now."}
        self.say(4800, 't25', 'CHILD', words.get(scope_field, 'of which we ended up with forty five, and a little bit.'))
        for at in (4900, 8500, 8520, 8600, 8750):
            if self.jobs.scope_probe:
                self.jobs.scope_probe['future'].result(timeout=2)
            self.clock = at
            self.jobs.pump(at)
        self.assertIn(['t25'], checked)
        cards = [c for c in self.app.engine.state.display_history if c['guidance']['message'] == message]
        outcomes = [row for slot in self.jobs.cadence.slots for row in slot.get('fast_draft_outcomes', ())
                    if row['latest_child_turn_id'] == 't24']
        self.assertEqual(len(outcomes), 1)
        outcome = outcomes[0]
        self.assertEqual(outcome['cited_turn_ids'], ['t24'])
        self.assertEqual(outcome['generation_status'], 'VALIDATED')
        self.assertTrue(outcome['work_id'])
        return cards, outcome

    def test_archived_split_measurement_question_is_released_after_confirmed_continuation(self):
        cards, outcome = self.replay_split_minute()
        self.assertEqual(len(cards), 1)
        self.assertGreaterEqual(cards[0]['issued_at_ms'], 8520)
        self.assertEqual(outcome['display_id'], cards[0]['display_id'])
        self.assertEqual(outcome['reason'], 'ISSUED')

    def test_split_utterance_can_answer_the_pending_question(self):
        cards, outcome = self.replay_split_minute('recap_turn_id')
        self.assertFalse(cards)
        self.assertEqual(outcome['reason'], 'SUGGESTION_ALREADY_PROPOSED')

    def test_split_utterance_can_switch_tasks(self):
        cards, outcome = self.replay_split_minute('changed_at_turn_id')
        self.assertFalse(cards)
        self.assertEqual(outcome['reason'], 'DISCUSSION_CHANGED')

    def test_split_utterance_can_change_the_premise(self):
        cards, outcome = self.replay_split_minute('draft_premise_changed_at_turn_id')
        self.assertFalse(cards)
        self.assertEqual(outcome['reason'], 'DRAFT_PREMISE_CHANGED')

    def echo_candidate(self, *, reply='instruction.', latest_voice='child'):
        """Archived Bed016 turn IDs are kept intact; real words and fixed original role map."""
        turns = [
            ('t318', 'OTHER', 'I guess if anybody has additional suggestions, w- Yeah.'),
            ('t319', 'CHILD', 'I mean maybe the "where is something" question as a whole, you know, can be construed as, u- i- locational versus instructional request.'),
            ('t320', 'CHILD', "So, if we're not talk about the lexic-"),
            ('t321', 'OTHER', 'Location versus what?'),
            ('t322', 'CHILD', reply)]
        with patch.object(self.jobs, 'pump'):
            for i, (tid, role, text) in enumerate(turns):
                at = 1000 + i*1000
                self.clock = at
                self.app.ingest(self.sid, event(self.sid, event_id=tid, event_type='TRANSCRIPT_FINAL',
                    turn_id=tid, speaker=role, speaker_id=latest_voice if tid == 't322' else role.lower(),
                    role_source='MANUAL_INPUT', start_ms=at-500, end_ms=at, text=text,
                    speaker_confidence=1), include_diagnostics=False)
        message = 'When you say “locational versus instructional request,” what example would help show the difference?'
        self.provider.request = lambda *a, **k: dict(card=dict(
            message=message, evidence_turn_ids=['t319'], kind='ELICIT', practice='critical_thinking'))
        state = self.app.engine.state
        self.jobs.cadence.observe(state.latest_turn(), state.controls, self.clock)
        snap = state.snapshot(self.clock)
        snap['delivery_policy'] = self.jobs.cadence.policy()
        candidate = self.app.engine.prepare_snapshot(snap)
        return candidate, message

    def test_archived_earlier_claim_is_checked_from_its_source_through_latest_child_echo(self):
        candidate, message = self.echo_candidate()
        engine = self.app.engine
        self.assertIsNone(candidate['error'])
        self.assertEqual(candidate['fast_draft']['scope_anchor_turn_id'], 't319')
        self.assertFalse(engine.commit(candidate, self.clock).get('issued'))
        packets = []

        def scope(packet, *, task, **kwargs):
            self.assertEqual(task, 'DISCUSSION_SCOPE')
            packets.append(packet)
            return dict(state_version=packet['state_version'], changed_at_turn_id=None, recap_turn_id=None)

        self.provider.request = scope
        self.jobs.ready_candidate = candidate
        self.assertTrue(self.jobs._scope_pending(candidate, self.clock))
        self.jobs.scope_probe['future'].result(timeout=2)
        self.jobs._finish_scope_probe(self.clock + 40, True)
        # t321 belongs to a third participant; it remains ineligible as coaching evidence.
        self.assertEqual([[t['turn_id'] for t in p['new_turns']] for p in packets], [['t320','t322']])
        self.assertFalse(self.jobs._scope_pending(candidate, self.clock + 50))
        result = engine.commit(candidate, self.clock + 50)
        self.assertTrue(result.get('issued'), result)
        self.assertEqual(engine.state.active_card['guidance']['message'], message)
        self.assertEqual(engine.state.active_card['guidance']['evidence_turn_ids'], ['t319'])

    def test_earlier_citation_does_not_excuse_a_new_child_answer(self):
        candidate, _ = self.echo_candidate(reply='A request for directions tells you which steps to take.')
        self.assertEqual(candidate['validation_error'], 'INVALID_FAST_CARD_EVIDENCE')
        self.assertEqual(candidate['fast_draft']['generation_status'], 'MISSING_LATEST_CHILD')
        self.assertFalse(self.app.engine.commit(candidate, self.clock).get('issued'))

    def test_echo_by_another_voice_cannot_assign_the_previous_child_claim_to_them(self):
        candidate, _ = self.echo_candidate(latest_voice='another-child')
        self.assertEqual(candidate['validation_error'], 'INVALID_FAST_CARD_EVIDENCE')
        self.assertNotIn('scope_anchor_turn_id', candidate['fast_draft'])
        self.assertFalse(self.app.engine.commit(candidate, self.clock).get('issued'))

    def test_scope_capacity_cannot_release_earlier_citation_or_start_another_request(self):
        candidate, _ = self.echo_candidate()
        self.jobs.cadence.slot['scope_checks'] = [dict(status='SAME'), dict(status='SAME')]
        self.provider.request = lambda *a, **k: self.fail('Unexpected model call at capacity')
        for at in range(self.clock, self.clock + 250, 10):
            self.assertTrue(self.jobs._scope_pending(candidate, at))
        self.assertFalse(self.jobs._scope_pending(candidate, self.jobs.cadence.deadline))
        self.assertEqual(candidate['error'], 'DISCUSSION_SCOPE_UNCONFIRMED')
        self.assertFalse(self.app.engine.commit(candidate, self.jobs.cadence.deadline).get('issued'))

    def test_correction_during_echo_check_cannot_reintroduce_old_words(self):
        candidate, _ = self.echo_candidate()
        self.jobs.ready_candidate = candidate
        packet = self.jobs._scope_packet(candidate)
        candidate['scope_checked_through'] = packet['new_turns']
        with patch.object(self.jobs, 'pump'):
            self.app.ingest(self.sid, event(self.sid, event_id='correct-t319', event_type='TRANSCRIPT_CORRECTED',
                transcript_version=2, turn_id='t319', text='I meant an entirely different category.',
                speaker='CHILD', speaker_id='child', role_source='PARENT_CORRECTION',
                start_ms=1500, end_ms=2000, speaker_confidence=1), include_diagnostics=False)
        self.assertFalse(self.app.engine.commit(candidate, self.clock).get('issued'))
        self.assertFalse(self.app.engine.state.display_history)

    def test_consent_withdrawal_after_echo_check_cannot_release_draft(self):
        candidate, _ = self.echo_candidate()
        self.jobs.ready_candidate = candidate
        candidate['scope_checked_through'] = self.jobs._scope_packet(candidate)['new_turns']
        self.app.engine.controls(consent_active=False)
        self.assertFalse(self.app.engine.commit(candidate, self.clock).get('issued'))
        self.assertFalse(self.app.engine.state.display_history)

    def test_active_scope_check_and_new_card_generation_overlap(self):
        first = self.first_card()
        scope_entered = Event()
        release_scope = Event()
        second_draft = Event()
        request = self.provider.request
        self.addCleanup(release_scope.set)

        def timed_request(packet, *, task, **options):
            if task == 'DISCUSSION_SCOPE':
                scope_entered.set()
                if not release_scope.wait(3):
                    raise AssertionError('The scope check was never released.')
            if task == 'LIVE_CARD':
                second_draft.set()
            return request(packet, task=task, **options)

        self.provider.request = timed_request
        self.provider.message = 'Who would be able to learn something from the bones?'
        self.say(8400, 'c-next', 'CHILD', 'I could sell the bones to pay for the rest of the dig.')
        self.assertTrue(scope_entered.wait(2))
        self.assertTrue(second_draft.wait(2))
        self.assertFalse(self.jobs.scope_probe['future'].done())
        self.assertEqual(self.app.engine.state.active_card['display_id'], first['display_id'])
        release_scope.set()
        self.jobs.scope_probe['future'].result(timeout=2)
        self.jobs.future.result(timeout=2)
        self.jobs.pump(8520)
        self.assertEqual(self.app.engine.state.active_card['guidance']['message'], self.provider.message)

    def test_verified_fact_is_never_a_live_point_after_four_later_turns(self):
        words = 'A fossil preparator can remove rock from around a fossil.'
        turns = [dict(turn_id='c1', speaker='CHILD', speaker_id='child', text='How do they find the bone?',
                      transcript_status='FINAL', asr_confidence=1, speaker_confidence=1,
                      start_ms=1, end_ms=100)]
        turns.extend(dict(turns[0], turn_id=f'p{i}', speaker='PARENT', speaker_id='parent', text='Tell me.',
                          start_ms=i*100, end_ms=(i+1)*100) for i in range(1, 5))
        self.provider.request = lambda *a, **k: dict(card=dict(message=words, kind='FACT', evidence_turn_ids=['c1']))
        snap = dict(state_version=5, now_ms=900, controls={}, session_evidence=turns,
                    knowledge_context=dict(review_status='SOURCE_CHECKED_BY_AGENT', requested_for_turn_ids=['c1'],
                                           retrieved_at_ms=400, expires_at_ms=1000,
                                           notes=[dict(source_id='museum', facts=[words])]))
        self.assertEqual(generate(self.reasoner, snap)[1], None)
        snap['session_evidence'].pop()
        self.assertEqual(generate(self.reasoner, snap)[1], 'FACT')


class ParentTopicTests(unittest.TestCase):
    def test_original_opening_used_in_both_languages(self):
        starter = SessionWorkshop()
        for language, setup, question in [
            ('en', 'Fossil hunters find the skeleton of a dinosaur nobody has seen before. They get to decide where it goes.',
             'If you were there when they uncovered it, what would you want them to do with it?'),
            ('ko', '화석을 발견했어요. 연구소와 마을이 모두 관심을 보여요.', '너라면 이 화석을 어디로 보내고 싶어？'),
        ]:
            with self.subTest(language=language):
                brief = starter.use_topic({'prompt': f'{setup} {question}'}, language=language)['brief']
                self.assertEqual(brief['opening'], question)
                self.assertEqual(brief['inquiry_routes'][0]['opening'], question)
                self.assertEqual(brief['origin'], 'PARENT_TOPIC')


class ProviderBudgetTests(unittest.TestCase):
    def test_continuous_runtime_and_explicit_evaluation_cap(self):
        def response(*args, **kwargs):
            return BytesIO(json.dumps(dict(status='completed', usage={}, output=[dict(content=[
                dict(type='output_text', text='{}')])])).encode())

        options = dict(prompt='Fixture.', output_schema={}, max_output_tokens=32)
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'fixture'}), patch('src.ede.reasoner.urlopen', response):
            unlimited = OpenAIReasoner(allow_paid_api=True, max_calls=None, stream=False, model='fixture')
            for version in range(101):
                unlimited.request(dict(state_version=version), **options)
            self.assertEqual(unlimited.calls, 101)
            bounded = OpenAIReasoner(allow_paid_api=True, max_calls=1, stream=False, model='fixture')
            bounded.request(dict(state_version=1), **options)
            with self.assertRaisesRegex(ProviderError, 'CALL_BUDGET_EXHAUSTED'):
                bounded.request(dict(state_version=2), **options)
