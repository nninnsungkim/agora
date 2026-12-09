"""The experiment changes generation only, preserving prompts and accounting."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from evaluations.coaching_loop.model_comparison import BASELINE, CHALLENGER, GenerationChoice, SettledCapture, build_review
from evaluations.coaching_loop.review_evidence import JournalProvider
from src.ede.reasoner import ProviderError


class Provider:
    def __init__(self,model):self.model=model;self.calls=0;self.telemetry=[];self.received=[]
    def request(self,value,**options):
        self.calls+=1;self.received.append((deepcopy(value),deepcopy(options)))
        self.telemetry.append(dict(requested_model=self.model,task=options['task']))
        return {'authored':self.model}


class ModelComparisonTests(unittest.TestCase):
    def test_only_generation_model_changes_and_checks_stay_on_baseline(self):
        providers={m:Provider(m) for m in (BASELINE,CHALLENGER)}
        choice=GenerationChoice(providers)
        value={'state_version':5,'words':'Unchanged fictional text'}
        options=dict(prompt='Unchanged prompt',output_schema={'same':'schema'},max_output_tokens=2000,
            reasoning_effort='low',task='COACHING')
        choice.request(value,**options)
        choice.generation_model=CHALLENGER
        choice.request(value,**options)
        choice.request(value,**{**options,'task':'RELEVANCE_CHECK'})
        self.assertEqual(providers[BASELINE].received[0],providers[CHALLENGER].received[0])
        self.assertEqual([r['requested_model'] for r in choice.telemetry],[BASELINE,CHALLENGER,BASELINE])
        self.assertEqual(choice.calls,3)
        with self.assertRaises(ValueError):choice.request(value,task='NUDGE_REVIEW')
        self.assertEqual(choice.calls,3)

    def test_one_shared_budget_applies_across_models_and_runs(self):
        choice=GenerationChoice({m:Provider(m) for m in (BASELINE,CHALLENGER)})
        audit={'request_log':[],'runs':[]}
        journal=JournalProvider(choice,audit,lambda:None,16)
        journal.context={'case_id':'fixture','artifact_folder':'fixture'}
        capture=SettledCapture(journal,audit,lambda:None,4);capture.clock=lambda:1
        for i in range(4):
            capture.run={'requests':[]}
            choice.generation_model=BASELINE if i%2==0 else CHALLENGER
            for _ in range(4):capture.request({},task='COACHING')
            with self.assertRaises(ProviderError):capture.request({},task='COACHING')
            self.assertTrue(capture.idle.is_set())
        capture.run={'requests':[]}
        with self.assertRaises(ProviderError):capture.request({},task='RELEVANCE_CHECK')
        self.assertEqual(choice.calls,16)
        self.assertEqual(len(audit['request_log']),16)
        self.assertTrue(capture.idle.is_set())

    def test_review_labels_models_without_inventing_missing_runs_or_ratings(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)
            protocol={'id':'fixture','cases':[{'id':'bridge','topic':'Fixture bridge','prior_turns':[]}]}
            audit={'runs':[],'mode':'AUTHORED_FIXTURE','requests':0,'paid_calls':0}
            (path/'protocol.json').write_text(json.dumps(protocol),encoding='utf8')
            (path/'audit.json').write_text(json.dumps(audit),encoding='utf8')
            page=build_review(path).read_text(encoding='utf8')
            self.assertIn('Astra generation',page)
            self.assertIn('Terra generation',page)
            self.assertIn('Two fictional conversations',page)
            self.assertNotIn('Four fictional conversations',page)
            self.assertIn('Nothing is pre-rated',page)


if __name__=='__main__':unittest.main()
