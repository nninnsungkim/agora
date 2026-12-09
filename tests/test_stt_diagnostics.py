"""Metric integrity fixtures, not model-performance examples."""
import unittest
from src.stt_diagnostics import matched_word_speakers,streaming_latency


class STTDiagnosticTests(unittest.TestCase):
    def reference(self):
        return [dict(text='one',start_ms=0,end_ms=100,speaker_id='A'),
                dict(text='two',start_ms=500,end_ms=600,speaker_id='B')]

    def test_speaker_numbers_are_arbitrary_and_matching_is_one_to_one(self):
        hyp=[dict(text='one',start=0,end=.1,speaker=9),dict(text='two',start=.5,end=.6,speaker=3)]
        self.assertEqual(matched_word_speakers(self.reference(),hyp)['mapped_agreement'],1)
        hyp[1]['speaker']=9
        self.assertEqual(matched_word_speakers(self.reference(),hyp)['mapped_agreement'],.5)

    def test_unmatched_or_mistimed_words_cannot_inflate_coverage(self):
        hyp=[dict(text='one',start=0,end=.1,speaker=0),dict(text='two',start=10,end=10.1,speaker=1)]
        result=matched_word_speakers(self.reference(),hyp)
        self.assertEqual(result['matched_coverage'],.5)
        self.assertEqual(result['matched_words'],1)
        self.assertEqual(result['official_der'],'NOT_MEASURED')

    def test_stream_latency_keeps_partial_and_final_metrics_distinct(self):
        def row(final,speech,delay):
            return dict(received_ms=1000,provider_word_end_to_receipt_ms=delay,
                event=dict(type='transcript.partial',text='words',is_final=final,speech_final=speech))
        result=streaming_latency([row(False,False,1),row(True,False,200),row(True,True,350)])
        self.assertEqual(result['utterance_finals']['median_ms'],350)
        self.assertEqual(result['chunk_finals']['median_ms'],200)
