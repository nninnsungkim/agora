"""Evaluation setup/transport boundaries; no model quality or provider calls."""
from copy import deepcopy
from functools import cached_property
import json
from threading import Event
import unittest

from evaluations.family_context.compare_compiled_context import SOURCE
from evaluations.family_context.session_preparation import (
    LIMITS, build_preparation_input, material_from_output, normalized_common_snapshot,
)
from evaluations.speech_pilot.fixed_coach import read
from src.ede.reasoner import ProviderError
from src.session_preparation import SessionPreparation, PREPARATION_SCHEMA
from src.session_preparation import material_from_output as production_material
from tests.archive_fixtures import requires_archive


class SessionPreparationTests(unittest.TestCase):
    @cached_property
    def base(self):
        return read(SOURCE)

    def fixture(self):
        return dict(investigations=[dict(distinction='A distinct idea '+str(index),
            compare='Imagine comparison '+str(index), leave_to_child='Choose what to test.',
            skip_when='Already explored.') for index in range(3)])

    @requires_archive(SOURCE)
    def test_common_setup_changes_only_brief_and_title_without_mutating_original(self):
        before = deepcopy(self.base)
        normalized, provenance = normalized_common_snapshot(self.base)
        self.assertEqual(self.base, before)
        self.assertEqual({key for key in self.base if self.base[key] != normalized[key]},
                         {'session_brief', 'active_topic'})
        setup = next(turn for turn in self.base['session_evidence']
                     if turn['turn_id'] == provenance['source_turn_id'])
        self.assertEqual(setup['speaker'], 'PARENT')
        self.assertEqual(normalized['session_brief']['opening'], setup['text'])
        self.assertEqual(provenance['preparation_cutoff_ms'], setup['end_ms'])
        self.assertLessEqual(setup['end_ms'], provenance['first_later_learner_start_ms'])
        substantive = next(turn for turn in self.base['session_evidence']
                           if turn['speaker'] == 'CHILD' and len(turn['text'].split()) > 10)
        self.assertLess(setup['end_ms'], substantive['start_ms'])
        self.assertEqual(provenance['old_brief'], before['session_brief'])
        self.assertEqual(provenance['new_brief'], normalized['session_brief'])
        self.assertEqual(normalized['session_brief']['evidence_status'],
                         'SETUP_NOT_CONVERSATION_EVIDENCE')

    @requires_archive(SOURCE)
    def test_preparation_packet_cannot_see_current_answer_ids_or_coaching(self):
        normalized, _ = normalized_common_snapshot(self.base)
        packet = build_preparation_input(normalized)
        self.assertEqual(set(packet), {'state_version', 'session_brief', 'historical_evidence',
                                      'family_context', 'evaluation_context'})
        self.assertEqual(packet['state_version'], 0)
        self.assertEqual(packet['historical_evidence'], self.base['historical_evidence'])
        self.assertEqual(packet['family_context'], self.base['family_context'])
        self.assertEqual(len(packet['historical_evidence']), 4)
        serialized = json.dumps(packet)
        for turn in self.base['session_evidence']:
            self.assertNotIn(turn['turn_id'], serialized)
            if turn['speaker'] == 'CHILD':
                self.assertNotIn(turn['text'], [packet['session_brief']['opening']])
                if len(turn['text'].split()) > 10:
                    self.assertNotIn(turn['text'], serialized)
        normalized['guidance_history'] = [{'guidance': 'An undisclosed previous card.'}]
        normalized['latest_turn'] = {'text': 'An undisclosed new child answer.'}
        self.assertEqual(build_preparation_input(normalized), packet)

    @requires_archive(SOURCE)
    def test_missing_or_unreliable_setup_fails_without_inventing_an_opening(self):
        with self.assertRaisesRegex(ValueError, 'Normalize'):
            build_preparation_input(self.base)
        for turn in self.base['session_evidence']:
            if 'case for living in florida' in turn['text'].casefold():
                turn['asr_confidence'] = .1
        with self.assertRaisesRegex(ValueError, 'eligible recorded educator'):
            normalized_common_snapshot(self.base)

    def test_material_preserves_every_text_and_content_ids_are_stable(self):
        output = self.fixture()
        output['investigations'][0]['compare'] = '  Imagine a comparison — then decide.  '
        before = deepcopy(output)
        first = material_from_output(output)
        self.assertEqual(output, before)
        self.assertEqual(first, material_from_output(deepcopy(output)))
        for source, option in zip(output['investigations'], first):
            self.assertEqual({key: option[key] for key in LIMITS}, source)
        reordered = material_from_output(dict(investigations=list(reversed(output['investigations']))))
        self.assertEqual([option['id'] for option in first],
                         list(reversed([option['id'] for option in reordered])))

    def test_invalid_lengths_empty_fields_duplicates_and_extra_keys_fail(self):
        for field in LIMITS:
            for value in (' ', 'x' * (LIMITS[field] + 1)):
                output = self.fixture()
                output['investigations'][0][field] = value
                with self.subTest(field=field, value_length=len(value)), self.assertRaises(ValueError):
                    material_from_output(output)
        for field in ('compare', 'distinction'):
            output = self.fixture()
            output['investigations'][1][field] = output['investigations'][0][field].upper()
            with self.assertRaisesRegex(ValueError, 'Duplicate preparation'):
                material_from_output(output)
        for count in (2, 4):
            output = self.fixture()
            output['investigations'] = (output['investigations'] * 2)[:count]
            with self.assertRaises(ValueError):
                material_from_output(output)
        output = self.fixture()
        output['investigations'][0]['id'] = 'MODEL_SHOULD_NOT_ASSIGN_IDS'
        with self.assertRaises(ValueError):
            material_from_output(output)

    def test_production_preparation_checks_distinct_approaches_and_preserves_conditions(self):
        output = self.fixture()
        for route, approach in zip(output['investigations'], ('FOLLOW', 'CHANGE', 'CHECK')):
            route.update(title=approach, approach=approach, when_to_use='When they are still curious.',
                         small_hint='Start with one thing they noticed.', extension=None,
                         cue_phrases=['what makes it faster'], covered_phrases=[])
        material = production_material(output)
        self.assertEqual([r['approach'] for r in material], ['FOLLOW', 'CHANGE', 'CHECK'])
        self.assertEqual(material[-1]['cue_phrases'], ['what makes it faster'])
        output['investigations'][-1]['approach'] = 'CHANGE'
        with self.assertRaisesRegex(ValueError, 'same approach'):
            production_material(output)


class BackgroundSessionPreparationTests(unittest.TestCase):
    @staticmethod
    def fixture():
        return dict(investigations=[dict(distinction='A distinct idea '+str(index),
            compare='Imagine comparison '+str(index), leave_to_child='Choose what to test.',
            skip_when='Already explored.') for index in range(3)])

    def creator(self, callback=None, max_attempts=10):
        calls = []
        output = self.fixture()

        class Provider:
            def request(self, packet, **options):
                calls.append((deepcopy(packet), deepcopy(options)))
                return callback(packet, options) if callback else deepcopy(output)

        creator = SessionPreparation(Provider(), max_attempts=max_attempts)
        self.addCleanup(creator.close)
        return creator, calls

    @staticmethod
    def finished(creator, token):
        creator._records[token]['future'].result(timeout=2)
        return creator.status(token)

    def test_background_request_whitelists_setup_and_context_not_ids_or_bindings(self):
        creator, calls = self.creator()
        brief = dict(title='A family question', parent_request='Something about rivers',
            opening='Where could this water have come from?', starter_id='PRIVATE_STARTER_ID',
            prepared_answers='DO_NOT_SEND_FUTURE_ANSWER', session_guide=dict(
                minutes=20, materials=[], explore='Compare possible origins.', wrap_up='Choose a question.',
                source_refs=['PRIVATE_GUIDE_SOURCE']))
        context = [dict(record_kind='INTEREST_ACTIVITY', text='Likes comparing clues.',
                        basis='PARENT_REPORTED', source_refs=['PRIVATE_SOURCE_ID'], id='PRIVATE_CONTEXT_ID')]
        unchanged = deepcopy((brief, context))
        token = creator.start(brief, context=context, binding=dict(child_id='PRIVATE_CHILD',
            source_refs=[dict(source_id='PRIVATE_SOURCE_ID', revision=2)]))
        self.assertEqual(self.finished(creator, token)['status'], 'READY')
        self.assertEqual((brief, context), unchanged)
        packet, options = calls[0]
        self.assertEqual(set(packet), {'state_version', 'session_brief', 'family_context'})
        self.assertEqual(set(packet['session_brief']), {'title', 'parent_request', 'opening', 'session_guide'})
        self.assertEqual(set(packet['session_brief']['session_guide']),
                         {'minutes', 'materials', 'explore', 'wrap_up'})
        self.assertEqual(packet['family_context'], [dict(record_kind='INTEREST_ACTIVITY',
            text='Likes comparing clues.', basis='PARENT_REPORTED')])
        self.assertNotIn('PRIVATE_', json.dumps(packet))
        self.assertNotIn('DO_NOT_SEND', json.dumps(packet))
        self.assertEqual(options['task'], 'PRESESSION_PREPARATION')
        self.assertEqual(options['reasoning_effort'], 'medium')
        self.assertEqual(options['max_output_tokens'], 6500)
        self.assertEqual(options['output_schema'], PREPARATION_SCHEMA)
        self.assertNotIn('Likes comparing clues.', json.dumps(creator.status(token)))

    def test_identical_fingerprint_has_one_request_and_result_is_detached(self):
        creator, calls = self.creator()
        brief = dict(title='A question', opening='What would you compare?')
        first = creator.start(brief, binding=dict(child_id='child', revision=1))
        self.finished(creator, first)
        self.assertEqual(creator.start(deepcopy(brief), binding=dict(revision=1, child_id='child')), first)
        result = creator.result(first)
        self.assertEqual(result, material_from_output(self.fixture()))
        result[0]['compare'] = 'Changed copy'
        self.assertNotEqual(creator.result(first)[0]['compare'], 'Changed copy')
        self.assertEqual(len(calls), 1)

    def test_same_plan_after_restart_uses_a_new_preparation_allowance(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.ede.reasoner import ProviderError
        from src.ede.session_budget import BudgetUnavailable, SessionBudget
        from src.ede.usage_cost import measured_session

        db = Path(self.enterContext(TemporaryDirectory())) / 'session-cost.sqlite3'
        brief = dict(title='A river', opening='Where did the water come from?')
        body = dict(model=SessionBudget.model, service_tier='default', store=False,
                    input='x'*18000, max_output_tokens=1000)
        attempts = []
        def request(packet, options):
            owner = measured_session()
            attempts.append(owner)
            SessionBudget(db).reserve(owner, options['task'], body)
            if len(attempts) == 1:
                raise ProviderError('PROVIDER_CONNECTION_ERROR')
            return self.fixture()

        first, calls = self.creator(request)
        original = first.start(brief)
        self.assertEqual(self.finished(first, original)['status'], 'ERROR')
        self.assertEqual(first.start(brief), original)
        self.assertEqual(len(calls), 1)
        with self.assertRaises(BudgetUnavailable):
            SessionBudget(db).reserve(attempts[0], 'PRESESSION_PREPARATION', body)
        first.close()

        reopened, calls = self.creator(request)
        retry = reopened.start(brief)
        self.assertEqual(self.finished(reopened, retry)['status'], 'READY')
        self.assertEqual(reopened.start(brief), retry)
        self.assertEqual(len(calls), 1)
        self.assertEqual(attempts, ['prepare:' + original, 'prepare:' + retry])
        self.assertNotEqual(original, retry)

    def test_authored_pool_is_ready_without_a_provider_and_preserves_its_format(self):
        creator = SessionPreparation(None)
        self.addCleanup(creator.close)
        authored = [dict(id='authored-comparison', distinction='An authored distinction',
                         move='An authored move', skip_when='Already tried.')]
        token = creator.start(dict(title='Prepared question', prepared_investigations=authored))
        self.assertEqual(creator.status(token)['status'], 'READY_AUTHORED')
        self.assertEqual(creator.status(token)['attempts'], 0)
        self.assertEqual(creator.result(token), authored)
        creator.result(token)[0]['move'] = 'Changed copy'
        self.assertEqual(creator.result(token), authored)

    def test_missing_provider_or_setup_is_observable_without_a_call(self):
        unavailable = SessionPreparation(None)
        self.addCleanup(unavailable.close)
        token = unavailable.start(dict(title='A question'))
        self.assertEqual(unavailable.status(token)['status'], 'UNAVAILABLE')
        self.assertEqual(unavailable.status(token)['attempts'], 0)
        self.assertIsNone(unavailable.result(token))
        creator, calls = self.creator()
        empty = creator.start({})
        self.assertEqual(creator.status(empty)['error'], 'SESSION_SETUP_REQUIRED')
        self.assertEqual(calls, [])

    def test_failure_is_cached_without_retry_and_error_never_exposes_private_text(self):
        def fail(packet, options):
            raise ValueError('PRIVATE_FAMILY_TEXT should not reach status')

        creator, calls = self.creator(fail)
        brief = dict(title='A question')
        token = creator.start(brief)
        self.assertEqual(self.finished(creator, token)['status'], 'ERROR')
        self.assertEqual(creator.status(token)['error'], 'PREPARATION_PROVIDER_FAILED')
        self.assertEqual(creator.start(brief), token)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(creator.result(token))

    def test_provider_budget_rejection_is_not_retried(self):
        def fail(packet, options):
            raise ProviderError('CALL_BUDGET_EXHAUSTED')

        creator, calls = self.creator(fail)
        token = creator.start(dict(title='A question'))
        self.assertEqual(self.finished(creator, token)['error'], 'CALL_BUDGET_EXHAUSTED')
        self.assertEqual(len(calls), 1)
        self.assertEqual(creator.status(token)['attempts'], 1)

    def test_output_is_validated_without_repair_or_second_request(self):
        output = self.fixture()
        output['investigations'][1]['compare'] = output['investigations'][0]['compare']
        creator, calls = self.creator(lambda packet, options: output)
        token = creator.start(dict(title='A question'))
        self.assertEqual(self.finished(creator, token)['error'], 'INVALID_PREPARATION_OUTPUT')
        self.assertIsNone(creator.result(token))
        self.assertEqual(len(calls), 1)
        self.assertEqual(output['investigations'][1]['compare'], output['investigations'][0]['compare'])

    def test_local_attempt_cap_counts_dispatch_and_never_bypasses_provider_limit(self):
        creator, calls = self.creator(max_attempts=1)
        first = creator.start(dict(title='First question'))
        self.finished(creator, first)
        second = creator.start(dict(title='Another question'))
        self.assertEqual(self.finished(creator, second)['status'], 'BUDGET_EXHAUSTED')
        self.assertEqual(len(calls), 1)
        creator.clear()
        third = creator.start(dict(title='Third question'))
        self.assertEqual(self.finished(creator, third)['status'], 'BUDGET_EXHAUSTED')
        self.assertEqual(creator.status(third)['attempts'], 1)

    def test_status_and_result_do_not_wait_for_running_work_and_discard_blocks_late_result(self):
        entered, release = Event(), Event()

        def blocked(packet, options):
            entered.set()
            if not release.wait(2):
                raise AssertionError('Preparation was not released')
            return self.fixture()

        creator, calls = self.creator(blocked)
        self.addCleanup(release.set)
        token = creator.start(dict(title='A question'))
        self.assertTrue(entered.wait(2))
        self.assertEqual(creator.status(token)['status'], 'PREPARING')
        self.assertIsNone(creator.result(token))
        creator.discard(token)
        release.set()
        creator._records[token]['future'].result(timeout=2)
        self.assertEqual(creator.status(token)['status'], 'DISCARDED')
        self.assertIsNone(creator.result(token))
        self.assertEqual(len(calls), 1)

    def test_clear_cancels_queued_work_and_running_completion_cannot_reappear(self):
        entered, release = Event(), Event()

        def blocked(packet, options):
            entered.set()
            if not release.wait(2):
                raise AssertionError('Preparation was not released')
            return self.fixture()

        creator, calls = self.creator(blocked)
        self.addCleanup(release.set)
        first = creator.start(dict(title='First question'))
        self.assertTrue(entered.wait(2))
        second = creator.start(dict(title='Second question'))
        self.assertEqual(creator.status(second)['status'], 'QUEUED')
        creator.clear()
        release.set()
        creator._records[first]['future'].result(timeout=2)
        self.assertEqual(creator.status(first)['status'], 'DISCARDED')
        self.assertEqual(creator.status(second)['status'], 'DISCARDED')
        self.assertTrue(creator._records[second]['future'].cancelled())
        self.assertIsNone(creator.result(first))
        self.assertIsNone(creator.result(second))
        self.assertEqual(len(calls), 1)
        self.assertEqual(creator.status(first)['attempts'], 1)

    def test_close_prevents_new_work_and_does_not_publish_a_running_result(self):
        entered, release = Event(), Event()

        def blocked(packet, options):
            entered.set()
            if not release.wait(2):
                raise AssertionError('Preparation was not released')
            return self.fixture()

        creator, calls = self.creator(blocked)
        self.addCleanup(release.set)
        token = creator.start(dict(title='A question'))
        self.assertTrue(entered.wait(2))
        creator.close()
        release.set()
        creator._records[token]['future'].result(timeout=2)
        self.assertIsNone(creator.result(token))
        rejected = creator.start(dict(title='A later question'))
        self.assertEqual(creator.status(rejected)['error'], 'SESSION_PREPARATION_CLOSED')
        self.assertEqual(len(calls), 1)

    def test_dispatch_guard_is_local_runs_without_manager_lock_and_blocks_stale_input(self):
        for raises in (False, True):
            with self.subTest(raises=raises):
                creator, calls = self.creator()

                def current():
                    # This callback would deadlock if _run held its lock.
                    creator.status(None)
                    if raises:
                        raise ValueError('PRIVATE_SOURCE_DETAIL')
                    return False

                token = creator.start(dict(title='A question'), is_current=current)
                status = self.finished(creator, token)
                self.assertEqual(status['status'], 'DISCARDED')
                self.assertEqual(status['error'], 'SOURCE_CHANGED_BEFORE_PREPARATION')
                self.assertEqual(status['attempts'], 0)
                self.assertEqual(calls, [])
                self.assertIsNone(creator.result(token))
                for key in ('packet', 'material', 'guard'):
                    self.assertIsNone(creator._records[token][key])

    def test_explicit_reselection_of_discarded_fingerprint_gets_new_token_without_retry_loop(self):
        creator, calls = self.creator()
        brief = dict(title='A question')
        first = creator.start(brief, is_current=lambda: False)
        self.assertEqual(self.finished(creator, first)['status'], 'DISCARDED')
        self.assertEqual(calls, [])
        second = creator.start(brief, is_current=lambda: True)
        self.assertNotEqual(second, first)
        self.assertEqual(self.finished(creator, second)['status'], 'READY')
        self.assertEqual(creator.start(brief, is_current=lambda: True), second)
        self.assertEqual(len(calls), 1)
        self.assertEqual(set(calls[0][0]), {'state_version', 'session_brief', 'family_context'})
        self.assertNotIn('guard', calls[0][1])

    def test_clear_while_dispatch_guard_runs_prevents_reservation_and_http(self):
        entered, release = Event(), Event()
        creator, calls = self.creator()
        self.addCleanup(release.set)

        def current():
            entered.set()
            if not release.wait(2):
                raise AssertionError('Dispatch guard was not released')
            return True

        token = creator.start(dict(title='A question'), is_current=current)
        self.assertTrue(entered.wait(2))
        creator.clear()
        release.set()
        self.finished(creator, token)
        self.assertEqual(creator.status(token)['status'], 'DISCARDED')
        self.assertEqual(creator.status(token)['attempts'], 0)
        self.assertEqual(calls, [])

    def test_cancelled_queued_choice_can_be_selected_again_with_only_one_dispatch(self):
        entered, release = Event(), Event()

        def blocked(packet, options):
            if packet['session_brief']['title'] == 'First question':
                entered.set()
                if not release.wait(2):
                    raise AssertionError('Preparation was not released')
            return self.fixture()

        creator, calls = self.creator(blocked)
        self.addCleanup(release.set)
        first = creator.start(dict(title='First question'))
        self.assertTrue(entered.wait(2))
        cancelled = creator.start(dict(title='Second question'))
        creator.discard(cancelled)
        selected_again = creator.start(dict(title='Second question'))
        self.assertNotEqual(cancelled, selected_again)
        self.assertEqual(creator.status(selected_again)['status'], 'QUEUED')
        release.set()
        self.finished(creator, first)
        self.assertEqual(self.finished(creator, selected_again)['status'], 'READY')
        self.assertTrue(creator._records[cancelled]['future'].cancelled())
        self.assertEqual([packet['session_brief']['title'] for packet, _ in calls],
                         ['First question', 'Second question'])


if __name__ == '__main__':
    unittest.main()
