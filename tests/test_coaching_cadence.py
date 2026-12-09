"""Authored transport/guard tests. These do not measure model quality."""
from threading import Event
import unittest
from unittest.mock import patch

from src.coaching_cadence import CoachingCadence
from src.coaching_jobs import CoachingJobs
from src.ede.contracts import empty_attentive_guidance
from src.ede.guided_reasoner import GuidedReasoner
from evaluations.coaching_loop.investigation_comparison import TransferFixtureProvider
from tests.test_durable_guidance import ready, guide, FIRST, NEXT
from tests.test_coaching_preparation import event


class CadenceTests(unittest.TestCase):
    def setup_jobs(self, *, opportunity_led=False, build=guide):
        e=ready();e.reference_delivery=e.reasoner.reference_delivery=True
        e.replacement_enabled=e.reasoner.replacement_enabled=True
        e.max_candidate_age_ms=30000  # Match the actual GuidedReasoner contract.
        e.reasoner.delivery_interval_ms=20000;e.reasoner.guidance_change=None
        e.reasoner.opportunity_led=opportunity_led
        e.reasoner.build=build
        jobs=CoachingJobs(e);self.addCleanup(jobs.close)
        jobs.submit(200)
        if not opportunity_led:
            self.assertIsNone(jobs.future)
        return e,jobs

    def test_no_dispatch_observations_are_bounded_and_excluded_from_coaching(self):
        engine, jobs = self.setup_jobs()
        for at in (300, 400, 500):
            jobs.pump(at)
        self.assertIsNone(jobs.future)
        waits = jobs.cadence.slot['dispatch_waits']
        self.assertEqual(waits, {'BEFORE_PREPARATION_WINDOW': {
            'first_observed_at_ms': 200, 'last_observed_at_ms': 500, 'latest_turn_id': 'c1'}})
        self.assertNotIn('dispatch_waits', jobs.cadence.policy())
        self.assertFalse(engine.reasoner.snapshots)

    def test_child_linked_contribution_can_paint_before_the_target(self):
        e,jobs=self.setup_jobs(opportunity_led=True)
        jobs.future.result(timeout=2)
        e.push(event('part', 'I have another', start=1100, kind='TRANSCRIPT_PARTIAL'))
        jobs.pump(1220)
        card=e.state.active_card
        self.assertEqual(card['guidance']['message'], FIRST)
        self.assertEqual(card['issued_at_ms'],1220)
        self.assertEqual(jobs.cadence.slots[0]['due_at_ms'],20200)
        self.assertEqual(jobs.cadence.deadline,21220)
        e.acknowledge_render(card['display_id'],1260)
        jobs.pump(1261)
        self.assertEqual(jobs.cadence.slots[0]['status'],'DISPLAYED')

    def test_intentional_wait_skips_target_and_does_not_resend_same_turn(self):
        calls = []
        def wait(snapshot):
            calls.append(snapshot['latest_turn']['turn_id'])
            return empty_attentive_guidance(snapshot)
        e,jobs=self.setup_jobs(opportunity_led=True, build=wait)
        jobs.future.result(timeout=2);jobs.pump(600)
        self.assertEqual(jobs.cadence.deadline,20200)
        e.push(event('working', 'Let me think', start=16000, kind='TRANSCRIPT_PARTIAL'))
        jobs.pump(16100);jobs.pump(20200)
        self.assertEqual(calls,['c1'])
        self.assertEqual(jobs.cadence.slots[0]['status'],'SKIPPED')
        self.assertIsNone(e.state.active_card)

    def test_new_child_idea_after_wait_is_not_held_to_target(self):
        e,jobs=self.setup_jobs(opportunity_led=True, build=empty_attentive_guidance)
        jobs.future.result(timeout=2);jobs.pump(600)
        e.reasoner.build=guide
        e.push(event('new-child', 'I could bend the paper into a tube.', start=7000))
        jobs.pump(7110)
        jobs.future.result(timeout=2);jobs.pump(7900)
        self.assertEqual(e.state.active_card['issued_at_ms'],7900)
        self.assertEqual(e.state.active_card['guidance']['evidence_turn_ids'],['new-child'])

    def test_parent_handoff_waits_for_child_and_keeps_original_feedback_evidence(self):
        e,jobs=self.setup_jobs(opportunity_led=True)
        jobs.future.result(timeout=2)
        jobs.pump(800)
        card = e.state.active_card
        e.acknowledge_render(card['display_id'], 850)
        e.push(event('parent', 'Go on.', role='PARENT', start=4000))
        jobs.pump(20800)
        self.assertIsNone(jobs.future)
        self.assertEqual(len(e.reasoner.snapshots), 1)
        self.assertEqual(jobs.cadence.slots[1]['reason'], ['PARENT_YIELDED_FLOOR'])
        self.assertEqual(e.state.active_card['display_id'], card['display_id'])
        e.push(event('reply', 'It sags where the paper leaves the cup.', start=22300))
        jobs.pump(22500)
        jobs.future.result(timeout=2)
        observed = e.reasoner.snapshots[-1]
        self.assertEqual([t['turn_id'] for t in observed['session_evidence']], ['c1', 'parent', 'reply'])
        from src.ede.context import pending_learning_followup
        work = pending_learning_followup(observed)
        self.assertEqual(work['later_parent_turn_ids'], ['parent'])
        self.assertEqual(work['later_child_turn_ids'], ['reply'])

    def test_handoff_does_not_skip_quoted_parent_move_or_a_late_child_final(self):
        for situation in ('suggested', 'late_child', 'lookup', 'role_change'):
            with self.subTest(situation=situation):
                message = "Say 'Go on' and give Maya time to choose a design." if situation=='suggested' else FIRST
                e,jobs=self.setup_jobs(opportunity_led=True, build=lambda s: guide(s,message))
                jobs.future.result(timeout=2)
                jobs.pump(800)
                e.acknowledge_render(e.state.active_card['display_id'], 850)
                e.push(event('parent', 'Go on.', role='PARENT', start=4000))
                if situation == 'late_child':
                    e.push(event('child', 'What if the middle is the problem?', start=3700))
                elif situation == 'lookup':
                    e.state.knowledge_context = dict(mode='ON_DEMAND_SEARCH', status='READY', notes=[])
                elif situation == 'role_change':
                    e.push(event('c1', 'It bends in the middle. More paper or fold it?',
                                 role='PARENT', kind='SPEAKER_REASSIGNED'))
                jobs.pump(20800)
                jobs.future.result(timeout=2)
                self.assertEqual(len(e.reasoner.snapshots), 2)

    def test_unrecorded_child_observation_gets_another_opportunity_after_handoff(self):
        e,jobs=self.setup_jobs(opportunity_led=True)
        jobs.future.result(timeout=2)
        jobs.pump(800)
        e.acknowledge_render(e.state.active_card['display_id'], 850)
        e.reasoner.build = empty_attentive_guidance
        e.push(event('child', "I don't know if that would work.", start=5300))
        jobs.pump(5500)
        jobs.future.result(timeout=2)
        jobs.pump(5800)
        e.push(event('parent', 'Go on.', role='PARENT', start=9000))
        jobs.pump(20800)
        jobs.future.result(timeout=2)
        self.assertEqual([s['latest_turn']['turn_id'] for s in e.reasoner.snapshots],
                         ['c1', 'child', 'parent'])

    def test_provider_error_at_soft_target_is_not_a_deliberate_wait(self):
        from src.ede.reasoner import ProviderError
        def fail(_):
            raise ProviderError('PROVIDER_CONNECTION_ERROR')
        e,jobs=self.setup_jobs(opportunity_led=True, build=fail)
        jobs.future.result(timeout=2);jobs.pump(600);jobs.pump(20200)
        self.assertEqual(jobs.cadence.slots[0]['status'],'MISSED')
        self.assertEqual(e.state.decisions[-1]['error'],'PROVIDER_CONNECTION_ERROR')

    def prepare_first(self):
        e,jobs=self.setup_jobs();jobs.pump(5200)
        jobs.future.result(timeout=2);jobs.pump(5201)
        self.assertIsNone(e.state.active_card)
        return e,jobs

    def test_generation_finishes_early_but_display_waits_for_deadline_and_ack(self):
        e,jobs=self.prepare_first();jobs.pump(20199)
        self.assertIsNone(e.state.active_card)
        jobs.pump(20200);did=e.state.active_card['display_id']
        self.assertEqual(e.state.active_card['guidance']['message'],FIRST)
        self.assertEqual(jobs.cadence.slots[0]['status'],'ISSUED')
        e.acknowledge_render(did,20280);jobs.pump(20281)
        self.assertEqual(jobs.cadence.slots[0]['display_lateness_ms'],80)
        self.assertEqual(jobs.cadence.slots[0]['status'],'DISPLAYED')

    def test_new_final_holds_the_unpainted_issue_until_same_scope_is_confirmed(self):
        engine, jobs = self.prepare_first()
        jobs.pump(20200)
        display_id = engine.state.active_card['display_id']
        engine.reasoner.check_discussion_scope = lambda packet: dict(
            state_version=packet['state_version'], changed_at_turn_id=None, recap_turn_id=None)
        engine.push(event('c2', 'I would start with the same amount of water.', start=20500))
        self.assertFalse(jobs.check_active_presentation(20700))
        jobs.scope_probe['future'].result(timeout=2)
        jobs.pump(20900)
        self.assertTrue(jobs.check_active_presentation(20900))
        self.assertEqual(engine.state.active_card['display_id'], display_id)
        self.assertIsNone(engine.state.display_history[0]['rendered_at_ms'])
        engine.acknowledge_render(display_id, 20950)
        self.assertEqual(engine.state.display_history[0]['rendered_at_ms'], 20950)

    def test_scope_confirmation_retires_visible_card_without_successor(self):
        engine, jobs = self.prepare_first()
        jobs.pump(20200)
        display_id = engine.state.active_card['display_id']
        engine.acknowledge_render(display_id, 20250)
        engine.reasoner.check_discussion_scope = lambda packet: dict(
            state_version=packet['state_version'], changed_at_turn_id='p2', recap_turn_id=None)
        engine.push(event('p2', 'Why is the outside of this glass wet?', role='PARENT', start=21000))
        self.assertTrue(jobs.check_active_presentation(21200))
        self.assertEqual(engine.state.active_card['display_id'], display_id)
        jobs.scope_probe['future'].result(timeout=2)
        jobs.pump(22200)
        self.assertIsNone(jobs.ready_candidate)
        self.assertIsNone(engine.presentation(22200)['card'])
        self.assertEqual(engine.state.display_history[0]['retirement_reason'], 'DISCUSSION_CHANGED')
        self.assertEqual(jobs.cadence.deadline, 40200)

    def test_scope_confirmation_cannot_clear_after_a_source_correction(self):
        engine, jobs = self.prepare_first()
        jobs.pump(20200)
        engine.reasoner.check_discussion_scope = lambda packet: dict(
            state_version=packet['state_version'], changed_at_turn_id='p2', recap_turn_id=None)
        original = event('p2', 'Why is this glass wet?', role='PARENT', start=21000)
        engine.push(original)
        self.assertFalse(jobs.check_active_presentation(21200))
        jobs.scope_probe['future'].result(timeout=2)
        engine.push({**original, 'text': 'Will this weight fit here?',
                     'event_type': 'TRANSCRIPT_CORRECTED'})
        jobs.pump(21500)
        self.assertIsNone(engine.discussion_boundary)
        self.assertEqual(jobs.cadence.slot['scope_checks'][0]['status'], 'SUPERSEDED')

    def test_expired_unpainted_issue_counts_as_missed(self):
        engine, jobs = self.prepare_first()
        jobs.pump(20200)
        self.assertIsNone(engine.presentation(25201)['card'])
        jobs.pump(25201)
        self.assertEqual(jobs.cadence.slots[0]['status'], 'MISSED')
        self.assertEqual(jobs.cadence.slots[0]['reason'], ['NOT_RENDERED'])

    def test_first_scope_check_starts_on_reliable_final_and_survives_until_deadline(self):
        e,jobs=self.prepare_first()
        started, release = Event(), Event()
        self.addCleanup(release.set)
        seen = []

        def check(packet):
            seen.append([turn['turn_id'] for turn in packet['new_turns']])
            started.set()
            if not release.wait(2):
                raise AssertionError('Scope check never released')
            return dict(state_version=packet['state_version'], changed_at_turn_id=None, recap_turn_id=None)

        e.reasoner.check_discussion_scope=check
        e.push(event('c2','Maybe we could',start=8000,kind='TRANSCRIPT_PARTIAL'))
        jobs.pump(8100)
        e.push({**event('c3','Those words were indistinct.',start=9000), 'asr_confidence':.1})
        jobs.pump(9100)
        self.assertIsNone(jobs.scope_probe)
        self.assertNotIn('scope_checks',jobs.cadence.slot)
        e.push(event('c4','We could start at the same gap.',start=10000))
        jobs.pump(10100)
        self.assertTrue(started.wait(2))
        probe=jobs.scope_probe
        self.assertEqual(probe['audit']['started_at_ms'],10100)
        self.assertEqual(seen,[['c4']])
        jobs.pump(11000)
        self.assertIs(jobs.scope_probe,probe)
        release.set();probe['future'].result(timeout=2)
        jobs.pump(12000);jobs.pump(20199)
        self.assertIsNone(e.state.active_card)
        self.assertIsNone(jobs.scope_probe)
        self.assertEqual([row['status'] for row in jobs.cadence.slot['scope_checks']],['SAME'])
        jobs.pump(20200)
        self.assertEqual(e.state.active_card['guidance']['message'],FIRST)
        self.assertEqual(jobs.cadence.slots[0]['issued_at_ms'],20200)
        self.assertEqual(jobs.cadence.deadline,40200)

    def test_greater_contribution_can_replace_at_next_slot_during_new_partial(self):
        e,jobs=self.prepare_first();jobs.pump(20200)
        first=e.state.active_card['display_id'];e.acknowledge_render(first,20250)
        def build(s):
            e.reasoner.guidance_change=dict(relation='EXTENDS',evidence_turn_ids=['c2'],
                contribution='The earlier comparison is still usable; this supplies an independent check.',
                advantage='An authored prediction tests the limitation left unresolved by the current card.')
            return guide(s,NEXT,replace=True)
        e.reasoner.build=build
        e.push(event('c2','It holds ten pennies.',start=25000));jobs.submit(25200)
        jobs.pump(30200);jobs.future.result(timeout=2);jobs.pump(30201)
        e.push(event('c3','And maybe',start=35000,kind='TRANSCRIPT_PARTIAL'));jobs.pump(35100)
        jobs.pump(40200)
        self.assertEqual(e.state.active_card['guidance']['message'],NEXT)
        self.assertNotEqual(e.state.active_card['display_id'],first)
        self.assertEqual(e.state.decisions[-1]['replacement_decision']['reason'],'SCHEDULED_FRESH_CONTRIBUTION')
        self.assertEqual(e.state.display_history[0]['guidance']['message'],FIRST)

    def test_null_is_a_missed_slot_not_a_successful_refresh(self):
        e,jobs=self.setup_jobs();e.reasoner.build=empty_attentive_guidance
        jobs.pump(5200);jobs.future.result(timeout=2);jobs.pump(5201);jobs.pump(20200)
        self.assertEqual(jobs.cadence.slots[0]['status'],'MISSED')
        self.assertIsNone(jobs.cadence.slots[0]['display_id'])
        self.assertEqual(len(e.state.display_history),0)

    def test_prepared_option_moves_to_offered_only_after_render(self):
        e,jobs=self.setup_jobs()
        e.reasoner.prepared_investigation_id='compare-layouts'
        e.state.session_brief={'prepared_investigations': [dict(id='compare-layouts', distinction='Compare layouts') ]}
        with patch('src.ede.guided_reasoner.OpenAIReasoner', TransferFixtureProvider):
            projector=GuidedReasoner(enable_search=False)
        jobs.pump(5200);jobs.future.result(timeout=2);jobs.pump(5201);jobs.pump(20200)
        display=e.state.active_card['display_id']
        def packet(now):
            snapshot=e.state.snapshot(now);snapshot['delivery_policy']=jobs.cadence.policy()
            return projector.build_context(snapshot)
        before=packet(20200)
        self.assertEqual([option['id'] for option in before['prepared_investigations']['available']],['compare-layouts'])
        self.assertNotIn('prepared_investigations',before['session_brief'])
        e.acknowledge_render(display,20260)
        after=packet(20260)
        self.assertEqual(after['prepared_investigations']['available'],[])
        self.assertEqual(after['prepared_investigations']['already_offered'][0]['display_id'],display)
        self.assertEqual(after['previously_offered_contributions'][0]['display_id'],display)

    def test_rendered_investigation_is_held_even_with_new_wording(self):
        e,jobs=self.setup_jobs()
        e.reasoner.prepared_investigation_id='same-comparison'
        jobs.pump(5200);jobs.future.result(timeout=2);jobs.pump(5201);jobs.pump(20200)
        first=e.state.active_card['display_id'];e.acknowledge_render(first,20250)
        e.push(event('c2','Okay, we have a different question now.',start=25000))
        e.reasoner.guidance_change=dict(relation='ALTERNATIVE', evidence_turn_ids=['c2'],
            contribution='Different surface words.', advantage='Claims the repeated idea is new.')
        e.reasoner.build=lambda s: guide(s,NEXT,replace=True)
        jobs.pump(30200);jobs.future.result(timeout=2);jobs.pump(30201);jobs.pump(40200)
        self.assertEqual(e.state.active_card['display_id'],first)
        self.assertEqual(jobs.cadence.slots[1]['reason'],['PREPARED_INVESTIGATION_ALREADY_OFFERED'])

    def test_topic_change_refreshes_same_slot_and_retires_previous_card(self):
        e,jobs=self.prepare_first();jobs.pump(20200)
        original=e.state.active_card['display_id'];e.acknowledge_render(original,20250)
        drafting=Event();finish_draft=Event();self.addCleanup(finish_draft.set)
        def build(snapshot):
            if 'p2' in {t['turn_id'] for t in snapshot['session_evidence']}:
                self.assertEqual(snapshot['discussion_boundary']['turn_id'],'p2')
                return guide(snapshot, NEXT)
            drafting.set()
            if not finish_draft.wait(2):raise AssertionError('Draft never released')
            return guide(snapshot, FIRST)
        e.reasoner.build=build
        jobs.pump(30200);self.assertTrue(drafting.wait(2))
        text="Okay. Now imagine somebody already printed 'Fox at School' in the last issue."
        e.push(event('p2',text,role='PARENT',start=35000,kind='TRANSCRIPT_PARTIAL'))
        jobs.pump(35100)
        self.assertEqual(e.state.active_card['display_id'],original)
        e.push(event('p2',text,role='PARENT',start=35000))
        self.assertIsNone(e.state.active_card)
        self.assertEqual(e.state.display_history[0]['retirement_reason'],'DISCUSSION_CHANGED')
        self.assertEqual(e.state.display_history[0]['rendered_at_ms'],20250)
        self.assertFalse(e.state.display_history[0]['invalidated'])
        finish_draft.set();jobs.future.result(timeout=2);jobs.pump(35110)
        self.assertEqual(jobs.cadence.slot['superseded_draft']['turn_id'],'p2')
        self.assertEqual(jobs.cadence.deadline,40200)
        jobs.future.result(timeout=2);jobs.pump(41000)
        self.assertEqual(e.state.active_card['guidance']['message'],NEXT)
        self.assertEqual(len(e.state.display_history),2)
        self.assertEqual(jobs.cadence.slots[1]['issue_lateness_ms'],800)
        self.assertEqual(jobs.cadence.deadline,60200)

    def test_pivot_revokes_a_delivery_that_has_not_been_acknowledged(self):
        e,jobs=self.prepare_first();jobs.pump(20200)
        display=e.state.active_card['display_id']
        e.push(event('p2','Different question. What made the window wet?',role='PARENT',start=20500))
        with self.assertRaises(ValueError):
            e.acknowledge_render(display,20700)
        jobs.pump(20700)
        self.assertEqual(jobs.cadence.slots[0]['reason'],['NOT_RENDERED'])

    def test_commit_fences_earlier_draft_if_pivot_arrives_in_release_window(self):
        e,jobs=self.prepare_first()
        candidate=jobs.ready_candidate
        e.push(event('p2','Different question. What made the window wet?',role='PARENT',start=18000))
        decision=e.commit(candidate,20200)
        self.assertEqual(decision['reason_codes'],['DISCUSSION_CHANGED_BEFORE_DELIVERY'])
        self.assertIsNone(e.state.active_card)
        self.assertFalse(e.state.learning_history)

    def test_a_second_reset_in_one_slot_does_not_start_a_third_call(self):
        e,jobs=self.prepare_first();refreshes=[]
        def build(snapshot):
            refreshes.append(snapshot['discussion_boundary']['turn_id'])
            return guide(snapshot,NEXT)
        e.reasoner.build=build
        e.push(event('p2','Different question. What made the window fog?',role='PARENT',start=8000))
        jobs.pump(8110);jobs.future.result(timeout=2);jobs.pump(8120)
        e.push(event('p3','New question. What could we learn from the mirror?',role='PARENT',start=12000))
        jobs.pump(20200)
        self.assertEqual(refreshes,['p2'])
        self.assertEqual(jobs.cadence.slots[0]['reason'],['DISCUSSION_CHANGED_BEFORE_DELIVERY'])
        self.assertEqual(jobs.cadence.deadline,40200)

    def test_same_question_and_unreliable_reset_preserve_usable_draft(self):
        e,jobs=self.prepare_first()
        e.push(event('p2','What if we tried the same test with a scale?',role='PARENT',start=12000))
        e.push({**event('p3','Different question. Is that a dog?',role='PARENT',start=15000), 'asr_confidence':.1})
        jobs.pump(20200)
        self.assertIsNone(e.discussion_boundary)
        self.assertIsNotNone(e.state.active_card)

    def test_implicit_pivot_during_preparation_refreshes_and_keeps_deadlines(self):
        e,jobs=self.prepare_first();jobs.pump(20200)
        display=e.state.active_card['display_id'];e.acknowledge_render(display,20250)
        seen=[]
        def check(packet):
            seen.append(packet)
            changed = 'p2' if len(seen) == 1 else None
            return dict(state_version=packet['state_version'], changed_at_turn_id=changed, recap_turn_id=None)
        e.reasoner.check_discussion_scope=check
        def build(snapshot):
            return guide(snapshot, NEXT if snapshot.get('discussion_boundary') else FIRST)
        e.reasoner.build=build
        e.push(event('before','We can compare it with the same sheet.',start=26000));jobs.pump(26200)
        jobs.pump(30200);jobs.future.result(timeout=2);jobs.pump(30201)
        e.push(event('p2','Rain never hits that side of the glass, but it is wet.',role='PARENT',start=33500))
        jobs.pump(33600)
        self.assertEqual(e.state.active_card['display_id'],display)
        jobs.scope_probe['future'].result(timeout=2);jobs.pump(34500)
        self.assertIsNone(e.state.active_card)
        self.assertEqual(seen[0]['new_turns'][0]['turn_id'],'p2')
        self.assertEqual(jobs.cadence.slot['superseded_draft']['turn_id'],'p2')
        self.assertEqual(e.discussion_boundary['kind'],'IMPLICIT_QUESTION_CHANGE')
        self.assertEqual(jobs.cadence.deadline,40200)
        jobs.future.result(timeout=2)
        e.push(event('c2','Could it have come from the glass?',start=39000))
        jobs.pump(41000)
        jobs.scope_probe['future'].result(timeout=2);jobs.pump(41600)
        self.assertEqual([turn['turn_id'] for turn in seen[1]['previous_turns']],['p2'])
        self.assertEqual([turn['turn_id'] for turn in seen[1]['new_turns']],['c2'])
        self.assertEqual(e.state.active_card['guidance']['message'],NEXT)
        self.assertEqual(jobs.cadence.deadline,60200)

    def test_ordinary_followups_save_the_last_check_for_the_deadline_window(self):
        e,jobs=self.prepare_first();jobs.pump(20200)
        display=e.state.active_card['display_id'];e.acknowledge_render(display,20250)
        e.reasoner.build=lambda s:guide(s,NEXT,replace=True)
        e.reasoner.guidance_change=dict(relation='EXTENDS',evidence_turn_ids=['c1'],
            contribution='The original check remains useful; an independent measurement tests its limit.',
            advantage='An authored additional measurement resolves uncertainty left by the current check.')
        e.reasoner.check_discussion_scope=lambda p:dict(
            state_version=p['state_version'], changed_at_turn_id=None, recap_turn_id=None)
        e.push(event('before','We can compare it with the same sheet.',start=26000));jobs.pump(26200)
        jobs.pump(30200);jobs.future.result(timeout=2);jobs.pump(30201)
        e.push(event('c2','What if we use a scale for that?',start=33000))
        jobs.pump(33100);jobs.scope_probe['future'].result(timeout=2);jobs.pump(34000)
        self.assertEqual(e.state.active_card['display_id'],display)
        e.push(event('p2','Would a kitchen scale work?',role='PARENT',start=34800))
        jobs.pump(34900)
        e.push(event('c3','We can use the one under the counter.',start=36000))
        jobs.pump(36100)
        self.assertIsNone(jobs.scope_probe)
        self.assertEqual(len(jobs.cadence.slot['scope_checks']),1)
        jobs.pump(37199)
        self.assertIsNone(jobs.scope_probe)
        jobs.pump(37200)
        self.assertEqual(e.state.active_card['display_id'],display)
        jobs.scope_probe['future'].result(timeout=2);jobs.pump(38500)
        self.assertEqual(e.state.active_card['display_id'],display)
        jobs.pump(40200)
        self.assertEqual(e.state.active_card['guidance']['message'],NEXT)
        self.assertEqual([row['status'] for row in jobs.cadence.slots[1]['scope_checks']],['SAME','SAME'])
        self.assertEqual(jobs.cadence.slots[1]['scope_checks'][1]['new_turn_ids'],['c2','p2','c3'])
        self.assertEqual(jobs.cadence.slots[1]['due_at_ms'],40200)
        self.assertEqual(jobs.cadence.slots[1]['issued_at_ms'],40200)
        self.assertFalse(any(row.get('reason')=='DISCUSSION_CHANGED' for row in e.state.presentation_events))

    def test_invalid_scope_verdict_withholds_draft_without_clearing_current_card(self):
        e,jobs=self.prepare_first();jobs.pump(20200)
        display=e.state.active_card['display_id'];e.acknowledge_render(display,20250)
        e.reasoner.build=lambda s:guide(s,NEXT)
        e.reasoner.check_discussion_scope=lambda p:dict(
            state_version=p['state_version'], changed_at_turn_id='c1', recap_turn_id=None)
        e.push(event('before','We can compare it with the same sheet.',start=26000));jobs.pump(26200)
        jobs.pump(30200);jobs.future.result(timeout=2);jobs.pump(30201)
        e.push(event('c2','It is already too heavy.',start=36000))
        jobs.pump(37200)
        with self.assertRaisesRegex(ValueError, 'DISCUSSION_SCOPE_EVIDENCE_MISMATCH'):
            jobs.scope_probe['future'].result(timeout=2)
        jobs.pump(40200)
        self.assertEqual(jobs.cadence.slots[1]['reason'],['DISCUSSION_SCOPE_UNCONFIRMED'])
        self.assertEqual(e.state.active_card['display_id'],display)

    def test_later_clarification_can_overtake_an_apparent_scope_change(self):
        e,jobs=self.prepare_first();jobs.pump(20200)
        display=e.state.active_card['display_id'];e.acknowledge_render(display,20250)
        e.reasoner.build=empty_attentive_guidance
        first = Event()
        release = Event()
        self.addCleanup(release.set)
        def check(packet):
            ids = [turn['turn_id'] for turn in packet['new_turns']]
            if ids == ['p2']:
                first.set()
                if not release.wait(2):
                    raise AssertionError('Scope check never released')
                return dict(state_version=packet['state_version'], changed_at_turn_id='p2', recap_turn_id=None)
            return dict(state_version=packet['state_version'], changed_at_turn_id=None, recap_turn_id=None)
        e.reasoner.check_discussion_scope=check
        e.push(event('before','We can compare it with the same sheet.',start=26000));jobs.pump(26200)
        jobs.pump(30200);jobs.future.result(timeout=2);jobs.pump(30201)
        e.push(event('p2','Think about a roof with the same fold.',role='PARENT',start=33000))
        jobs.pump(33100)
        self.assertTrue(first.wait(2))
        e.push(event('c2','So the roof is an example for the bridge test?',start=34500))
        release.set()
        jobs.scope_probe['future'].result(timeout=2);jobs.pump(35000)
        self.assertEqual(e.state.active_card['display_id'],display)
        self.assertIsNone(e.discussion_boundary)
        self.assertIsNone(jobs.scope_probe)
        jobs.pump(37200)
        jobs.scope_probe['future'].result(timeout=2);jobs.pump(40200)
        self.assertEqual(e.state.active_card['display_id'],display)
        self.assertEqual([row['status'] for row in jobs.cadence.slots[1]['scope_checks']],['OVERTAKEN','SAME'])

    def test_a_test_proposed_by_the_child_refreshes_recap_once_without_clearing_active_card(self):
        e, jobs = self.prepare_first()
        jobs.pump(20200)
        display = e.state.active_card['display_id']
        e.acknowledge_render(display, 20250)
        draft = "Compare two pieces of paper with only one fold changed."
        extension = "What result would persuade you that the position of the fold matters?"
        requests = []

        def build(snapshot):
            refresh = snapshot.get('recap_to_build_on')
            requests.append(refresh)
            e.reasoner.guidance_change = dict(relation='EXTENDS', evidence_turn_ids=[snapshot['latest_turn']['turn_id']],
                contribution='Pick a result that could change their mind.', advantage='A decision rule for their own test.')
            return guide(snapshot, extension if refresh else draft, replace=True)

        e.reasoner.build = build
        e.reasoner.check_discussion_scope = lambda packet: dict(
            state_version=packet['state_version'], changed_at_turn_id=None, recap_turn_id='test')
        e.push(event('before', 'We still have two pieces of paper.', role='PARENT', start=26000))
        jobs.pump(30200)
        jobs.future.result(timeout=2)
        jobs.pump(30201)
        e.push(event('test', "I’ll use two pieces and just change where I put the fold.", start=33000))
        jobs.pump(33100)
        jobs.scope_probe['future'].result(timeout=2)
        jobs.pump(34500)
        self.assertEqual(e.state.active_card['display_id'], display)
        self.assertIsNone(e.discussion_boundary)
        self.assertEqual(jobs.cadence.deadline, 40200)

        jobs.future.result(timeout=2)
        jobs.pump(37800)
        self.assertEqual(e.state.active_card['display_id'], display)
        jobs.pump(40200)
        self.assertEqual(requests, [None, dict(turn_id='test', draft_message=draft)])
        self.assertEqual(e.state.active_card['guidance']['message'], extension)
        self.assertEqual(jobs.cadence.slots[1]['scope_checks'][0]['status'], 'RECAP')
        self.assertEqual(jobs.cadence.slots[1]['due_at_ms'], 40200)
        self.assertEqual(jobs.cadence.slots[1]['issued_at_ms'], 40200)
        self.assertEqual(jobs.cadence.deadline, 60200)
        self.assertNotIn(draft, [card['guidance']['message'] for card in e.state.display_history])

    def test_completed_evidence_can_prepare_while_new_words_stream(self):
        e,jobs=self.setup_jobs();seen=[]
        original=e.reasoner.build
        def capture(s):
            seen.append(s)
            return original(s)
        e.reasoner.build=capture
        e.push(event('c2','Unfinished and possibly wrong',start=4000,kind='TRANSCRIPT_PARTIAL'))
        e.controls(asr_reliability='INSUFFICIENT')  # Actual app state during a partial.
        jobs.pump(5200);jobs.future.result(timeout=2);jobs.pump(5201)
        self.assertEqual(seen[0]['latest_turn']['turn_id'],'c1')
        self.assertNotIn('c2',[t['turn_id'] for t in seen[0]['session_evidence']])
        self.assertEqual(e.state.latest_turn()['transcript_status'],'PARTIAL')
        self.assertEqual(e.state.controls['asr_reliability'],'INSUFFICIENT')
        self.assertEqual(seen[0]['controls']['asr_reliability'],'ADEQUATE')
        jobs.pump(20200)
        self.assertIsNotNone(e.state.active_card)

    def test_scheduled_draft_can_wait_for_child_test_to_finalize(self):
        e, jobs = self.prepare_first()
        jobs.pump(20200)
        e.acknowledge_render(e.state.active_card['display_id'], 20250)
        seen = []
        e.reasoner.build = lambda snapshot: seen.append(snapshot['latest_turn']['turn_id']) or guide(snapshot, NEXT)
        e.push(event('p2', 'How would you compare the two pieces?', role='PARENT', start=27000))
        e.push(event('c2', 'Maybe I could', start=29900, kind='TRANSCRIPT_PARTIAL'))
        jobs.pump(30200)
        self.assertIsNone(jobs.future)
        e.push(event('c2', 'I will use paper from the same sheet and move one fold.', start=29900))
        jobs.pump(33200)
        jobs.future.result(timeout=2)
        self.assertEqual(seen, ['c2'])
        self.assertEqual(jobs.cadence.deadline, 40200)

    def test_partial_does_not_make_low_confidence_final_eligible(self):
        e,jobs=self.setup_jobs()
        e.state.turns['c1']['asr_confidence']=.2
        e.push(event('c2','Still unfinished',start=4000,kind='TRANSCRIPT_PARTIAL'))
        e.controls(asr_reliability='INSUFFICIENT')
        jobs.pump(5200)
        self.assertIsNone(jobs.future)

    def test_scheduled_generation_does_not_spend_slot_on_old_draft_review(self):
        e,jobs=self.setup_jobs();e.relevance_enabled=True
        def forbidden(s):raise AssertionError('Scheduled fresh generation used an old-draft review')
        e.preparation.for_check=forbidden
        jobs.pump(5200);jobs.future.result(timeout=2);jobs.pump(5201);jobs.pump(20200)
        self.assertIsNotNone(e.state.active_card)

    def test_correction_before_delivery_invalidates_ready_candidate(self):
        e,jobs=self.prepare_first()
        e.push(event('c1','Actually we used cardboard.',kind='TRANSCRIPT_CORRECTED'))
        jobs.pump(20200)
        self.assertIsNone(e.state.active_card)
        self.assertEqual(jobs.cadence.slots[0]['status'],'MISSED')
        self.assertIn(e.state.decisions[-1]['error'],['REFERENCE_DEPENDENCY_CHANGED','LEARNING_STATE_CHANGED'])

    def test_withdrawal_discards_buffered_guidance(self):
        e,jobs=self.prepare_first();e.controls(consent_active=False);jobs.pump(10000)
        jobs.pump(20200)
        self.assertIsNone(e.state.active_card)
        self.assertEqual(jobs.cadence.slots[0]['reason'],'CONTROLS_BLOCKED')

    def test_rate_cap_is_not_overridden_by_cadence(self):
        e,jobs=self.prepare_first()
        e.state.display_history.extend(dict(display_id=f'cap{i}',automatic=True,issued_at_ms=10000,
            displayed_at_ms=10010,rendered_at_ms=10010,invalidated=False) for i in range(10))
        jobs.pump(20200)
        self.assertIsNone(e.state.active_card)
        self.assertEqual(jobs.cadence.slots[0]['reason'],['RATE_LIMIT_10_SETS_60S'])

    def test_late_result_is_reported_and_no_catch_up_burst(self):
        c=CoachingCadence();controls=dict(consent_active=True,paused=False,safety_event=False)
        c.observe(dict(turn_id='t1',transcript_version=1),controls,0)
        c.finish(dict(issued=True,display_id='d',reason_codes=['USEFUL_GROUNDED_GUIDANCE']),47000)
        self.assertEqual(c.slots[0]['issue_lateness_ms'],27000)
        self.assertEqual(c.slots[1]['reason'],['PREVIOUS_CALL_OVERRAN_SLOT'])
        self.assertEqual(c.deadline,60000)

    def test_idle_is_observable_and_resumes_from_new_speech(self):
        c=CoachingCadence();controls=dict(consent_active=True,paused=False,safety_event=False)
        c.observe(dict(turn_id='t1',transcript_version=1),controls,0)
        self.assertFalse(c.observe(dict(turn_id='t1',transcript_version=1),controls,31000))
        self.assertEqual(c.slots[0]['reason'],'NO_RECENT_SPEECH')
        self.assertEqual(c.slots[0]['status'],'MISSED')
        self.assertEqual(c.slots[1]['status'],'CANCELLED')
        self.assertTrue(c.observe(dict(turn_id='t2',transcript_version=1),controls,40000))
        self.assertEqual(c.deadline,60000)


if __name__=='__main__':unittest.main()
