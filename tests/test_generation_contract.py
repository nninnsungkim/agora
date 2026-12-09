"""One generation with existing v1.5 fields; these are not quality scores."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from src.ede.contracts import ATTENTIVE_GUIDANCE_SCHEMA, empty_attentive_guidance, validate
from src.ede.guided_reasoner import ATTENTIVE_GUIDED_SCHEMA, DURABLE_GUIDED_SCHEMA, GuidedReasoner, ATTRIBUTION
from src.ede.contracts import obj, arr
from tests import test_coaching_attention
from tests.archive_fixtures import requires_archive


def constraints(value):
    if isinstance(value,list):return [constraints(x) for x in value]
    if not isinstance(value,dict):return value
    return {k:sorted(v) if k=='required' else constraints(v)
            for k,v in value.items() if k!='description'}


class GenerationContractTests(unittest.TestCase):
    def test_generation_order_changes_no_fields_types_or_validation_constraints(self):
        prior=obj(**ATTENTIVE_GUIDANCE_SCHEMA['properties'],speaker_assignments={**arr(ATTRIBUTION),'maxItems':80})
        self.assertEqual(constraints(ATTENTIVE_GUIDED_SCHEMA),constraints(prior))
        keys=list(ATTENTIVE_GUIDED_SCHEMA['properties'])
        self.assertLess(keys.index('learning_update'),keys.index('guidance'))
        self.assertLess(keys.index('attention'),keys.index('guidance'))
        # Descriptions belong only to model generation, not Governor validation
        # or the small applicability checker.
        self.assertNotIn('description',ATTENTIVE_GUIDANCE_SCHEMA['properties']['guidance'])
        self.assertNotIn('description',ATTENTIVE_GUIDANCE_SCHEMA['properties']['attention']['properties']['child_working_turn_ids'])

    @requires_archive('reports/simple-coaching-20261114/real/audit.json')
    def test_existing_real_generation_outputs_remain_wire_compatible(self):
        audit=json.loads(Path('reports/simple-coaching-20261114/real/audit.json').read_text(encoding='utf-8'))
        rows=[q['output'] for r in audit['runs'] for q in r['requests'] if q['task']=='COACHING']
        self.assertEqual(len(rows),9)
        for value in rows:validate(value,ATTENTIVE_GUIDED_SCHEMA)

    def test_single_request_retains_dialogue_and_returns_only_existing_output(self):
        # Reuse the real snapshot builder with authored text; no provider network.
        helper=test_coaching_attention.AttentionTests();engine=helper.engine();self.addCleanup(engine.close)
        snap=engine.state.snapshot(600);sent=[]
        def network(request,**kwargs):
            body=json.loads(request.data);sent.append(body)
            wire=json.loads(body['input'])
            self.assertEqual([t['text'] for t in wire['session_evidence']],[t['text'] for t in snap['session_evidence']])
            self.assertTrue(wire['facilitation_exchanges'])
            self.assertEqual(list(body['text']['format']['schema']['properties']),list(DURABLE_GUIDED_SCHEMA['properties']))
            output={**empty_attentive_guidance(wire),'speaker_assignments':[],'guidance_change':None}
            return BytesIO(json.dumps({'status':'completed','output':[{'content':[{'type':'output_text','text':json.dumps(output)}]}]}).encode())
        with patch.dict('os.environ',{'OPENAI_API_KEY':'fixture-not-a-key','EDE_STREAM':'0'},clear=True), \
             patch('src.ede.reasoner.urlopen',side_effect=network):
            reasoner=GuidedReasoner(allow_paid_api=True,enable_search=False)
            result=reasoner.reason(deepcopy(snap))
        self.assertEqual(len(sent),1)
        self.assertEqual(sent[0]['model'],'gpt-6.1-terra')
        self.assertEqual(sent[0]['reasoning'],{'effort':'low'})
        self.assertFalse(reasoner.deep_nudges)
        self.assertIsNone(result['guidance'])
        self.assertNotIn('guidance_change',result)


if __name__=='__main__':unittest.main()
