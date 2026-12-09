import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

from evaluations.coaching_loop.answer_consequence_candidate import wrap_provider
from src.ede.guided_reasoner import PACED_GUIDED_SCHEMA, PLANNED_STACK_GUIDED_SCHEMA


class AnswerConsequenceTests(unittest.TestCase):
    def test_one_private_plan_preserves_the_stack_contract_and_prompt(self):
        for plan in (None, {'family_question': 'What would settle the disagreement?',
                            'what_an_answer_settles': 'Which comparison would distinguish the accounts.'}):
            with self.subTest(plan=plan):
                original = deepcopy(PLANNED_STACK_GUIDED_SCHEMA)
                response = {'guidance': None, 'context_update': None, 'learning_update': None,
                            'inquiry_progress': plan}
                send = Mock(return_value=response)
                provider = SimpleNamespace(request=send)
                packet = {'session_evidence': []}
                options = dict(task='COACHING', prompt='existing prompt', max_output_tokens=2000)
                wrap_provider(provider)
                out = provider.request(packet, output_schema=PLANNED_STACK_GUIDED_SCHEMA, **options)
                self.assertEqual(send.call_count, 1)
                args, kwargs = send.call_args
                self.assertIs(args[0], packet)
                schema = deepcopy(kwargs.pop('output_schema'))
                self.assertEqual(kwargs, options)
                self.assertEqual(PLANNED_STACK_GUIDED_SCHEMA, original)
                keys = list(schema['properties'])
                self.assertEqual(keys.index('inquiry_progress') + 1, keys.index('context_update'))
                scratch = schema['properties'].pop('inquiry_progress')
                self.assertIn('null', scratch['type'])
                self.assertEqual(scratch['required'], ['family_question', 'what_an_answer_settles'])
                schema['required'].remove('inquiry_progress')
                self.assertEqual(schema, original)
                self.assertEqual(out, {'guidance': None, 'context_update': None, 'learning_update': None})
                self.assertIn('inquiry_progress', response)

    def test_other_requests_keep_their_original_schema(self):
        send = Mock(return_value={'state_version': 8})
        provider = SimpleNamespace(request=send)
        wrap_provider(provider)
        for task, schema in (('COACHING', PACED_GUIDED_SCHEMA), ('DISCUSSION_SCOPE', PLANNED_STACK_GUIDED_SCHEMA),
                             ('SPEAKER_ATTRIBUTION', PLANNED_STACK_GUIDED_SCHEMA)):
            with self.subTest(task=task):
                self.assertIs(provider.request({}, task=task, output_schema=schema), send.return_value)
                send.assert_called_with({}, task=task, output_schema=schema)
