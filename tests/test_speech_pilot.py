"""Synthetic protocol/measurement checks, not speech-model accuracy evidence."""
import unittest
from unittest.mock import patch

from evaluations.speech_pilot.run import soniox_words, metrics, PublicPilotXAI, Budget, comparable_text
from src.xai_speech import XAIStreamingSpeech, PUBLIC_AUDIO


class SpeechPilotTests(unittest.TestCase):
    def test_common_scoring_keeps_negation_repetition_and_acknowledgement(self):
        self.assertEqual(comparable_text("Um, I can't—I can't. Uh-huh. 1 step."),
                         "i can't i can't uh huh one step")
    def test_subword_assembly_preserves_correction_and_speaker_boundary(self):
        source = [dict(text=t, speaker=s, start_ms=a, end_ms=b, received_ms=r)
                  for t,s,a,b,r in [('It', '1', 0,100,500), (' can', '1',100,200,500),
                                   ("'t", '1',200,300,600), ('—', '1',300,300,600),
                                   ('can', '2',400,500,900), (' fall.', '2',500,800,1000)]]
        text, words = soniox_words(source)
        self.assertEqual(text, "It can't—can fall.")
        self.assertEqual([w['text'] for w in words], ['It', "can't", 'can', 'fall'])
        self.assertEqual([w['speaker'] for w in words], ['1', '1', '2', '2'])
        self.assertEqual(words[1]['final_received_ms'],600)

    def test_conflicting_subword_speakers_are_not_fabricated(self):
        _, words = soniox_words([dict(text=t,speaker=s,start_ms=0,end_ms=100,received_ms=200)
                                for t,s in [('un','1'),('usual','2')]])
        self.assertIsNone(words[0]['speaker'])

    def test_repeated_xai_final_packets_do_not_inflate_latency_sample(self):
        word = dict(text='hello',start=0,end=.4,speaker=1)
        events = [dict(received_ms=900,event=dict(type='transcript.partial',is_final=True,text='hello',words=[word])),
                  dict(received_ms=1200,event=dict(type='transcript.done',text='hello',words=[word]))]
        row = metrics(dict(reference='hello',reference_kind='TEST'),dict(text='hello',words=[word]),events,'xai')
        self.assertEqual(row['final_word_delay']['count'],1)
        self.assertEqual(row['final_word_delay']['median_ms'],500)

    def test_public_child_scope_does_not_enable_private_family_input(self):
        fixture=dict(input_kind='PUBLIC_LICENSED_CHILD_AUDIO',license='CC-BY-4.0')
        adapter = PublicPilotXAI(fixture, 'test-only')
        adapter._scope('PUBLIC_LICENSED_CHILD_AUDIO')
        for kind in ('FAMILY_AUDIO', 'CHILD_AUDIO', PUBLIC_AUDIO):
            with self.assertRaises(ValueError): adapter._scope(kind)
        original=XAIStreamingSpeech(allow_paid_api=True,allow_public_audio_upload=True,key='test-only')
        with self.assertRaises(ValueError): original._scope('PUBLIC_LICENSED_CHILD_AUDIO')
        self.assertEqual(adapter.filler_words,'false')
        self.assertEqual(original.filler_words,'true')

    def test_failed_attempts_still_exhaust_pilot_budget(self):
        with patch.object(Budget, '__init__', lambda self: None):
            budget=Budget()
        budget.rows=[dict(status='FAILED',reserved_usd='0.10') for _ in range(10)]
        with self.assertRaises(ValueError): budget.reserve('soniox',dict(id='test',duration=1))


if __name__ == '__main__': unittest.main()
