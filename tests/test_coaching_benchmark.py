"""No provider calls: split leakage, archive fidelity and separate score lanes."""
from copy import deepcopy
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evaluations.coaching_loop.benchmark import (
    REGISTRY, NetworkFence, digest, file_path, read, replay_feedback, run, runtime_hashes,
    validate_experiment,validate_registry)
from tests.archive_fixtures import requires_archive


class BenchmarkBoundaryTests(unittest.TestCase):
    def test_network_fence_blocks_before_transport(self):
        with NetworkFence() as guard:
            with self.assertRaisesRegex(RuntimeError,'NETWORK_DISABLED'):
                socket.create_connection(('example.com',443))
        self.assertEqual(len(guard.attempts),1)

    def test_no_overwrite_of_archive_review_or_report(self):
        with TemporaryDirectory() as folder:
            out = Path(folder)
            (out / 'result.json').write_text('{}', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'NO_OVERWRITE'):
                run(out)


@requires_archive('evaluations/coaching_loop/development_sources/black-box-parent-daughter.json')
class CoachingBenchmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=TemporaryDirectory()
        cls.out=Path(cls.temp.name)/'offline'
        cls.result=run(cls.out)

    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()

    def test_saved_real_outputs_pass_without_new_generation_or_quality_grade(self):
        r=self.result
        self.assertEqual(r['stability']['status'],'PASS')
        self.assertEqual(r['stability']['archived_response_count'],28)
        self.assertEqual(r['new_model_outputs'],0)
        self.assertEqual(r['new_paid_calls'],0)
        self.assertEqual(r['network_attempts'],0)
        self.assertTrue(r['protected_runtime_unchanged'])
        self.assertEqual(r['coaching_quality']['status'],'NOT_REVIEWED')
        self.assertFalse(r['current_model_quality_measured'])
        package=read(self.out/'quality-package.json')
        self.assertTrue(all(row['human_review'] is None for row in package['rows']))

    def test_derived_cases_are_development_and_validation_stays_reserved(self):
        r=read(REGISTRY)
        self.assertEqual({row['conversation_id'] for row in r['feedback_archive']+r['followup_archive']},
                         {'tree-origins-parent-child'})
        self.assertEqual(self.result['dataset']['validation_conversations'],2)
        self.assertEqual(self.result['dataset']['validation_status'],'RESERVED_NOT_RUN')
        self.assertTrue(all(row['split']=='development' for row in read(self.out/'quality-package.json')['rows']))

    def test_shared_student_family_or_content_cannot_cross_splits(self):
        original=read(REGISTRY)
        reserve=read(file_path(original['validation_reserve']))
        for key in reserve['conversations'][0]['leakage_keys']:
            modified=deepcopy(original)
            modified['development_conversations'][0]['leakage_keys'].append(key)
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,'CROSS_SPLIT'):
                validate_registry(modified)

    def test_source_mutation_is_not_silently_accepted(self):
        r=read(REGISTRY)
        r['sources'][0]['sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'ARCHIVE_HASH_CHANGED'):validate_registry(r)
        with self.assertRaisesRegex(ValueError,'OUTSIDE_PROJECT'):file_path('../outside.json')

    def test_losing_a_real_stored_observation_fails_even_if_guidance_is_unchanged(self):
        from src.ede.learning import commit_learning_update
        def lose_only_later_review(state,update,*args,**kwargs):
            if (update or {}).get('review'):
                return None
            return commit_learning_update(state,update,*args,**kwargs)
        spec=read(REGISTRY)['feedback_archive'][0]
        with patch('src.ede.learning.commit_learning_update',side_effect=lose_only_later_review):
            row,_=replay_feedback(spec)
        self.assertEqual(row['status'],'FAIL')
        self.assertFalse(row['checks']['stored_reviews_match_recorded'])

    def plan(self):
        config={k:'unchanged' for k in ('model','prompt','context','output_contract','scheduler','retrieval')}
        candidate={**config,'context':'relevant-original-plus-compiled'}
        hashes=runtime_hashes()
        return dict(schema_version='coaching.experiment.v1',dataset_sha256=digest(read(REGISTRY)),hypothesis='Relevant context adds a useful distinction.',
            primary_metric='Human-reviewed new contribution',success_criteria='More useful, no grounding regressions.',
            conversation_ids=['tree-origins-parent-child'],split='development',design='single_factor',
            baseline=config,candidate=candidate,changed_factors=['context'],
            protected_runtime={p:hashes[str(Path(p))] for p in ('src/soniox_live.py','src/ede/governor.py')})

    def test_later_comparison_declares_one_factor_without_authorizing_cost(self):
        r=validate_experiment(self.plan(),read(REGISTRY))
        self.assertEqual(r['status'],'PLAN_VALID_NOT_EXECUTED')
        self.assertFalse(r['paid_execution_authorized'])
        p=self.plan();p['candidate']['model']='different'
        p['changed_factors'].append('model')
        with self.assertRaisesRegex(ValueError,'MULTIPLE_FACTORS'):validate_experiment(p,read(REGISTRY))
        p['design']='system_comparison'
        self.assertIn('no isolated-factor',validate_experiment(p,read(REGISTRY))['attribution'])

    def test_validation_cannot_be_relabeled_development_for_a_comparison(self):
        p=self.plan();p['split']='validation'
        with self.assertRaisesRegex(ValueError,'SPLIT_MISMATCH'):validate_experiment(p,read(REGISTRY))


if __name__=='__main__':unittest.main()
