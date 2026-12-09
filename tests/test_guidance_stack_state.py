import unittest

from src.ede import guidance_stack as stack
from src.ede.state import ConversationState


class GuidanceStackStateTests(unittest.TestCase):
    def setUp(self):
        self.state = ConversationState('museum', stack_enabled=True)
        self.state.set_controls(consent_active=True)
        self.turn('opening', 'PARENT', 'Should the museum keep the map?')

    def turn(self, tid, speaker, text, **changes):
        start = self.state.version * 1000
        self.state.append(dict(turn_id=tid, speaker=speaker, text=text,
                               start_ms=start, end_ms=start + 200, **changes))

    def row(self, message, *, issued=False):
        now = self.state.version * 1000
        record = dict(display_id='choice-' + str(len(self.state.display_history) + 1),
                      issued_at_ms=now, state_version=self.state.version,
                      guidance=dict(message=message, evidence_turn_ids=['opening'], confidence='HIGH'))
        if issued:
            record.update(delivery_status='ISSUED', delivery_deadline_ms=now + 500)
        else:
            record.update(delivery_status='RENDER_CONFIRMED', rendered_at_ms=now)
        self.state.display_history.append(record)
        return record

    def add(self, message, **kwargs):
        row = self.row(message, **kwargs)
        stack.apply_updates(self.state, [], row['issued_at_ms'], successor=row)
        return row

    def edit(self, record, action, ids):
        return dict(display_id=record['display_id'], action=action, evidence_turn_ids=ids)

    def check(self, *edits):
        return stack.validate_updates(self.state, self.state.snapshot(10000), list(edits))

    def ids(self):
        return [row['display_id'] for row in stack.live_items(self.state)]

    def test_separate_questions_survive_topic_followup_until_child_addresses_one(self):
        owner = self.add('If someone repairs your bike, who owns it?')
        loan = self.add('Museums can borrow something and let visitors see it.')
        self.turn('interest', 'CHILD', 'But people want to see it.')
        stack.apply_updates(self.state, self.check(), 3100)
        self.assertEqual(self.ids(), [owner['display_id'], loan['display_id']])
        self.turn('solved', 'CHILD', 'Give it back and borrow it for the show.')
        op = self.edit(loan, 'ADDRESSED', ['solved'])
        self.assertEqual(self.check(op), [op])
        stack.apply_updates(self.state, self.check(op), 4100)
        self.assertEqual(self.ids(), [owner['display_id']])
        self.assertEqual(self.state.active_card['display_id'], owner['display_id'])
        self.assertEqual(self.state.presentation_events[-1]['evidence_turn_ids'], ['solved'])
        self.assertFalse(loan['stack_active'])

    def test_requires_captured_target_and_unchanged_new_eligible_evidence(self):
        one = self.add('Who owns a restored map?')
        prior = self.state.snapshot(2000)
        self.turn('p', 'PARENT', 'Can the museum borrow it?')
        self.turn('c', 'CHILD', 'It can borrow it.', asr_confidence=0.1)
        self.turn('x', 'OTHER', 'It can go back for a week.')
        for ids in (['opening'], ['p'], ['p', 'c'], ['x'], ['missing']):
            self.assertEqual(self.check(self.edit(one, 'ADDRESSED', ids)), [])
        self.turn('good', 'CHILD', "They'll give it back.")
        op = self.edit(one, 'ADDRESSED', ['good'])
        self.assertEqual(stack.validate_updates(self.state, prior, [op]), [])
        self.assertEqual(self.check(op, op), [])
        two = self.add('Should its owner decide where it goes?')
        self.assertEqual(stack.validate_updates(self.state, prior, [self.edit(two, 'OUTDATED', ['p'])]), [])
        captured = self.state.snapshot(10000)
        self.turn('good', 'CHILD', 'Actually I meant something else.', event_type='TRANSCRIPT_CORRECTED')
        self.assertEqual(stack.validate_updates(self.state, captured, [op]), [])
        self.assertFalse(stack.live_items(self.state))

    def test_refinement_preserves_position_and_commits_only_on_render(self):
        first = self.add('Who ought to take care of the map?')
        second = self.add('Who should get to see it?')
        self.turn('detail', 'PARENT', 'The family can look after it safely too.')
        op = self.edit(first, 'REFINE', ['detail'])
        accepted = self.check(op)
        self.assertEqual(accepted, [op])
        stack.apply_updates(self.state, accepted, 3000)
        self.assertEqual(self.ids(), [first['display_id'], second['display_id']])
        revised = self.row('Who should care for it if both places can protect it?', issued=True)
        stack.apply_updates(self.state, accepted, 3000, successor=revised)
        self.assertEqual(revised['stack_id'], first['stack_id'])
        self.assertEqual(self.ids(), [revised['display_id'], second['display_id']])
        self.assertTrue(first['stack_active'])
        revised.update(rendered_at_ms=3100, delivery_status='RENDER_CONFIRMED')
        stack.confirm_render(self.state, revised, 3100)
        self.assertFalse(first['stack_active'])
        self.assertEqual(first['retirement_reason'], 'REFINED')
        self.assertEqual(self.ids(), [revised['display_id'], second['display_id']])

    def test_expiry_restores_only_unacknowledged_refinement(self):
        old = self.add('Who owns the map?')
        self.turn('p', 'PARENT', 'Two villages claim it now.')
        revised = self.row('Which village could lend it?', issued=True)
        stack.apply_updates(self.state, self.check(self.edit(old, 'REFINE', ['p'])), 3000, successor=revised)
        new = self.add('Who looks after the paper?')
        stack.expire_unrendered(self.state, revised['delivery_deadline_ms'] + 1)
        self.assertEqual(self.ids(), [old['display_id'], new['display_id']])
        self.assertEqual(revised['delivery_status'], 'EXPIRED')
        self.assertEqual(len(self.state.display_history), 3)

    def test_resolving_unacknowledged_refinement_does_not_revive_earlier_wording(self):
        old = self.add('What can change hands?')
        self.turn('p', 'PARENT', 'Talk about the right to show it.')
        revised = self.row('Could you lend just the right to show it?', issued=True)
        stack.apply_updates(self.state, self.check(self.edit(old, 'REFINE', ['p'])), 3000, successor=revised)
        self.turn('c', 'CHILD', 'Lend the map but keep ownership.')
        op = self.edit(revised, 'ADDRESSED', ['c'])
        stack.apply_updates(self.state, self.check(op), 4000)
        stack.expire_unrendered(self.state, 6000)
        self.assertFalse(self.ids())
        self.assertIsNone(self.state.active_card)

    def test_scope_change_only_retires_rows_before_cutoff_and_pause_is_permanent(self):
        old = self.add('What should the museum do?')
        self.turn('topic', 'CHILD', 'I want to talk about the race.')
        new = self.add('Who wins the race?')
        stack.clear_before(self.state, self.state.version, 4000)
        self.assertEqual(self.ids(), [new['display_id']])
        self.assertFalse(old['stack_active'])
        self.state.set_controls(paused=True)
        self.state.set_controls(paused=False)
        self.assertFalse(self.ids())
        self.assertIsNone(self.state.active_card)

    def test_legacy_state_omits_stack_and_rendered_history_is_never_backfilled(self):
        self.assertNotIn('guidance_stack', ConversationState('legacy').snapshot(0))
        self.row('Earlier, no longer live.')
        self.assertEqual(self.state.snapshot(9999)['guidance_stack'], [])

    def test_return_cannot_expose_an_eleventh_automatic_set_in_the_rolling_window(self):
        from src.ede.presentation import automatic_set_count
        held = self.add('Which clue would you trust?', issued=True)
        held.update(automatic=True)
        stack.buffer_pending(self.state, held['issued_at_ms'])
        for n in range(10):
            shown = self.add('A different point ' + str(n))
            shown.update(automatic=True, issued_at_ms=80000, displayed_at_ms=80000, rendered_at_ms=80000)
        self.assertEqual(automatic_set_count(self.state.display_history, 80100), 10)
        self.assertEqual(stack.claim_buffered(self.state, [held['display_id']], 80100), [])
        self.assertEqual(held['delivery_status'], 'BUFFERED')
        self.assertEqual(stack.claim_buffered(self.state, [held['display_id']], 140001), [held['display_id']])
        self.assertEqual(automatic_set_count(self.state.display_history, 140001), 1)


if __name__ == '__main__':
    unittest.main()
