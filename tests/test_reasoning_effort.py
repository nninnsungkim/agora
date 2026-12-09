"""Per-request compute settings retain one shared budget; no real requests."""
import io
import json
import unittest
from unittest.mock import patch
from src.ede.reasoner import OpenAIReasoner, ProviderError


class EffortTests(unittest.TestCase):
    def test_small_check_does_not_change_generation_effort_or_budget(self):
        bodies=[]
        def network(request,**kwargs):
            bodies.append(json.loads(request.data))
            return io.BytesIO(json.dumps({'status':'completed','output':[
                {'content':[{'type':'output_text','text':'{}'}]}]}).encode())
        with patch.dict('os.environ',{'OPENAI_API_KEY':'fixture-not-a-key'},clear=True), \
             patch('src.ede.reasoner.urlopen',side_effect=network):
            provider=OpenAIReasoner(allow_paid_api=True,model='fixture',reasoning_effort='medium',max_calls=3)
            options=dict(prompt='Fixture',output_schema={},max_output_tokens=100)
            provider.request({'state_version':1},**options)
            provider.request({'state_version':2},**options,task='RELEVANCE_CHECK',reasoning_effort='low')
            provider.request({'state_version':2},**options)
            with self.assertRaisesRegex(ProviderError,'CALL_BUDGET_EXHAUSTED'):
                provider.request({'state_version':3},**options)
        self.assertEqual([b['reasoning']['effort'] for b in bodies],['medium','low','medium'])
        self.assertEqual([t['reasoning_effort'] for t in provider.telemetry],['medium','low','medium'])
        self.assertEqual(provider.reasoning_effort,'medium')
        self.assertEqual(provider.calls,3)

    def test_invalid_effort_rejected_before_dispatch_or_budget_use(self):
        with patch.dict('os.environ',{'OPENAI_API_KEY':'fixture-not-a-key'},clear=True), \
             patch('src.ede.reasoner.urlopen') as network:
            provider=OpenAIReasoner(allow_paid_api=True,model='fixture')
            with self.assertRaises(ValueError):
                provider.request({'state_version':1},prompt='Fixture',output_schema={},
                    max_output_tokens=100,reasoning_effort='unsupported')
            self.assertEqual(provider.calls,0)
            network.assert_not_called()


if __name__=='__main__':unittest.main()
