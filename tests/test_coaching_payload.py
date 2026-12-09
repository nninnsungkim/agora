"""Lossless compact model input; authored fixtures, no provider calls."""
from copy import deepcopy
import json
import unittest

from src.ede.context import coaching_context
from src.ede.state import ConversationState
from src.ede.transcript_evidence import transcript_evidence


def snapshot():
    state = ConversationState('compact-fixture', topic='A bridge that holds ten pennies')
    state.set_controls(consent_active=True)
    for index, (speaker, words) in enumerate((
            ('CHILD', "It bent at six. Maybe I'll fold the sides."),
            ('PARENT', '  What would you  keep the same?\n'),
            ('CHILD', 'The cups. I marked them.'))):
        state.append(dict(turn_id=f't{index}', speaker=speaker,
            speaker_id='adult' if speaker == 'PARENT' else 'child',
            role_source='AUTHORED_FIXTURE', transcript_version=1, text=words,
            start_ms=index * 1000, end_ms=index * 1000 + 900,
            source='TIMED_TEXT', input_kind='SYNTHETIC_TEXT',
            asr_confidence=.99, speaker_confidence=.8, timing_source='AUTHORED_REPLAY'))
    return state.snapshot(3100)


def expand_turn(turn, context):
    row = deepcopy(turn)
    row.update(context['turn_metadata'][row.pop('metadata_index')])
    return row


def encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


class CoachingPayloadTests(unittest.TestCase):
    def test_default_retains_legacy_projection(self):
        source = snapshot()
        actual = coaching_context(source)
        self.assertEqual(actual, coaching_context(source, compact=False))
        self.assertEqual(actual['latest_turn'], actual['session_evidence'][-1])
        self.assertIn('text', actual['parent_voice']['examples'][0])
        self.assertIn('active_guidance', actual)
        self.assertNotIn('turn_metadata', actual)

    def test_every_final_word_metadata_and_uncertainty_survive_without_mutating_state(self):
        source = snapshot()
        source['session_evidence'][0].update(asr_confidence=None, speaker_confidence=None,
            role_source='CONTEXT_INFERRED', overlap_ms=320, overlap_with_turn_id='t1')
        source['session_evidence'][1]['text'] += ' Original wording. ' * 300
        original = deepcopy(source)
        legacy = coaching_context(source)
        compact = coaching_context(source, compact=True)
        self.assertEqual([expand_turn(turn, compact) for turn in compact['session_evidence']],
                         legacy['session_evidence'])
        self.assertEqual(len(compact['turn_metadata']), 1)
        first = compact['session_evidence'][0]
        self.assertIsNone(first['asr_confidence'])
        self.assertIsNone(first['speaker_confidence'])
        self.assertEqual(first['role_source'], 'CONTEXT_INFERRED')
        self.assertEqual(first['overlap_ms'], 320)
        self.assertEqual(first['transcription_evidence'], legacy['session_evidence'][0]['transcription_evidence'])
        compact['session_evidence'][0]['text'] = 'External change'
        self.assertEqual(source, original)

    def test_latest_turn_reference_does_not_discard_partial_or_new_revision(self):
        source = snapshot()
        compact = coaching_context(source, compact=True)
        self.assertEqual(compact['latest_turn_id'], 't2')
        self.assertNotIn('latest_turn', compact)
        for changes in (dict(turn_id='partial', transcript_status='PARTIAL', text='Wait, maybe'),
                        dict(transcript_version=2, transcript_status='CORRECTED', text='Not six, eight.')):
            with self.subTest(changes=changes):
                source['latest_turn'] = dict(source['session_evidence'][-1], **changes)
                compact = coaching_context(source, compact=True)
                legacy = coaching_context(source)
                self.assertEqual(expand_turn(compact['latest_turn'], compact), legacy['latest_turn'])
                self.assertEqual(compact['latest_turn_id'], changes.get('turn_id', 't2'))
        source['latest_turn'] = None
        self.assertIsNone(coaching_context(source, compact=True)['latest_turn_id'])

    def test_parent_wording_references_recover_normalized_and_bounded_excerpt(self):
        source = snapshot()
        words = '  Try a different angle.  ' * 40
        source['session_evidence'][1]['text'] = words
        normalized = ' '.join(words.split())
        bounded = normalized[:239].rsplit(' ', 1)[0] + '…'
        source['parent_voice']['examples'] = [dict(turn_id='t1', text=bounded)]
        source['parent_voice']['wording_stats'] = dict(sample_count=1, mean_words_per_turn=40)
        compact = coaching_context(source, compact=True)
        example = compact['parent_voice']['examples'][0]
        self.assertNotIn('text', example)
        self.assertEqual(normalized[:example['text_span_chars']] + '…', bounded)
        self.assertEqual(compact['parent_voice']['wording_stats'], source['parent_voice']['wording_stats'])
        self.assertEqual(compact['parent_voice']['usage_boundary'], source['parent_voice']['usage_boundary'])
        source['parent_voice']['examples'] = [dict(turn_id='t1', text=normalized)]
        self.assertEqual(coaching_context(source, compact=True)['parent_voice']['examples'], [dict(turn_id='t1')])

    def test_unmatched_or_distinct_parent_wording_is_not_silently_removed(self):
        source = snapshot()
        examples = [dict(turn_id='missing', text='A separate example.'),
                    dict(turn_id='t1', text='A different version of the wording.')]
        source['parent_voice']['examples'] = examples
        self.assertEqual(coaching_context(source, compact=True)['parent_voice']['examples'], examples)

    def test_active_card_keeps_unique_and_differing_delivery_metadata(self):
        source = snapshot()
        prior = dict(display_id='d1', guidance=dict(message='Keep the cups on their marks.',
            evidence_turn_ids=['t0'], confidence='HIGH'), issued_at_ms=2000,
            rendered_at_ms=None, delivery_status='ISSUED', invalidated=False)
        active = dict(prior, rendered_at_ms=2200, delivery_status='RENDER_CONFIRMED',
            displayed_at_ms=2200, automatic=True, state_version=3, delivery_deadline_ms=7000)
        source.update(guidance_history=[prior], active_guidance=active)
        compact = coaching_context(source, compact=True)
        self.assertEqual(compact['active_display_id'], 'd1')
        self.assertNotIn('guidance', compact['active_guidance'])
        rebuilt = dict(compact['guidance_history'][0], **compact['active_guidance'])
        self.assertEqual(rebuilt.pop('display_state'),'ACTIVE')
        self.assertEqual(rebuilt, active)
        source['guidance_history'] = []
        compact = coaching_context(source, compact=True)
        self.assertEqual(dict(display_id=compact['active_display_id'], **compact['active_guidance']), active)

    def test_learning_bounds_and_only_exact_duplicate_support_is_referenced(self):
        source = snapshot()
        source['guidance_history'] = [dict(display_id='d1', guidance=dict(message='Try one change.'))]
        source['learning_history'] = [dict(opportunity_id=f'learning-{index}',
            plan=dict(goal='Hold ten pennies', opportunity='Compare a change', intended_child_action='Choose a test',
                support='Try one change.' if index % 2 == 0 else 'Leave the comparison to the child.',
                evidence_turn_ids=['t0']), display_id='d1' if index != 7 else None,
            reviews=[dict(observation=f'Observation {review}', child_response_turn_ids=['t2']) for review in range(6)],
            _seen_turn_ids=['t0']) for index in range(8)]
        compact = coaching_context(source, compact=True)
        self.assertEqual(len(compact['learning_history']), 6)
        for record in compact['learning_history']:
            self.assertEqual(len(record['reviews']), 4)
            self.assertNotIn('_seen_turn_ids', record)
        exact, distinct, undelivered = compact['learning_history'][0], compact['learning_history'][1], compact['learning_history'][-1]
        self.assertEqual(exact['plan']['support_display_id'], 'd1')
        self.assertNotIn('support', exact['plan'])
        self.assertEqual(distinct['plan']['support'], 'Leave the comparison to the child.')
        self.assertIn('support', undelivered['plan'])

    def test_context_consent_preserves_or_hides_all_historical_sources(self):
        source = snapshot()
        history = dict(family_context=[dict(id='philosophy', basis='PARENT_STATED', text='Leave space to think.')],
            family_context_version=7, context_source_manifest=[dict(source_id='prior', version=2)],
            historical_evidence=[dict(source_id='prior', text='It fell at six.', occurred_at='2025-03-04')])
        source.update(history)
        source['controls']['context_consent_active'] = True
        compact = coaching_context(source, compact=True)
        for key, value in history.items():
            self.assertEqual(compact[key], value)
        for consent in (False, None, 'true', 1):
            source['controls']['context_consent_active'] = consent
            compact = coaching_context(source, compact=True)
            for key in history:
                self.assertEqual(compact[key], None if key == 'family_context_version' else [])

    def test_clock_version_and_control_changes_leave_transcript_prefix_stable(self):
        source = snapshot()
        before = encoded(coaching_context(source, compact=True))
        source['state_version'] += 1
        source['learning_revision'] += 1
        source['now_ms'] += 500
        source['controls']['paused'] = True
        after = encoded(coaching_context(source, compact=True))
        self.assertEqual(before.split(',"state_version":')[0], after.split(',"state_version":')[0])
        compact = coaching_context(source, compact=True)
        keys = list(compact)
        self.assertLess(keys.index('session_evidence'), keys.index('parent_voice'))
        self.assertEqual(keys[-4:], ['state_version', 'learning_revision', 'now_ms', 'controls'])

    def test_appending_turn_preserves_prior_transcript_serialization(self):
        source = snapshot()
        before = encoded(coaching_context(source, compact=True))
        source['session_evidence'].append(dict(source['session_evidence'][-1], turn_id='t3',
            text='This time it held eight.', start_ms=4000, end_ms=4900))
        source['latest_turn'] = source['session_evidence'][-1]
        after = encoded(coaching_context(source, compact=True))
        # Everything through the previous last turn is unchanged. The closing
        # array bracket becomes a comma as the transcript grows.
        prefix = before.split('],"turn_metadata":')[0]
        self.assertTrue(after.startswith(prefix + ','))

    def test_native_confidence_missing_scores_and_gate_reasons_survive(self):
        source = snapshot()
        source['controls']['soniox_native_confidence_trial'] = True
        for score in (.97, .2, None):
            with self.subTest(score=score):
                turn = source['session_evidence'][0]
                turn.update(text='Try again', source='SONIOX_STT_RT_V6', input_kind='ADULT_AUDIO',
                    asr_confidence=None, speaker_confidence=None,
                    word_timings=[dict(text=word, confidence=score) for word in ('Try', 'again')])
                expected = transcript_evidence(turn, soniox_trial=True)
                compact = coaching_context(source, compact=True)
                row = compact['session_evidence'][0]
                self.assertEqual(row['transcription_evidence'], expected)
                self.assertIsNone(row['asr_confidence'])
                self.assertIsNone(row['speaker_confidence'])
                self.assertNotIn('word_timings', row)
        self.assertEqual(expected['reason'], 'NATIVE_CONFIDENCE_MISSING')
        source['controls']['soniox_native_confidence_trial'] = False
        row = coaching_context(source, compact=True)['session_evidence'][0]
        self.assertEqual(row['transcription_evidence']['reason'], 'UNMEASURED_TRANSCRIPT')

    def test_compact_json_is_smaller_without_removing_words(self):
        source = snapshot()
        first = source['session_evidence'][0]
        source['session_evidence'] = [dict(first, turn_id=f't{index}', text=f'Complete authored turn {index}.')
                                      for index in range(36)]
        source['latest_turn'] = source['session_evidence'][-1]
        legacy = coaching_context(source)
        compact = coaching_context(source, compact=True)
        self.assertLess(len(encoded(compact)), len(encoded(legacy)))
        self.assertEqual([row['text'] for row in compact['session_evidence']],
                         [row['text'] for row in legacy['session_evidence']])


if __name__ == '__main__':
    unittest.main()
