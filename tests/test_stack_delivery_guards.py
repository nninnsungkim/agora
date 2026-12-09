"""Authored provider results through production parsing, Engine, and Governor."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from src.ede.contracts import empty_attentive_guidance
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.presentation import automatic_set_count
from src.ede.state import ConversationState
from tests.test_coaching_preparation import event
from tests.test_prepared_live_context import MATERIAL


BASE = 'Would a flat sheet and a folded sheet bend the same way?'
REVISED = 'Could you try turning the same folded sheet through a quarter turn?'


class StackDeliveryGuardTests(unittest.TestCase):
    def setUp(self):
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'OFFLINE_TEST', 'EDE_STREAM': '0'}):
            self.reasoner = GuidedReasoner(allow_paid_api=True, enable_search=False,
                                           deep_nudges=False)
        self.state = ConversationState('guard-test')
        self.state.set_controls(consent_active=True, context_consent_active=True)
        self.state.session_brief = dict(title='Paper bridge', prepared_investigations=deepcopy(MATERIAL))
        self.engine = Engine(self.state, self.reasoner, stack_enabled=True, relevance_enabled=False)
        self.addCleanup(self.engine.close)
        self.engine.push(event('c1', "Paper is just paper. It'll always bend."))
        candidate = self.propose(200, message=BASE, investigation='compare-shapes')
        self.first = self.engine.commit(candidate, 210)
        self.assertTrue(self.first['issued'])
        self.first_id = self.first['display_id']
        self.engine.acknowledge_render(self.first_id, 215)
        self.engine.push(event('c2', "Oh, the sides lean down when I turn it sideways.", start=1000))

    def propose(self, at, *, message=None, investigation=None, action=None,
                target=None, evidence=None, confidence='HIGH', requires_source=False, boundary=False,
                inquiry=None):
        def response(packet, **options):
            out = empty_attentive_guidance(packet)
            out.pop('retire_display_id')
            tid = packet['latest_turn_id']
            out.update(speaker_assignments=[], stack_updates=None, prepared_investigation_id=investigation)
            out['context_update'] = inquiry
            if message:
                out['guidance'] = dict(message=message, confidence=confidence, evidence_turn_ids=[tid])
                out['learning_update'] = dict(plan=dict(evidence_turn_ids=[tid],
                    intended_child_action='Predict a difference.', opportunity=message), review=None)
            if action:
                out['stack_updates'] = [dict(display_id=target or self.first_id, action=action,
                                             evidence_turn_ids=evidence or [tid])]
            out['safeguards']['requires_verified_knowledge'] = requires_source
            if boundary:
                out['safeguards']['participation_boundary_turn_ids'] = [tid]
            return out

        with patch.object(self.reasoner.provider, 'request', side_effect=response) as transport:
            snapshot = self.state.snapshot(at)
            snapshot['delivery_policy'] = dict(cadence_is_target=True, fresh_contribution_required=False)
            candidate = self.engine.prepare_snapshot(snapshot)
        self.assertEqual(transport.call_count, 1)
        self.assertIsNone(candidate['error'], candidate.get('validation_error'))
        return candidate

    def messages(self, now):
        return [r['guidance']['message'] for r in self.engine.presentation(now)['guidance_stack']]

    def test_wait_remembers_family_work_as_of_the_original_turn_and_correction_clears_it(self):
        self.engine.push(event('p1', 'We turned the sheet, so what else changed?', role='PARENT', start=1200))
        note = dict(open_question=dict(question='What explains the sideways bend?', evidence_turn_ids=['c2', 'p1']),
                    child_idea_turn_ids=['c2'], parent_contribution_turn_ids=['p1'])
        draft = self.propose(1350, inquiry=note)
        self.engine.push(event('c3', 'Wait, my thumb was pushing one side!', start=1400))
        result = self.engine.commit(draft, 1520)
        self.assertFalse(result['displayed'])
        packet = self.reasoner.build_context(self.state.snapshot(1530))
        self.assertEqual(packet['interaction_context'], dict(**note, reviewed_through_turn_id='p1',
                         based_on_state_version=draft['snapshot_version']))
        self.assertEqual(packet['latest_turn_id'], 'c3')
        changed = self.propose(1550, inquiry=note)
        self.engine.push(event('c2', 'Actually, it stayed upright.', start=1000, kind='TRANSCRIPT_CORRECTED'))
        self.engine.commit(changed, 1620)
        self.assertIsNone(self.state.interaction_context)

    def test_wrong_speaker_note_is_discarded_independently_of_a_valid_card(self):
        note = dict(open_question=None, child_idea_turn_ids=[], parent_contribution_turn_ids=['c2'])
        result = self.engine.commit(self.propose(1200, message=REVISED, inquiry=note), 1220)
        self.assertTrue(result['issued'], result['reason_codes'])
        self.assertIsNone(self.state.interaction_context)
        self.assertIn(dict(field='interaction_context', reason='INVALID_INQUIRY_EVIDENCE',
                           action='DISCARDED_NOT_COMMITTED'), result['metadata_issues'])

    def test_broken_ancillary_reference_does_not_lose_supported_family_work(self):
        self.engine.push(event('p1','What changed when you turned it?',role='PARENT',start=1200))
        grounded = dict(kind='TRIED', summary='The child turned the sheet.', tentative=True,
                        evidence_turn_ids=['c2'])
        invented = dict(kind='TRIED', summary='A different material worked.', tentative=False,
                        evidence_turn_ids=['c2','absent'])
        note = dict(open_question=dict(question='What changed when the sheet turned?',evidence_turn_ids=['p1']),
                    child_idea_turn_ids=['c2'],parent_contribution_turn_ids=['c1','p1'],
                    steps=[grounded,invented])
        result = self.engine.commit(self.propose(1500,inquiry=note),1501)
        self.assertIn(dict(field='interaction_context',reason='INVALID_INQUIRY_EVIDENCE',
                           action='PARTIALLY_RETAINED'),result['metadata_issues'])
        next_packet = self.reasoner.build_context(self.state.snapshot(1520))
        self.assertEqual(next_packet['interaction_context']['parent_contribution_turn_ids'],['p1'])
        self.assertEqual(next_packet['interaction_context']['steps'],[grounded])
        self.assertEqual(next_packet['interaction_context']['open_question'],note['open_question'])
        self.assertNotIn('A different material worked.',str(next_packet))
        # A reference to the wrong speaker never becomes evidence for the parent.
        self.engine.push(event('p1','I meant a different piece.',role='PARENT',start=1200,kind='TRANSCRIPT_CORRECTED'))
        self.assertIsNone(self.state.interaction_context)

    def test_invalid_open_question_cannot_erase_or_replace_the_previous_question(self):
        original = dict(open_question=dict(question='What changed?',evidence_turn_ids=['c2']),
                        child_idea_turn_ids=['c2'],parent_contribution_turn_ids=[])
        self.engine.commit(self.propose(1200,inquiry=original),1220)
        self.engine.push(event('c3','Let us try again tomorrow.', start=1400))
        invalid = dict(open_question=dict(question='An unrelated question?',evidence_turn_ids=['c3','absent']),
                       parent_contribution_turn_ids=[],child_idea_turn_ids=['c3'])
        self.engine.commit(self.propose(1600,inquiry=invalid),1620)
        self.assertEqual(self.state.interaction_context['open_question'],original['open_question'])

    def test_prepared_id_can_refine_its_current_slot_and_only_that_slot(self):
        candidate = self.propose(1200, message=REVISED, investigation='compare-shapes', action='REFINE')
        self.assertIsNone(candidate['prepared_investigation_issue'])
        self.assertEqual(candidate['prepared_investigation_id'], 'compare-shapes')
        result = self.engine.commit(candidate, 1220)
        self.assertTrue(result['issued'], result['reason_codes'])
        self.engine.acknowledge_render(result['display_id'], 1225)
        live = self.engine.presentation(1226)['guidance_stack']
        self.assertEqual([(r['stack_id'], r['prepared_investigation_id'], r['guidance']['message'])
                          for r in live], [(self.first_id, 'compare-shapes', REVISED)])
        self.engine.push(event('c3', 'Can both cups be paper too?', start=1400))
        repeat = self.propose(1600, message='What else could you do to the sheet?',
                              investigation='compare-shapes')
        blocked = self.engine.commit(repeat, 1620)
        self.assertEqual(blocked['reason_codes'], ['PREPARED_INVESTIGATION_ALREADY_OFFERED'])
        self.assertEqual(self.messages(1630), [REVISED])
        gone = self.propose(1700, message='Could you put coins across it?',
                            investigation='compare-shapes', action='REFINE', target=self.first_id)
        self.assertFalse(self.engine.commit(gone, 1710)['displayed'])
        self.assertEqual(self.messages(1720), [REVISED])

    def test_unverified_knowledge_cannot_refine_an_existing_item(self):
        draft = self.propose(1200, message=REVISED, action='REFINE', requires_source=True)
        result = self.engine.commit(draft, 1230)
        self.assertEqual(result['decision'], 'DEFER')
        self.assertEqual(result['reason_codes'], ['VERIFIED_KNOWLEDGE_NOT_CONNECTED'])
        self.assertEqual(self.messages(1240), [BASE])
        self.assertEqual(automatic_set_count(self.state.display_history, 1240), 1)

    def test_low_confidence_refinement_does_not_touch_original(self):
        draft = self.propose(1200, message=REVISED, action='REFINE', confidence='LOW')
        result = self.engine.commit(draft, 1230)
        self.assertEqual(result['reason_codes'], ['LOW_CONFIDENCE'])
        self.assertEqual(self.messages(1240), [BASE])

    def test_new_completed_reversal_fences_delayed_addressed_and_refine(self):
        resolved = self.propose(1200, action='ADDRESSED')
        refine = self.propose(1201, message=REVISED, action='REFINE')
        self.engine.push(event('c3', "Wait. Forget that. I turned the cups.", start=1400))
        self.engine.commit(resolved, 1600)
        self.assertEqual(self.messages(1601), [BASE])
        self.engine.commit(refine, 1605)
        self.assertEqual(self.messages(1610), [BASE])

    def test_later_parent_reply_keeps_the_childs_observed_contribution(self):
        addressed = self.propose(1200, action='ADDRESSED')
        self.engine.push(event('p3', 'I can hold the supports.', role='PARENT', start=1400))
        self.engine.commit(addressed, 1600)
        self.assertEqual(self.messages(1610), [])
        self.assertEqual(self.state.display_history[0]['retirement_reason'], 'ADDRESSED')

    def test_answer_clears_card_and_old_working_question_when_successor_is_held(self):
        self.state.interaction_context = dict(open_question=dict(
            question='How will the shape of the paper change the bend?', evidence_turn_ids=['c1']))
        draft = self.propose(1200, action='ADDRESSED', message=REVISED)
        draft['error'] = 'DISCUSSION_SCOPE_UNCONFIRMED'
        self.engine.push(event('c3', "I like using paper. It's fun to fold.", start=1400))
        result = self.engine.commit(draft, 1600)
        self.assertEqual(result['reason_codes'], ['DISCUSSION_SCOPE_UNCONFIRMED'])
        self.assertEqual(self.messages(1601), [])
        self.assertIsNone(self.state.interaction_context['open_question'])
        self.assertEqual(self.state.presentation_events[-1]['evidence_turn_ids'], ['c2'])
        self.assertEqual(automatic_set_count(self.state.display_history, 1601), 1)

    def test_answer_does_not_clear_a_different_open_question(self):
        self.state.interaction_context = dict(open_question=dict(
            question='Why do the sides lean sideways?', evidence_turn_ids=['c2']))
        draft = self.propose(1200, action='ADDRESSED')
        self.engine.commit(draft, 1230)
        self.assertEqual(self.messages(1231), [])
        self.assertIsNotNone(self.state.interaction_context['open_question'])

    def test_answer_does_not_outlive_new_reversal_or_correction(self):
        draft = self.propose(1200, action='ADDRESSED', message=REVISED)
        draft['error'] = 'DISCUSSION_SCOPE_UNCONFIRMED'
        self.engine.push(event('c3', "I like folded paper, but I got it mixed up.", start=1400))
        self.engine.commit(draft, 1500)
        self.assertEqual(self.messages(1501), [BASE])
        self.engine.push(event('c2', 'Actually it stayed in place.', start=1000, kind='TRANSCRIPT_CORRECTED'))
        self.engine.commit(draft, 1550)
        self.assertFalse(any(event.get('reason') == 'ADDRESSED' for event in self.state.presentation_events))

    def test_stopping_an_activity_clears_work_without_stopping_the_session(self):
        self.state.interaction_context = dict(open_question=dict(
            question='How does the paper bend?', evidence_turn_ids=['c1']))
        self.engine.push(event('c3', 'Could we stop the experiment now? I wanted to ask about school.', start=1400))
        self.assertEqual(self.messages(1440), [])
        self.assertIsNone(self.state.interaction_context)
        self.assertEqual(self.engine.discussion_boundary['kind'], 'CHILD_STOPPED_ACTIVITY')
        self.assertFalse(self.engine.closed)
        self.assertFalse(self.state.controls['child_wants_stop'])
        self.engine.push(event('c4', 'Some birds keep landing by the school windows.', start=1700))
        self.assertEqual(self.state.latest_turn()['turn_id'], 'c4')

    def test_questions_and_parent_speech_do_not_fake_activity_refusal(self):
        for i, (text, role) in enumerate((
                ('What happens if we stop the game?', 'CHILD'),
                ('Could we stop the experiment tomorrow?', 'CHILD'),
                ('Could we stop the experiment?', 'PARENT'),
                ('He said, "Can we stop the game now?"', 'CHILD'))):
            self.engine.push(event(f'later{i}', text, role=role, start=1500+i*100))
            self.assertIsNone(self.engine.discussion_boundary, text)
        self.assertEqual(self.messages(1950), [BASE])

    def test_question_already_asked_can_retire_while_child_continues_without_assigning_uptake(self):
        self.engine.push(event('p', 'Would the flat and folded papers bend the same?',
                               role='PARENT', start=1400))
        asked = self.propose(1520, action='PARENT_ASKED', evidence=['p'])
        self.engine.push(event('later', 'Hang on. Which sheet?', start=1570))
        self.engine.commit(asked, 1700)
        self.assertEqual(self.messages(1701), [])
        self.assertEqual(self.state.presentation_events[-1]['reason'], 'PARENT_ASKED')
        self.assertEqual(self.state.presentation_events[-1]['evidence_turn_ids'], ['p'])
        self.assertEqual(self.state.learning_history[0]['reviews'], [])
        self.assertEqual(automatic_set_count(self.state.display_history, 1701), 1)

    def test_answer_to_parent_needs_ordered_speaker_evidence(self):
        self.engine.push(event('p', 'How might the two shapes bend?', role='PARENT', start=1400))
        self.engine.push(event('reply', 'The folded one only bends sideways.', start=1600))
        for action, ids in [('PARENT_ASKED', ['reply']), ('ADDRESSED', ['p']),
                            ('CHILD_RESPONDED', ['p']), ('CHILD_RESPONDED', ['reply']),
                            ('CHILD_RESPONDED', ['p', 'c2'])]:
            with self.subTest(action=action, ids=ids):
                wrong = self.propose(1750, action=action, evidence=ids)
                self.engine.commit(wrong, 1760)
                self.assertEqual(self.messages(1761), [BASE])
        reply = self.propose(1770, action='CHILD_RESPONDED', evidence=['p', 'reply'])
        self.engine.commit(reply, 1780)
        self.assertEqual(self.messages(1781), [])
        self.assertEqual(self.state.presentation_events[-1]['reason'], 'CHILD_RESPONDED')
        self.assertEqual(self.state.presentation_events[-1]['evidence_turn_ids'], ['p', 'reply'])

    def test_parent_retraction_before_commit_keeps_question_available(self):
        self.engine.push(event('p', 'Could we test both papers?', role='PARENT', start=1400))
        asked = self.propose(1520, action='PARENT_ASKED')
        self.engine.push(event('p2', 'Let me take that back.', role='PARENT', start=1570))
        self.engine.commit(asked, 1700)
        self.assertEqual(self.messages(1701), [BASE])

    def test_stack_history_after_correction_excludes_invalidated_wording(self):
        self.engine.push(event('c1', 'Actually I was talking about cloth.', kind='TRANSCRIPT_CORRECTED'))
        self.assertEqual(self.messages(1200), [])
        context = self.reasoner.build_context(self.state.snapshot(1200))
        self.assertNotIn(BASE, json.dumps(context))
        self.assertEqual(automatic_set_count(self.state.display_history, 1200), 1)

    def test_activity_retirement_does_not_require_a_successor_or_consume_an_exposure(self):
        self.engine.push(event('stop', "I'm finished folding for now.", start=1400))
        result = self.engine.commit(self.propose(1600, boundary=True, action='OUTDATED'), 1610)
        self.assertEqual(result['reason_codes'], ['NO_NUDGE_AT_SPOKEN_BOUNDARY'])
        self.assertEqual(self.messages(1620), [])
        self.engine.push(event('follow', 'Okay.', start=1800))
        self.assertEqual(self.messages(1910), [])
        self.assertEqual(self.state.display_history[-1]['retirement_reason'], 'OUTDATED')
        self.assertEqual(automatic_set_count(self.state.display_history, 1910), 1)

    def test_new_inquiry_does_not_override_participation_controls(self):
        self.engine.push(event('stop', 'I want to stop.', start=1400))
        self.engine.commit(self.propose(1600, boundary=True), 1610)
        self.assertEqual(self.messages(1615), [BASE])
        self.state.set_controls(child_wants_stop=True)
        self.engine.push(event('new', 'Different question. Why do wheels wobble?', start=2100))
        self.assertTrue(self.state.controls['child_wants_stop'])
        self.assertIsNone(self.state.active_card)
        self.assertEqual(self.messages(2210), [])

    def test_at_cap_spoken_boundary_retires_only_its_validated_target(self):
        for i in range(9):
            # Already consumed exposures; no message is required to count one.
            self.state.display_history.append(dict(display_id=f'other-{i}', automatic=True,
                issued_at_ms=300+i, displayed_at_ms=301+i, rendered_at_ms=301+i))
        self.engine.push(event('c3', 'Please stop. I do not want to play this anymore.', start=1400))
        candidate = self.propose(1600, boundary=True, action='OUTDATED')
        result = self.engine.commit(candidate, 1620)
        self.assertEqual(result['reason_codes'], ['NO_NUDGE_AT_SPOKEN_BOUNDARY'])
        self.assertEqual(self.messages(1630), [])
        self.assertEqual(automatic_set_count(self.state.display_history, 1630), 10)

    def test_stale_withdrawal_cannot_clear_current_choices(self):
        prompt = self.propose(1200, boundary=True)
        prompt['session_id'] = 'different-family-session'
        blocked = self.engine.commit(prompt, 1220)
        self.assertEqual(blocked['error'], 'SESSION_CLOSED_OR_MISMATCH')
        self.assertEqual(self.messages(1225), [BASE])

    def test_withdrawal_and_late_generation_cannot_restore_words_to_diagnostics(self):
        draft = self.propose(1200, message=REVISED, action='REFINE')
        self.engine.controls(context_consent_active=False)
        self.assertEqual(self.messages(1210), [])
        self.assertNotIn(BASE, json.dumps(self.state.display_history))
        self.assertNotIn(BASE, json.dumps(self.state.decisions))
        self.engine.controls(context_consent_active=True)
        self.engine.commit(draft, 1220)
        self.assertEqual(self.messages(1230), [])
        self.assertNotIn(REVISED, json.dumps(self.state.decisions))
        self.assertEqual(automatic_set_count(self.state.display_history, 1240), 1)


if __name__ == '__main__':
    unittest.main()
