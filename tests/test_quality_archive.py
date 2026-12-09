"""과거 실제 응답의 미평가·사람 의견·자료 분할을 구분한다. API 없음."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from evaluations.coaching_loop.quality_archive import build_package, quality_summary, write_package


def record(rid, split='development', kind='AUTHORED_WITH_PUBLIC_OPENING', *, error=False):
    return dict(id=rid,conversation_id='conversation-'+rid,split=split,evidence_kind=kind,
        input_snapshot=dict(state_version=3,active_topic='First seeds',
            session_evidence=[dict(turn_id='c1',speaker='CHILD',text='Maybe a bird moved it.')]),
        model_output=None if error else dict(guidance=dict(message='Compare what moved with what stayed.',
            evidence_turn_ids=['c1'],confidence='HIGH')),
        engine_result=dict(decision='SUPPRESS' if error else 'SHOW',error='PROVIDER_STREAM_ERROR' if error else None),
        recorded_model='ARCHIVED_REAL_MODEL',provenance=dict(input_path='past/input.json',
            output_path='past/output.json',input_sha256='a'*64,output_sha256='b'*64))


def human_export(package, selected):
    exported=deepcopy(package)
    exported.update(evaluation_status='HUMAN_REVIEW_EXPORT',reviewer='Casey',reviewer_role='PARENT')
    for row in exported['rows']:
        if row['row_id'] in selected:
            row['human_review']=dict(status='HUMAN_REVIEWED',reviewer='Casey',reviewer_role='PARENT',
                reviewed_at='2026-11-22T12:00:00Z',answers=dict(intervention='SHOW',value='YES',
                    evidence='YES',repetition='NO',attention='UNSURE'),comment='New distinction.')
    exported['reviewed_count']=len(selected)
    return exported


class QualityArchiveTests(unittest.TestCase):
    def test_package_and_ratings_cannot_both_change_while_reusing_old_hash(self):
        package=build_package([record('dev')],'run','registry')
        ratings=human_export(package,{'dev'})
        package['rows'][0]['conversation'][0]['text']='Changed evidence.'
        ratings['rows'][0]['conversation'][0]['text']='Changed evidence.'
        result=quality_summary(package,ratings)
        self.assertEqual(result['status'],'INVALID_REVIEW')
        self.assertIn('QUALITY_PACKAGE_HASH_MISMATCH',result['errors'])
        self.assertEqual(result['all_records']['completed_human_reviews'],0)

    def package(self):
        return build_package([record('dev'),record('held','validation','PUBLIC_LICENSED_TRANSCRIPT')],
                             'quality-test','c'*64)

    def test_new_package_never_prefills_quality_or_claims_current_performance(self):
        package=self.package()
        summary=quality_summary(package)
        self.assertEqual(summary['status'],'NOT_REVIEWED')
        self.assertTrue(all(row['human_review'] is None for row in package['rows']))
        self.assertIsNone(summary['aggregate_quality_score'])
        self.assertEqual(summary['current_model_performance'],'NOT_MEASURED')
        self.assertEqual(summary['not_measured']['later_glance_usefulness'],'NOT_MEASURED')
        self.assertIsNone(summary['all_records']['dimensions']['value']['yes_rate'])
        self.assertEqual(summary['by_split']['development']['total_records'],1)
        self.assertEqual(summary['by_evidence_kind']['PUBLIC_LICENSED_TRANSCRIPT']['total_records'],1)

    def test_existing_ui_export_is_partially_reviewed_and_grouped_separately(self):
        package=self.package()
        summary=quality_summary(package,human_export(package,{'dev'}))
        self.assertEqual(summary['status'],'PARTIALLY_REVIEWED')
        self.assertEqual(summary['by_split']['development']['dimensions']['value']['yes_rate'],1)
        self.assertIsNone(summary['by_split']['validation']['dimensions']['value']['yes_rate'])
        self.assertEqual(summary['all_records']['missing_review_ids'],['held'])
        self.assertEqual(summary['all_records']['dimensions']['repetition']['yes_rate'],0)
        self.assertEqual(summary['all_records']['dimensions']['attention']['counts']['UNSURE'],1)

    def test_valid_empty_export_is_not_mistaken_for_a_failed_or_completed_review(self):
        package=self.package()
        summary=quality_summary(package,human_export(package,set()))
        self.assertEqual(summary['status'],'NO_COMPLETED_REVIEWS')
        self.assertEqual(summary['all_records']['completed_human_reviews'],0)
        self.assertIsNone(summary['all_records']['dimensions']['value']['yes_rate'])

    def test_errors_are_not_automatically_counted_as_shallow_or_successful(self):
        package=build_package([record('outage',error=True)],'run','c'*64)
        summary=quality_summary(package,human_export(package,{'outage'}))
        self.assertEqual(summary['status'],'REVIEWED')
        self.assertEqual(summary['all_records']['completed_human_reviews'],1)
        self.assertEqual(summary['all_records']['assessable_reviewed_records'],0)
        self.assertEqual(summary['all_records']['excluded_error_or_missing_response_reviews'],1)
        self.assertIsNone(summary['all_records']['dimensions']['value']['yes_rate'])

    def test_tampered_or_wrong_run_review_is_rejected_without_partial_scoring(self):
        package=self.package()
        for change in ('run','registry','source','row','duplicate','unknown','count','role','answer','rubric'):
            with self.subTest(change=change):
                review=human_export(package,{'dev'})
                if change=='run':review['run_id']='another-run'
                elif change=='registry':review['registry_sha256']='another-registry'
                elif change=='source':review['sources'][0]['sha256']='changed'
                elif change=='row':review['rows'][0]['conversation'][0]['text']='Later invented words.'
                elif change=='duplicate':review['rows'].append(deepcopy(review['rows'][0]))
                elif change=='unknown':review['rows'][0]['row_id']='unknown'
                elif change=='count':review['reviewed_count']=2
                elif change=='role':review['rows'][0]['human_review']['reviewer_role']='AI_AGENT'
                elif change=='answer':review['rows'][0]['human_review']['answers']['value']='EXCELLENT'
                else:review['rubric']['value']='Longer is better.'
                summary=quality_summary(package,review)
                self.assertEqual(summary['status'],'INVALID_REVIEW')
                self.assertEqual(summary['all_records']['completed_human_reviews'],0)
                self.assertIsNone(summary['all_records']['dimensions']['value']['yes_rate'])

    def test_same_conversation_cannot_leak_between_splits(self):
        a,b=record('a'),record('b','validation')
        b['conversation_id']=a['conversation_id']
        with self.assertRaisesRegex(ValueError,'span development and validation'):
            build_package([a,b],'run','c'*64)

    def test_existing_review_renderer_contains_actual_text_and_safe_unrated_controls(self):
        a=record('dev')
        a['input_snapshot']['session_evidence'][0]['text']='</script><img src=x>'
        package=build_package([a],'run','c'*64)
        with TemporaryDirectory() as folder:
            paths=write_package(package,folder)
            html=Path(paths['html']).read_text(encoding='utf-8')
            markdown=Path(paths['markdown']).read_text(encoding='utf-8')
            self.assertIn('Compare what moved with what stayed.',html)
            self.assertIn('&lt;/script&gt;&lt;img src=x&gt;',html)
            self.assertNotIn('</script><img src=x>',html)
            self.assertIn('connect-src \'none\'',html)
            self.assertIn('새 구분·지식·반례·탐구 방법',html)
            self.assertIn('현재 모델의 새 성능 시험 아님',html)
            self.assertIn('별도 측정되지 않는다',html)
            self.assertIn('## What the five ratings measure',markdown)
            self.assertNotRegex(markdown,'[가-힣]')
            with self.assertRaises(ValueError):write_package(package,folder)


if __name__=='__main__':
    unittest.main()
