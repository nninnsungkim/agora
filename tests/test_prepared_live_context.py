"""Production preparation plumbing with offline transport, not model-quality evidence."""
from copy import deepcopy
from io import BytesIO
import json
import unittest
from unittest.mock import patch

from src.ede.contracts import empty_attentive_guidance
from src.ede.guided_reasoner import GuidedReasoner, PREPARED_GUIDED_SCHEMA
from src.ede.prepared_cards import active_investigations, choose_investigation, cue_words, match_prefix
from tests.test_coaching_preparation import event
from tests.test_durable_guidance import ready


MATERIAL = [dict(id='compare-shapes', distinction='Compare shapes',
                 compare='Imagine two shapes made from the same sheet.',
                 leave_to_child='Choose what to compare.', skip_when='Already compared.'),
            dict(id='compare-supports', distinction='Compare supports',
                 compare='Imagine the same shape on two different supports.',
                 leave_to_child='Predict a difference.', skip_when='Already compared.')]


class PreparedLiveContextTests(unittest.TestCase):
    def reasoner(self, **options):
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'OFFLINE_NO_KEY', 'EDE_STREAM': '0'}):
            return GuidedReasoner(allow_paid_api=True, max_calls=1, enable_search=False,
                                  deep_nudges=False, evidence_review=False, **options)

    def engine(self):
        engine = ready()
        self.addCleanup(engine.close)
        engine.state.session_brief = dict(title='An optional comparison',
                                         prepared_investigations=deepcopy(MATERIAL))
        return engine

    def snapshot(self, engine, now=200):
        snapshot = engine.state.snapshot(now)
        snapshot['delivery_policy'] = dict(cadence_is_target=True,
                                           fresh_contribution_required=False)
        return snapshot

    def test_early_opportunity_reaches_real_reasoner_packet_and_prepared_schema(self):
        engine = self.engine()
        reasoner = self.reasoner()
        original = self.snapshot(engine)
        sent = []

        def respond(request, **options):
            wire = json.loads(request.data)
            packet = json.loads(wire['input'])
            sent.append((wire, packet))
            result = dict(empty_attentive_guidance(packet), speaker_assignments=[],
                          guidance_change=None, prepared_investigation_id=None)
            response = BytesIO(json.dumps(dict(status='completed', id='OFFLINE_FIXTURE',
                model='OFFLINE_FIXTURE', usage={}, output=[dict(content=[dict(
                    type='output_text', text=json.dumps(result))])])).encode())
            response.headers = {'Content-Type': 'application/json'}
            return response

        with patch('src.ede.reasoner.urlopen', respond):
            output = reasoner.reason(original)
        self.assertEqual(len(sent), 1)
        wire, packet = sent[0]
        self.assertFalse(packet['delivery_policy']['fresh_contribution_required'])
        self.assertIn('current_inquiry_evidence', packet)
        self.assertEqual(packet['prepared_investigations'],
                         dict(available=MATERIAL, already_offered=[]))
        self.assertNotIn('prepared_investigations', packet['session_brief'])
        self.assertNotIn('previously_offered_contributions', packet)
        schema = wire['text']['format']['schema']
        self.assertEqual(schema, PREPARED_GUIDED_SCHEMA)
        self.assertLess(list(schema['properties']).index('prepared_investigation_id'),
                        list(schema['properties']).index('learning_update'))
        self.assertIn('null', schema['properties']['prepared_investigation_id']['type'])
        self.assertIsNone(output['guidance'])
        self.assertIsNone(reasoner.prepared_investigation_id)
        self.assertEqual(original['session_brief']['prepared_investigations'], MATERIAL)

    def test_rendered_material_is_excluded_before_the_next_soft_target(self):
        engine = self.engine()
        decision = engine.decide(200)
        display = decision['display_id']
        engine.state.display_history[0]['prepared_investigation_id'] = MATERIAL[0]['id']
        reasoner = self.reasoner()
        before = reasoner.build_context(self.snapshot(engine))
        self.assertEqual(before['prepared_investigations']['available'], MATERIAL)
        engine.acknowledge_render(display, 250)
        after = reasoner.build_context(self.snapshot(engine, 260))
        self.assertEqual(after['prepared_investigations']['available'], MATERIAL[1:])
        self.assertEqual(after['prepared_investigations']['already_offered'], [dict(
            id=MATERIAL[0]['id'], display_id=display, distinction=MATERIAL[0]['distinction'])])
        self.assertNotIn('previously_offered_contributions', after)

    def test_corrected_evidence_does_not_keep_invalidated_material_offered(self):
        engine = self.engine()
        decision = engine.decide(200)
        engine.state.display_history[0]['prepared_investigation_id'] = MATERIAL[0]['id']
        engine.acknowledge_render(decision['display_id'], 250)
        engine.push(event('c1', 'Actually, it is cardboard.', kind='TRANSCRIPT_CORRECTED'))
        self.assertTrue(engine.state.display_history[0]['invalidated'])
        snapshot = self.snapshot(engine, 300)
        unchanged = deepcopy(snapshot)
        packet = self.reasoner().build_context(snapshot)
        self.assertEqual(packet['session_evidence'][0]['text'], 'Actually, it is cardboard.')
        self.assertEqual(packet['prepared_investigations']['available'], MATERIAL)
        self.assertEqual(packet['prepared_investigations']['already_offered'], [])
        self.assertEqual(snapshot, unchanged)
        packet['prepared_investigations']['available'][0]['compare'] = 'Changed copy'
        self.assertEqual(engine.state.session_brief['prepared_investigations'], MATERIAL)

    def test_role_only_projection_does_not_promote_preparation_to_generation(self):
        engine = self.engine()
        reasoner = self.reasoner().for_attribution()
        packet = reasoner.build_context(self.snapshot(engine))
        self.assertNotIn('prepared_investigations', packet)

    def test_generated_route_matches_a_finished_claim_without_a_model(self):
        engine = self.engine()
        option = dict(id='prepared-air', title='Find the heat', approach='CHECK',
            distinction='Compare warmth with and without a heat source.',
            compare='Would a coat on an empty chair warm the air inside it?',
            when_to_use='When the coat itself is proposed as the source of heat.',
            skip_when='The child has already set up that comparison.',
            cue_phrases=['the coat makes heat'], covered_phrases=['we left it on the chair'])
        brief = dict(prepared_investigations=[option])
        engine.state.session_brief = brief
        engine.push(event('p1', 'How does your coat warm you?', role='PARENT', start=200))
        engine.push(event('c2', 'The coat makes heat.', start=400))
        routes = active_investigations(brief)
        draft = match_prefix(cue_words('The coat makes heat'), routes)
        self.assertEqual(draft['id'], option['id'])
        choice = choose_investigation(self.snapshot(engine, 600), routes, prepared=draft)
        self.assertEqual(choice['move'], option['compare'])
        # A real final with a self-correction cannot publish the matched prefix.
        engine.push(event('c2', 'The coat makes heat — wait, my body does.',
                          start=400, kind='TRANSCRIPT_CORRECTED'))
        self.assertIsNone(choose_investigation(self.snapshot(engine, 700), routes, prepared=draft))
        engine.push(event('p-question', 'Did you say we left it on the chair?', role='PARENT', start=600))
        self.assertEqual(self.reasoner().build_context(self.snapshot(engine, 750))
                         ['prepared_investigations']['available'], [option])
        engine.push(event('p2', 'We left it on the chair yesterday.', role='PARENT', start=700))
        engine.push(event('c3', 'The coat makes heat.', start=900))
        snap = self.snapshot(engine, 1100)
        self.assertIsNone(choose_investigation(snap, routes))
        self.assertEqual(self.reasoner().build_context(snap)['prepared_investigations']['available'], [])


if __name__ == '__main__':
    unittest.main()
