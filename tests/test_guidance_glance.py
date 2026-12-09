"""Pure parent-glance metadata, never a coaching or attention judgment."""
from copy import deepcopy
from types import SimpleNamespace
import unittest


EMPTY = dict(display_id=None, context_through_ms=None,
             newer_completed_speech=False, previous_display_id=None)


class GuidanceGlanceTests(unittest.TestCase):
    def fixture(self):
        previous = dict(display_id='previous', issued_at_ms=500, rendered_at_ms=600,
                        automatic=True, displayed_at_ms=600, invalidated=False,
                        guidance=dict(message='An earlier useful point.'))
        card = dict(display_id='active', issued_at_ms=1500, rendered_at_ms=1600,
                    automatic=True, displayed_at_ms=1600, invalidated=False,
                    reviewed_through_ms=1000,
                    reference_delivery=dict(reviewed_through_ms=800),
                    guidance=dict(message='The current useful point.'))
        own_decision = dict(display_id='active', issued=True, decision='SHOW',
            reason_codes=['USEFUL_GROUNDED_GUIDANCE'], decided_at_ms=1500,
            replacement_decision=dict(replace=True, retire=False),
            guidance_change=dict(relation='EXTENDS', contribution='A new comparison.',
                                 advantage='A more useful way to test the idea.'),
            reasoning=dict(retire_display_id='previous'))
        state = SimpleNamespace(controls=dict(consent_active=True),
            turns={'before': dict(turn_id='before', end_ms=900, transcript_status='FINAL'),
                   'at': dict(turn_id='at', end_ms=1000, transcript_status='FINAL')},
            display_history=[previous, deepcopy(card)], decisions=[own_decision])
        return state, card

    @staticmethod
    def glance(state, card):
        from src.ede.presentation import guidance_glance
        return guidance_glance(state, card)

    def test_absent_card_and_withdrawn_consent_return_text_free_empty_metadata(self):
        state, card = self.fixture()
        self.assertEqual(self.glance(state, None), EMPTY)
        state.controls['consent_active'] = False
        self.assertEqual(self.glance(state, card), EMPTY)

    def test_invalidated_or_erased_active_card_cannot_expose_glance_metadata(self):
        for change in ('invalidated', 'erased'):
            with self.subTest(change=change):
                state, card = self.fixture()
                if change == 'invalidated':
                    card['invalidated'] = True
                else:
                    card.pop('guidance')
                self.assertEqual(self.glance(state, card), EMPTY)

    def test_payload_uses_actual_card_evidence_cutoff_not_issue_time_or_later_decisions(self):
        state, card = self.fixture()
        state.decisions.append(dict(decision='WAIT', state_version=90,
                                    reviewed_through_ms=9000, decided_at_ms=10000))
        result = self.glance(state, card)
        self.assertEqual(result, dict(display_id='active', context_through_ms=1000,
                                     newer_completed_speech=False, previous_display_id='previous'))

    def test_zero_is_a_real_cutoff_and_does_not_select_reference_fallback(self):
        state, card = self.fixture()
        card['reviewed_through_ms'] = 0
        result = self.glance(state, card)
        self.assertEqual(result['context_through_ms'], 0)
        self.assertTrue(result['newer_completed_speech'])

    def test_reference_cutoff_is_fallback_only_and_missing_cutoff_makes_no_coverage_claim(self):
        state, card = self.fixture()
        card['reviewed_through_ms'] = None
        self.assertEqual(self.glance(state, card)['context_through_ms'], 800)
        card.pop('reviewed_through_ms')
        self.assertEqual(self.glance(state, card)['context_through_ms'], 800)
        card.pop('reference_delivery')
        result = self.glance(state, card)
        self.assertIsNone(result['context_through_ms'])
        self.assertFalse(result['newer_completed_speech'])

    def test_only_newer_current_final_or_corrected_speech_sets_the_flag(self):
        for status, newer in [('PARTIAL', False), ('RETRACTED', False),
                              ('FINAL', True), ('CORRECTED', True)]:
            with self.subTest(status=status):
                state, card = self.fixture()
                state.turns['new'] = dict(turn_id='new', end_ms=1100, transcript_status=status)
                self.assertEqual(self.glance(state, card)['newer_completed_speech'], newer)

    def test_equal_or_earlier_completed_speech_is_not_newer(self):
        state, card = self.fixture()
        for end_ms in (500, 1000):
            state.turns['new'] = dict(turn_id='new', end_ms=end_ms, transcript_status='CORRECTED')
            self.assertFalse(self.glance(state, card)['newer_completed_speech'])

    def test_low_confidence_completed_speech_still_indicates_unreviewed_speech_without_authorizing_guidance(self):
        state, card = self.fixture()
        state.turns['new'] = dict(turn_id='new', end_ms=1100, transcript_status='FINAL',
                                  speaker='OTHER', asr_confidence=.1)
        result = self.glance(state, card)
        self.assertTrue(result['newer_completed_speech'])
        self.assertEqual(result['display_id'], 'active')

    def test_unrelated_later_decision_cannot_replace_the_active_cards_actual_predecessor(self):
        state, card = self.fixture()
        state.display_history.append(dict(display_id='unrelated', rendered_at_ms=700,
            issued_at_ms=650, invalidated=False, guidance=dict(message='Another point.')))
        state.decisions.extend([
            dict(display_id='unrelated', issued=True, replacement_decision=dict(replace=True),
                 guidance_change=dict(relation='EXTENDS'), reasoning=dict(retire_display_id='unrelated')),
            dict(decision='WAIT', replacement_decision=dict(replace=True),
                 guidance_change=dict(relation='EXTENDS'), reasoning=dict(retire_display_id='unrelated')),
        ])
        self.assertEqual(self.glance(state, card)['previous_display_id'], 'previous')

    def test_same_display_id_on_a_nonissued_followup_is_not_a_replacement_authorization(self):
        state, card = self.fixture()
        state.decisions[0]['issued'] = False
        self.assertIsNone(self.glance(state, card)['previous_display_id'])
        state.decisions[0].pop('issued')
        self.assertIsNone(self.glance(state, card)['previous_display_id'])

    def test_later_same_card_followup_does_not_hide_its_original_issued_replacement(self):
        state, card = self.fixture()
        state.decisions.append(dict(display_id='active', decision='WAIT', issued=False,
            replacement_decision=dict(replace=False), reasoning=dict(retire_display_id=None)))
        self.assertEqual(self.glance(state, card)['previous_display_id'], 'previous')

    def test_unapproved_or_incomplete_replacement_metadata_does_not_invent_a_previous_point(self):
        for missing in ('decision', 'approved', 'change', 'retire_target', 'unknown_target'):
            with self.subTest(missing=missing):
                state, card = self.fixture()
                if missing == 'decision':
                    state.decisions.clear()
                elif missing == 'approved':
                    state.decisions[0]['replacement_decision']['replace'] = False
                elif missing == 'change':
                    state.decisions[0]['guidance_change'] = None
                elif missing == 'retire_target':
                    state.decisions[0]['reasoning']['retire_display_id'] = None
                else:
                    state.decisions[0]['reasoning']['retire_display_id'] = 'missing'
                self.assertIsNone(self.glance(state, card)['previous_display_id'])

    def test_alternative_label_cannot_reclassify_history_as_an_approved_progression(self):
        state, card = self.fixture()
        state.decisions[0]['guidance_change']['relation'] = 'ALTERNATIVE'
        self.assertIsNone(self.glance(state, card)['previous_display_id'])

    def test_unrendered_invalidated_or_discussion_changed_history_is_not_a_previous_point(self):
        for change in ('unrendered', 'invalidated', 'discussion_changed', 'erased'):
            with self.subTest(change=change):
                state, card = self.fixture()
                previous = state.display_history[0]
                if change == 'unrendered':
                    previous['rendered_at_ms'] = None
                elif change == 'invalidated':
                    previous['invalidated'] = True
                elif change == 'discussion_changed':
                    previous['retirement_reason'] = 'DISCUSSION_CHANGED'
                else:
                    previous.pop('guidance')
                self.assertIsNone(self.glance(state, card)['previous_display_id'])

    def test_a_previous_card_cannot_have_been_rendered_after_the_active_card_started(self):
        state, card = self.fixture()
        state.display_history[0]['rendered_at_ms'] = 1550
        self.assertIsNone(self.glance(state, card)['previous_display_id'])

    def test_repeated_glances_do_not_mutate_cards_decisions_or_delivery_accounting(self):
        from src.ede.presentation import automatic_set_count
        state, card = self.fixture()
        before_state, before_card = deepcopy(state), deepcopy(card)
        count = automatic_set_count(state.display_history, 2000)
        for _ in range(10):
            result = self.glance(state, card)
            self.assertEqual(set(result), set(EMPTY))
            self.assertNotIn('message', str(result))
        self.assertEqual(state, before_state)
        self.assertEqual(card, before_card)
        self.assertEqual(automatic_set_count(state.display_history, 2000), count)

    def test_existing_view_refreshes_glance_after_new_speech_without_repainting_card(self):
        from src.iphone_experiment import Rehearsal
        from tests.test_coaching_preparation import event
        from tests.test_durable_guidance import ready

        engine = ready()
        self.addCleanup(engine.close)
        issued = engine.decide(200)
        self.assertTrue(issued.get('issued'), issued)
        engine.acknowledge_render(issued['display_id'], 250)
        app = Rehearsal()
        self.addCleanup(app.session_preparer.close)
        app.engine, app.phase = engine, 'live'
        app.now = lambda: 2000
        small = app.view(engine.state.session_id, include_diagnostics=False)
        self.assertNotIn('guidance_glance', small)
        first = app.view(engine.state.session_id, include_turns=True, include_diagnostics=False)
        self.assertFalse(first['guidance_glance']['newer_completed_speech'])
        revision = first['presentation']['revision']
        engine.push(event('new', 'I could predict where the next fold will bend.', start=2100))
        app.now = lambda: 2300
        later = app.view(engine.state.session_id, since_revision=revision,
                         include_turns=True, include_history=False, include_diagnostics=False)
        self.assertTrue(later['presentation']['unchanged'])
        self.assertEqual(later['guidance_glance']['display_id'], issued['display_id'])
        self.assertEqual(later['guidance_glance']['context_through_ms'],
                         first['guidance_glance']['context_through_ms'])
        self.assertTrue(later['guidance_glance']['newer_completed_speech'])
        self.assertNotIn('delivered_cards', later)
        self.assertEqual(len(engine.state.display_history), 1)
        self.assertEqual(engine.state.display_history[0]['rendered_at_ms'], 250)


if __name__ == '__main__':
    unittest.main()
