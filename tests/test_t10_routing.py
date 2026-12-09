"""Controls for the bounded evaluation; no external model or audio."""
import json
import unittest
from copy import deepcopy

from evaluations.coaching_loop.t10_routing import CASES, WINDOW_MS, SettleFirstGeneration, normalized_events
from evaluations.coaching_loop.t10_summary import cost
from src.ede.prepared_cards import MOON_ROUTE
from tests.test_coaching_preparation import event
from tests.test_durable_guidance import ready


class RoutingExperimentTests(unittest.TestCase):
    def test_correction_has_same_turn_role_and_speech_time_and_only_later_receipt(self):
        config=json.loads(CASES.read_text(encoding='utf-8'))
        self.assertEqual(sum(sum(x['max_requests'].values()) for x in config['cases']),10)
        correction=next(x for x in config['cases'] if 'correction' in x)
        prior, repaired=normalized_events(correction,config)[-2:]
        self.assertGreater(repaired[0],prior[0])
        self.assertEqual(repaired[1]['event_type'],'TRANSCRIPT_CORRECTED')
        for key in ('turn_id','speaker','start_ms','end_ms'):
            self.assertEqual(prior[1][key],repaired[1][key])
        self.assertNotEqual(prior[1]['text'],repaired[1]['text'])

    def test_prepared_turn_does_not_consume_first_fresh_generation_window(self):
        engine=ready()
        self.addCleanup(engine.close)
        engine.reference_delivery=engine.reasoner.reference_delivery=True
        engine.reasoner.delivery_interval_ms=20000
        engine.reasoner.opportunity_led=True
        engine.state.session_brief=deepcopy(MOON_ROUTE)
        jobs=SettleFirstGeneration(engine)
        self.addCleanup(jobs.close)
        engine.push(event('p','Our rover has two routes across the craters on the Moon.',role='PARENT',start=1000))
        jobs.pump(1110)
        engine.push(event('c','The short route is faster.',start=1300))
        jobs.pump(1411)
        card=engine.state.active_card
        self.assertEqual(card['prepared_investigation_id'],'moon-route-speed')
        engine.acknowledge_render(card['display_id'],1450)
        jobs.pump(1500)
        self.assertIsNone(jobs.first_basis)
        engine.push(event('fresh','What if the ground is in shadow?',start=8000))
        jobs.pump(8111)
        self.assertEqual(jobs.first_basis,(engine.state.version,8111))
        self.assertIsNone(jobs.future)
        jobs.pump(8111+WINDOW_MS-1)
        self.assertIsNone(jobs.release_at)
        jobs.pump(8111+WINDOW_MS)
        self.assertEqual(jobs.release_at,8111+WINDOW_MS)

    def test_nonoverlapping_price_buckets(self):
        amounts,estimated=cost(dict(input_tokens=1000,output_tokens=200,
            input_tokens_details=dict(cached_tokens=300,cache_write_tokens=500,
                cache_write_tokens_details=dict(ttl_30m_tokens=400,ttl_12h_tokens=100))))
        self.assertEqual(amounts['input_uncached'],200)
        self.assertAlmostEqual(estimated,(200+15+500+250+1000)/1000000)
