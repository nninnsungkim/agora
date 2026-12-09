"""The reading rail can show only the source that supports its content."""
import json
from unittest import TestCase
from unittest.mock import patch

from src.ede.web_search import OpenAIWebSearch
from src.plan_background import plan_facts


class PlanReadingTests(TestCase):
    def test_source_and_language_follow_the_plan(self):
        def reading(title, language='en'):
            return plan_facts({'title':title}, language)
        self.assertEqual(reading('Moon phases?')[0]['publisher'], 'NASA')
        self.assertEqual(reading('달의 모양', 'ko')[0]['title'], '달의 모양이 달라 보이는 까닭')
        self.assertEqual(reading('Lunar eclipses')[0]['id'], 'lunar-eclipses')
        self.assertEqual(reading('A longer route across the Moon'), [])
        self.assertEqual(reading('두 달 동안 쓸 용돈', 'ko'), [])
        self.assertFalse(plan_facts({'source':{'url':'https://example.edu/book'}, 'source_fact':'An invented claim.'}))

    def test_korean_lookup_keeps_the_public_question_separate_from_answer_language(self):
        with patch.dict('os.environ', {'OPENAI_API_KEY':'fixture'}):
            search = OpenAIWebSearch(allow_paid_api=True)
        with patch('src.ede.web_search.urlopen') as transport:
            transport.return_value.__enter__.return_value.read.return_value = b'{"status":"completed","output":[]}'
            search.search_localized('How does ice float?', 'ko')
        body = json.loads(transport.call_args.args[0].data)
        self.assertEqual(body['input'], 'How does ice float?')
        self.assertIn('Korean', body['instructions'])
        self.assertEqual(body['max_tool_calls'], 1)
