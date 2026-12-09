from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from src.human_review import review_package, write_review_html, write_review_markdown


class HumanReviewTests(unittest.TestCase):
    def test_export_preserves_real_null_errors_and_never_fills_human_ratings(self):
        with TemporaryDirectory() as folder:
            source = Path(folder) / 'results.json'
            source.write_text(json.dumps([dict(case='fixture', input_snapshot=dict(state_version=3,
                session_evidence=[dict(turn_id='t',speaker='CHILD',text='</script><img src=x>')]),
                model_output=dict(guidance=None), prediction=dict(decision='SUPPRESS',error='PROVIDER_FAILURE'))]), encoding='utf-8')
            source.with_name('summary.json').write_text(json.dumps(dict(input_kind='AUTHORED_ENGLISH_TEXT',
                completed_model_responses=0,model='FIXTURE_NOT_AI',api_key='must-never-export')),encoding='utf-8')
            package = review_package([source])
            self.assertEqual(package['evaluation_status'], 'NOT_HUMAN_REVIEWED')
            self.assertIsNone(package['rows'][0]['human_review'])
            self.assertEqual(package['rows'][0]['engine_result']['error'], 'PROVIDER_FAILURE')
            output = Path(folder) / 'review.html'
            write_review_html(package, output)
            html = output.read_text(encoding='utf-8')
            self.assertNotIn('</script><img src=x>', html)
            self.assertNotIn('must-never-export', html)
            self.assertIn('connect-src \'none\'', html)
            self.assertIn('\\u003c/script', html)
            # The generated BODY must contain actual text without executing JS.
            self.assertIn('class="static-case" open', html)
            self.assertIn('&lt;/script&gt;&lt;img src=x&gt;', html.split('<script id="review-data"')[0])
            self.assertIn('모델 guidance = null', html.split('<script id="review-data"')[0])
            markdown = Path(folder) / 'review.md'
            write_review_markdown(package, markdown)
            review = markdown.read_text(encoding='utf-8')
            self.assertIn('Case 1 / 1', review)
            self.assertIn('guidance = null (no message)', review)
            self.assertIn('Execution error: PROVIDER_FAILURE', review)
            self.assertNotRegex(review, '[가-힣]')
            with self.assertRaises(ValueError):
                write_review_html(package, output)

    def test_family_or_unclassified_input_is_not_implicitly_exported(self):
        with TemporaryDirectory() as folder:
            source = Path(folder) / 'results.json'
            for kind in ('FAMILY_AUDIO', None):
                source.write_text(json.dumps(dict(input_kind=kind)),encoding='utf-8')
                with self.assertRaises(ValueError):
                    review_package([source])

    def test_continuous_review_uses_original_input_not_future_corrected_phase(self):
        with TemporaryDirectory() as folder:
            source = Path(folder) / 'results.json'
            source.write_text(json.dumps(dict(input_kind='AUTHORED_ENGLISH_TEXT',
                model_outputs=[dict(input_snapshot=dict(state_version=1,
                    session_evidence=[dict(text='Original words')]),model_output=dict(guidance=None))],
                phases=[dict(snapshot=dict(session_evidence=[dict(text='Future correction')]),
                    decisions=[dict(used_candidate_state_version=1, decision='WAIT')])])),encoding='utf-8')
            row = review_package([source])['rows'][0]
            self.assertEqual(row['conversation'][0]['text'], 'Original words')
            self.assertEqual(row['engine_result']['decision'], 'WAIT')
