"""Archived prefix controls must not silently change the comparison evidence."""
from copy import deepcopy
import unittest

from evaluations.coaching_loop.story_generation import replay_response


class StoryGenerationHarnessTests(unittest.TestCase):
    def packets(self):
        guidance = dict(message='An actual archived message.', evidence_turn_ids=['t1'], confidence='HIGH')
        before = dict(state_version=3, session_evidence=[dict(turn_id='t1', speaker_id='child',
            speaker='CHILD', text='That is what I said.')],
            guidance_history=[dict(display_id='old-card', guidance=guidance)])
        after = deepcopy(before)
        after['state_version'] = 8
        after['guidance_history'][0]['display_id'] = 'new-card'
        output = dict(state_version=3, guidance=guidance, retire_display_id='old-card', learning_update=None)
        return dict(input=before, output=output), after

    def test_rebinds_identifiers_without_rewriting_archived_words_or_input(self):
        archived, current = self.packets()
        original = deepcopy(archived)
        result = replay_response(archived, current)
        self.assertEqual(result['state_version'], 8)
        self.assertEqual(result['retire_display_id'], 'new-card')
        self.assertEqual(result['guidance'], archived['output']['guidance'])
        self.assertEqual(archived, original)

    def test_mismatched_speech_or_speaker_aborts_prefix(self):
        for field, value in [('text', 'Different evidence.'), ('speaker_id', 'sibling'), ('speaker', 'PARENT')]:
            with self.subTest(field=field):
                archived, current = self.packets()
                current['session_evidence'][0][field] = value
                with self.assertRaisesRegex(ValueError, 'ARCHIVED_PREFIX_CONTEXT_MISMATCH'):
                    replay_response(archived, current)

    def test_changed_card_history_or_learning_review_is_not_silently_replayed(self):
        archived, current = self.packets()
        current['guidance_history'][0]['guidance']['message'] = 'A different previous card.'
        with self.assertRaisesRegex(ValueError, 'ARCHIVED_PREFIX_GUIDANCE_MISMATCH'):
            replay_response(archived, current)
        archived, current = self.packets()
        archived['output']['learning_update'] = dict(review={'observation': 'Old learning claim.'})
        with self.assertRaisesRegex(ValueError, 'ARCHIVED_REVIEW_REPLAY_NOT_SUPPORTED'):
            replay_response(archived, current)


if __name__ == '__main__':
    unittest.main()
