"""측정 도구 검사이며 음성 모델·코칭 성능 검사가 아니다."""
import unittest
from src.voice_benchmark import tokens,word_errors,word_error_alignment,reference_turns,completed_before,reference_support,indexed_before


class VoiceBenchmarkTests(unittest.TestCase):
    def test_auditable_alignment_reconstructs_both_inputs_and_matches_error_counts(self):
        for reference,hypothesis in (("I don't know",'I know'),('a b','x y z'),('um I I agree','I agree'),('','word')):
            alignment=word_error_alignment(reference,hypothesis)
            self.assertEqual([e['reference'] for e in alignment if e['reference'] is not None],tokens(reference))
            self.assertEqual([e['hypothesis'] for e in alignment if e['hypothesis'] is not None],tokens(hypothesis))
            scores=word_errors(reference,hypothesis)
            for operation,key in [('substitution','substitutions'),('deletion','deletions'),('insertion','insertions')]:
                self.assertEqual(sum(e['operation']==operation for e in alignment),scores[key])

    def test_word_errors_cover_substitution_deletion_and_insertion(self):
        self.assertEqual(word_errors('one two three','one seven three')['substitutions'],1)
        self.assertEqual(word_errors('one two three','one three')['deletions'],1)
        self.assertEqual(word_errors('one three','one two three')['insertions'],1)
        self.assertEqual(word_errors('a b','x y z')['errors'],3)
        self.assertGreater(word_errors('a','x y z')['wer'],1)
        self.assertIsNone(word_errors('','words')['wer'])

    def test_normalization_preserves_negation_and_disfluency(self):
        self.assertEqual(tokens('T_V_ — I don’t, um, know.'),['tv','i',"don't",'um','know'])
        self.assertEqual(word_errors("I don't know",'I know')['deletions'],1)

    def test_overlapping_reference_turns_remain_distinct_and_future_is_excluded(self):
        words=[dict(speaker_id='A',text='A first',start_ms=0,end_ms=500),
               dict(speaker_id='B',text='overlap',start_ms=200,end_ms=400),
               dict(speaker_id='A',text='A end',start_ms=550,end_ms=1000)]
        turns=reference_turns(words)
        self.assertEqual(len(turns),2)
        self.assertEqual([r['speaker_id'] for r in completed_before(turns,500)],['B'])
        support=reference_support(words,0,1000)
        self.assertEqual(support['speaker_word_counts'],dict(A=2,B=1))
        self.assertEqual(support['dominant_speaker'],'A')
        delayed=[dict(end_ms=400,final_available_audio_ms=800)]
        self.assertEqual(completed_before(delayed,500),[])
        first=indexed_before(turns,500);later=indexed_before(turns,1000)
        self.assertEqual(first[0][0],1)  # Earlier A is still speaking; B keeps its canonical ID.
        self.assertEqual(later[1][0],1)
