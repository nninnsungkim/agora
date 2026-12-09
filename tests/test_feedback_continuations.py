"""Continuing-replay inputs and saved-state restoration; no API requests."""
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from evaluations.coaching_loop.feedback_audit import seed, read
from evaluations.coaching_loop.feedback_cases import CASES as INITIAL_CASES
from evaluations.coaching_loop.feedback_continuations import CASES, CHECKPOINTS
from src.ede.context import coaching_request_context
from tests.archive_fixtures import requires_archive


requires_source_conversation = requires_archive('reports/session-preparation-20261121/preview-cases/tree-origins-parent-child.json')


class FeedbackContinuationInputTests(unittest.TestCase):
    def restore(self, spec):
        case = next(c for c in INITIAL_CASES if c['id']==spec['id'])
        engine = seed(case)
        self.addCleanup(engine.close)
        prefix = f"{spec['id']}-{spec['saved_repetition']}"
        base = Path('reports/feedback-loop-20261121')
        candidate = read(base/(prefix+'-candidate.json'))
        decision = read(base/(prefix+'-decision.json'))
        result = engine.commit(deepcopy(candidate), decision['decided_at_ms'])
        self.assertEqual(result['decision'], decision['decision'])
        self.assertIsNone(result['error'])
        self.assertIsNone((candidate['reasoning'].get('learning_update') or {}).get('review'))
        return engine, decision

    @requires_source_conversation
    def test_exact_two_saved_omissions_restore_without_network(self):
        self.assertEqual({(s['id'],s['saved_repetition']) for s in CASES},
            {('independent-child-idea',2),('use-without-demonstrated-understanding',1)})
        with patch('src.ede.reasoner.urlopen') as network:
            for spec in CASES:
                engine, _ = self.restore(spec)
                target = engine.state.learning_history[0]
                self.assertEqual(target['opportunity_id'],'feedback-case_learning_1')
                self.assertEqual(target['reviews'],[])
            network.assert_not_called()

    @requires_source_conversation
    def test_continuations_start_after_the_archived_decision_and_stay_sequential(self):
        for spec in CASES:
            _, decision = self.restore(spec)
            previous = decision['decided_at_ms']
            ids = set()
            for tid,role,start,end,text in spec['turns']:
                self.assertNotIn(tid,ids)
                ids.add(tid)
                self.assertIn(role,('PARENT','CHILD'))
                self.assertGreater(start,previous)
                self.assertGreater(end,start)
                self.assertTrue(text.strip())
                previous=end

    def test_four_checkpoints_follow_completed_child_speech_and_more_speech_follows(self):
        for spec in CASES:
            for at in CHECKPOINTS:
                prior=[t for t in spec['turns'] if t[3]<=at]
                self.assertEqual(prior[-1][1],'CHILD')
                self.assertEqual(prior[-1][3],at)
                self.assertTrue(any(t[2]>at for t in spec['turns']))

    @requires_source_conversation
    def test_original_uncertainty_and_independent_idea_are_not_rewritten(self):
        for spec in CASES:
            engine,_=self.restore(spec)
            original=next(c for c in INITIAL_CASES if c['id']==spec['id'])
            for tid,role,start,end,text in original['followup']:
                actual=engine.state.turns[tid]
                self.assertEqual((actual['speaker'],actual['start_ms'],actual['end_ms'],actual['text']),
                                 (role,start,end,text))

    @requires_source_conversation
    def test_initial_packet_keeps_target_and_old_child_turn_without_future_words(self):
        for spec in CASES:
            engine,_=self.restore(spec)
            packet=coaching_request_context(engine.state.snapshot(32000),compact=True)
            self.assertTrue(any(r['opportunity_id']=='feedback-case_learning_1'
                                for r in packet['learning_history']))
            self.assertIn('c1',{t['turn_id'] for t in packet['session_evidence']})
            self.assertNotIn('c2',{t['turn_id'] for t in packet['session_evidence']})
            self.assertNotIn('saved_repetition',packet)


if __name__=='__main__': unittest.main()
