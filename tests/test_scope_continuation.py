"""Deterministic scope-release races; authored responses, not AI-quality evidence."""
from threading import Event
import unittest

from tests import test_coaching_cadence as cadence_fixtures
from tests.test_coaching_preparation import event
from tests.test_durable_guidance import FIRST, NEXT, guide


class ScopeContinuationTests(unittest.TestCase):
    def prepared(self):
        # Composition avoids collecting every CadenceTests test a second time.
        fixture = cadence_fixtures.CadenceTests()
        self.addCleanup(fixture.doCleanups)
        return fixture.prepare_first()

    @staticmethod
    def same(packet):
        return dict(state_version=packet['state_version'],
                    changed_at_turn_id=None, recap_turn_id=None)

    def test_followup_keeps_draft_through_display_and_an_implicit_pivot_still_retires_it(self):
        engine, jobs = self.prepared()
        seen = []

        def check(packet):
            ids = [turn['turn_id'] for turn in packet['new_turns']]
            seen.append(ids)
            return {**self.same(packet), 'changed_at_turn_id': 'wet' if 'wet' in ids else None}

        engine.reasoner.check_discussion_scope = check
        engine.push(event('fold', 'Could we try folding both sides up?', start=9000))
        jobs.pump(9200)
        jobs.scope_probe['future'].result(timeout=2)
        jobs.pump(10500)
        engine.push(event('floor', 'Go on.', role='PARENT', start=18000))
        jobs.pump(18100)
        self.assertIsNone(jobs.scope_probe)
        jobs.pump(20200)
        card = engine.state.active_card
        engine.acknowledge_render(card['display_id'], 20250)
        engine.push(event('reason', 'What makes you think that?', role='PARENT', start=21000))
        self.assertTrue(jobs.check_active_presentation(21200))
        self.assertIsNone(jobs.scope_probe)
        self.assertEqual(len(engine.reasoner.snapshots), 1)
        self.assertEqual(seen, [['fold']])
        self.assertEqual(engine.presentation(21200)['card']['display_id'], card['display_id'])

        engine.push(event('wet', 'What makes you think the window got wet from the inside?',
                          role='PARENT', start=23000))
        jobs.check_active_presentation(23200)
        jobs.scope_probe['future'].result(timeout=2)
        jobs.pump(23500)
        self.assertIsNone(engine.state.active_card)
        self.assertEqual(seen[-1], ['fold', 'floor', 'reason', 'wet'])
        self.assertEqual(engine.discussion_boundary['turn_id'], 'wet')

    def test_draft_verdict_covers_visible_point_only_over_an_intact_checked_prefix(self):
        for check_first_claim in (True, False):
            with self.subTest(check_first_claim=check_first_claim):
                engine, jobs = self.prepared()
                jobs.pump(20200)
                display = engine.state.active_card['display_id']
                engine.acknowledge_render(display, 20250)
                seen = []

                def check(packet):
                    seen.append([turn['turn_id'] for turn in packet['new_turns']])
                    return self.same(packet)

                engine.reasoner.check_discussion_scope = check
                engine.reasoner.build = lambda s: guide(s, NEXT)
                engine.push(event('claim', 'Both folds sagged at the same place.', start=22200))
                if check_first_claim:
                    jobs.check_active_presentation(22300)
                    jobs.scope_probe['future'].result(timeout=2)
                    jobs.pump(22500)
                jobs.pump(30200)
                jobs.future.result(timeout=2)
                jobs.pump(30300)
                engine.push(event('follow', 'Could the paper touching the cup be the part that matters?',
                                  role='PARENT', start=35200))
                jobs.pump(37200)
                jobs.scope_probe['future'].result(timeout=2)
                jobs.pump(37500)
                jobs.pump(40200)
                self.assertEqual(engine.state.active_card['display_id'], display)
                self.assertEqual(seen[-1], ['follow'])
                jobs.check_active_presentation(41000)
                if check_first_claim:
                    self.assertIsNone(jobs.scope_probe)
                    self.assertEqual(seen, [['claim'], ['follow']])
                else:
                    jobs.scope_probe['future'].result(timeout=2)
                    self.assertEqual(seen, [['follow'], ['claim', 'follow']])

    def confirmed_near_delivery(self):
        engine, jobs = self.prepared()
        seen = []

        def check(packet):
            seen.append(packet)
            return self.same(packet)

        engine.reasoner.check_discussion_scope = check
        engine.push(event('same-1', 'We can keep using the same sheet.', start=18000))
        jobs.pump(18100)
        jobs.scope_probe['future'].result(timeout=2)
        jobs.pump(19500)
        self.assertEqual(len(seen), 1)
        self.assertIsNone(engine.state.active_card)
        return engine, jobs, seen

    def test_question_elaboration_and_ack_during_check_reach_render_after_one_same(self):
        engine, jobs = self.prepared()
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        seen = []

        def check(packet):
            seen.append(packet)
            entered.set()
            if not release.wait(2):
                raise AssertionError('Scope check was not released')
            return self.same(packet)

        engine.reasoner.check_discussion_scope = check
        engine.push(event('same-1', 'We can keep using the same sheet.', start=18000))
        jobs.pump(18100)
        self.assertTrue(entered.wait(2))
        engine.push(event('same-2', 'And keep the cups on those marks.', start=18500))
        engine.push(event('question', 'Will you use the same number of pennies?',
                          role='PARENT', start=18800))
        engine.push(event('ack', 'Yeah.', start=19100))
        release.set()
        jobs.scope_probe['future'].result(timeout=2)
        jobs.pump(19500)
        jobs.pump(20200)

        card = engine.state.active_card
        self.assertIsNotNone(card)
        self.assertEqual(card['guidance']['message'], FIRST)
        self.assertTrue(jobs.check_active_presentation(20210))
        engine.acknowledge_render(card['display_id'], 20250)
        jobs.pump(20251)
        self.assertEqual(len(seen), 1)
        self.assertEqual(jobs.cadence.slots[0]['status'], 'DISPLAYED')
        self.assertEqual(engine.state.display_history[0]['rendered_at_ms'], 20250)
        self.assertEqual([turn['turn_id'] for turn in seen[0]['new_turns']], ['same-1'])

    def test_second_same_survives_another_final_instead_of_exhausting_scope_allowance(self):
        engine, jobs = self.prepared()
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        seen = []

        def check(packet):
            seen.append([turn['turn_id'] for turn in packet['new_turns']])
            if len(seen) == 2:
                entered.set()
                if not release.wait(2):
                    raise AssertionError('Second scope check was not released')
            return self.same(packet)

        engine.reasoner.check_discussion_scope = check
        engine.push(event('same-1', 'We can test the same sheet.', start=10000))
        jobs.pump(10100)
        jobs.scope_probe['future'].result(timeout=2)
        jobs.pump(12000)
        engine.push(event('same-2', 'We should keep the paper the same.', start=15000))
        jobs.pump(15100)
        jobs.pump(17200)
        self.assertTrue(entered.wait(2))
        engine.push(event('same-3', 'Yeah.', start=17500))
        release.set()
        jobs.scope_probe['future'].result(timeout=2)
        jobs.pump(18000)
        jobs.pump(20200)

        card = engine.state.active_card
        self.assertIsNotNone(card)
        self.assertEqual(card['guidance']['message'], FIRST)
        self.assertTrue(jobs.check_active_presentation(20210))
        engine.acknowledge_render(card['display_id'], 20250)
        jobs.pump(20251)
        self.assertEqual(seen, [['same-1'], ['same-1', 'same-2']])
        self.assertEqual([row['status'] for row in jobs.cadence.slots[0]['scope_checks']],
                         ['SAME', 'SAME'])
        self.assertEqual(jobs.cadence.slots[0]['status'], 'DISPLAYED')
        self.assertFalse(any('DISCUSSION_SCOPE_UNCONFIRMED' in str(row)
                             for row in engine.state.decisions))

    def test_unpainted_release_expires_and_new_speech_does_not_extend_it(self):
        engine, jobs, seen = self.confirmed_near_delivery()
        engine.push(event('same-2', 'The cups are still on the marks.', start=19800))
        jobs.pump(20200)
        card = engine.state.active_card
        self.assertIsNotNone(card)
        engine.push(event('same-3', 'I have the pennies here.', start=20800))
        self.assertTrue(jobs.check_active_presentation(20900))
        engine.push(event('same-4', 'The gap is still the same.', start=22300))
        self.assertTrue(jobs.check_active_presentation(22400))
        self.assertEqual(len(seen), 1)

        # The window is anchored to SAME at 19500, not the final at 22300.
        self.assertFalse(jobs.check_active_presentation(22501))
        jobs.scope_probe['future'].result(timeout=2)
        jobs.pump(22600)
        self.assertEqual(len(seen), 2)
        self.assertTrue(jobs.check_active_presentation(22600))
        engine.acknowledge_render(card['display_id'], 22650)
        self.assertEqual(engine.state.display_history[0]['rendered_at_ms'], 22650)

    def test_recent_same_never_authorizes_corrected_reassigned_or_deleted_source(self):
        for kind in ('TRANSCRIPT_CORRECTED', 'SPEAKER_REASSIGNED', 'TRANSCRIPT_RETRACTED'):
            for turn_id in ('c1', 'same-1'):
                with self.subTest(kind=kind, turn_id=turn_id):
                    engine, jobs, _ = self.confirmed_near_delivery()
                    engine.push(event('same-2', 'Keep the cups there.', start=19700))
                    engine.push(event(turn_id, 'Actually we used cardboard.', role='PARENT', kind=kind,
                                      start=0 if turn_id == 'c1' else 18000))
                    jobs.pump(20200)
                    self.assertIsNone(engine.state.active_card)
                    self.assertEqual(engine.state.display_history, [])
                    self.assertEqual(jobs.cadence.slots[0]['status'], 'MISSED')

    def test_recent_same_never_authorizes_withdrawn_session(self):
        engine, jobs, seen = self.confirmed_near_delivery()
        engine.push(event('same-2', 'Keep the cups there.', start=19700))
        engine.controls(consent_active=False)
        jobs.pump(20200)
        self.assertIsNone(engine.state.active_card)
        self.assertEqual(engine.state.display_history, [])
        self.assertEqual(jobs.cadence.slots[0]['reason'], 'CONTROLS_BLOCKED')
        self.assertEqual(len(seen), 1)

    def test_explicit_pivot_after_same_still_prevents_old_draft_delivery(self):
        engine, jobs, _ = self.confirmed_near_delivery()
        engine.push(event('pivot', 'Different question. What made the window wet?',
                          role='PARENT', start=19700))
        jobs.pump(20200)
        self.assertEqual(engine.discussion_boundary['turn_id'], 'pivot')
        self.assertFalse(any(row.get('guidance', {}).get('message') == FIRST
                             for row in engine.state.display_history))
        self.assertIsNone(engine.state.active_card)

    def test_unreviewed_implicit_pivot_is_removed_after_render_without_successor(self):
        engine, jobs = self.prepared()
        entered, release = Event(), Event()
        self.addCleanup(release.set)
        seen = []

        def check(packet):
            seen.append(packet)
            if len(seen) == 1:
                entered.set()
                if not release.wait(2):
                    raise AssertionError('Initial check was not released')
                return self.same(packet)
            return dict(state_version=packet['state_version'],
                        changed_at_turn_id='implicit-pivot', recap_turn_id=None)

        engine.reasoner.check_discussion_scope = check
        engine.push(event('same-1', 'I can use the same sheet.', start=18000))
        jobs.pump(18100)
        self.assertTrue(entered.wait(2))
        engine.push(event('implicit-pivot', 'The outside of this glass is wet. Where did that come from?',
                          role='PARENT', start=19000))
        self.assertIsNone(engine.discussion_boundary)
        release.set()
        jobs.scope_probe['future'].result(timeout=2)
        jobs.pump(19500)
        jobs.pump(20200)
        card = engine.state.active_card
        self.assertIsNotNone(card)  # Bounded release is not a verdict on the unseen tail.
        self.assertTrue(jobs.check_active_presentation(20210))
        engine.acknowledge_render(card['display_id'], 20250)
        self.assertTrue(jobs.check_active_presentation(20300))
        jobs.scope_probe['future'].result(timeout=2)
        jobs.pump(21000)
        self.assertIsNone(engine.state.active_card)
        self.assertEqual(len(engine.state.display_history), 1)
        self.assertEqual(engine.state.display_history[0]['retirement_reason'], 'DISCUSSION_CHANGED')
        self.assertEqual(engine.discussion_boundary['turn_id'], 'implicit-pivot')
        self.assertEqual(len(seen), 2)

    def test_child_already_proposing_test_still_refreshes_instead_of_releasing_recap(self):
        engine, jobs = self.prepared()
        engine.reasoner.check_discussion_scope = lambda packet: dict(
            state_version=packet['state_version'], changed_at_turn_id=None,
            recap_turn_id='child-test')
        engine.reasoner.build = lambda snapshot: guide(snapshot, NEXT)
        engine.push(event('child-test', 'I will keep the paper and gap the same and predict where it bends.',
                          start=18000))
        jobs.pump(18100)
        jobs.scope_probe['future'].result(timeout=2)
        jobs.pump(19500)
        self.assertEqual(jobs.cadence.slot['scope_checks'][0]['status'], 'RECAP')
        jobs.future.result(timeout=2)
        jobs.pump(19600)
        jobs.pump(20200)
        self.assertEqual(engine.state.active_card['guidance']['message'], NEXT)
        self.assertFalse(any(row.get('guidance', {}).get('message') == FIRST
                             for row in engine.state.display_history))


if __name__ == '__main__':
    unittest.main()
