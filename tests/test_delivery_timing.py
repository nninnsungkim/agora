"""Authored clocks verify measurement, not model quality or microphone latency."""
import unittest
from src.ede.delivery_timing import dispatch_slot, issued, rendered
from src.ede.engine import Engine
from src.ede.state import ConversationState
from tests.test_coaching_relevance import Checker
from tests.test_coaching_preparation import event


class DeliveryTimingTests(unittest.TestCase):
    def engine(self):
        engine=Engine(ConversationState('timing'),Checker(),require_render_ack=True)
        engine.controls(consent_active=True,context_consent_active=True)
        return engine

    def test_new_speech_and_relevance_do_not_restart_original_delay(self):
        e=self.engine()
        e.push(dict(event('c1','Both cars went on different ramps.'),received_at_ms=100))
        original=e.prepare(200)
        e.push(dict(event('c2','The pencil is over there.',start=300),received_at_ms=320))
        e.commit(original,500)
        candidate=e.prepare(600)
        self.assertEqual(candidate['delivery_origin']['turn_id'],'c1')
        result=e.commit(candidate,700)
        self.assertTrue(result['issued'])
        self.assertIsNone(e.state.active_card['delivery_timing']['final_to_display_ms'])
        e.acknowledge_render(result['display_id'],900)
        self.assertEqual(e.state.active_card['delivery_timing']['final_to_display_ms'],800)
        from src.ede.context import coaching_context
        self.assertNotIn('delivery_timing',str(coaching_context(e.state.snapshot(950))))
        e.acknowledge_render(result['display_id'],1000)
        self.assertEqual(e.state.active_card['delivery_timing']['final_to_display_ms'],800)
        self.assertNotIn('_delivery_origin',str(e.reasoner.checks[0][0]))

    def test_absent_clock_does_not_invent_latency(self):
        e=self.engine();e.push(event('c1','Both cars went on different ramps.'))
        candidate=e.prepare(200)
        self.assertIsNone(candidate['delivery_origin'])
        result=e.commit(candidate,300)
        e.acknowledge_render(result['display_id'],400)
        self.assertIsNone(e.state.active_card['delivery_timing'])

    def test_export_of_a_superseded_slot_keeps_reason_but_not_its_old_wording(self):
        slot = dict(slot_id=7, status='MISSED', display_id=None, reason=['SLOT_REFRESH_LIMIT'],
                    recap_refresh={'draft_message':'old private words'},
                    superseded_draft={'turn_id':'b', 'kind':'EVIDENCE_CHANGED', 'speech':'old private words'})
        clean = dispatch_slot(slot)
        self.assertEqual(clean['superseded_draft'], {'turn_id':'b', 'kind':'EVIDENCE_CHANGED'})
        self.assertEqual(clean['reason'], ['SLOT_REFRESH_LIMIT'])
        self.assertNotIn('old private words', str(clean))

    def test_distinct_jobs_at_same_tick_keep_their_own_card_and_input_ids(self):
        engine = self.engine()
        engine.session_clock = lambda: 200
        engine.push(dict(event('c1', 'One ramp was longer.'), received_at_ms=100))
        first, second = engine.prepare(200), engine.prepare(200)
        work = first['work_timing']
        self.assertEqual((work['basis_turn_id'], work['basis_transcript_version']), ('c1', 1))
        self.assertNotEqual(work['work_id'], second['work_timing']['work_id'])
        result = engine.commit(first, 300)
        engine.acknowledge_render(result['display_id'], 400)
        self.assertEqual(engine.state.decisions[-1]['work_timing']['work_id'], work['work_id'])
        self.assertEqual(engine.state.active_card['delivery_timing']['work_id'], work['work_id'])
        from src.ede.context import coaching_context
        self.assertNotIn(work['work_id'], str(coaching_context(engine.state.snapshot(450))))

    def test_role_resolution_time_is_included_in_total(self):
        e=self.engine();e.push(dict(event('c1','Both cars went on different ramps.'),received_at_ms=100))
        e.push(event('c1','Both cars went on different ramps.',kind='SPEAKER_REASSIGNED'))
        self.assertEqual(e.prepare(800)['delivery_origin']['final_received_at_ms'],100)

    def test_correction_restarts_evidence_and_does_not_revive_old_card(self):
        e=self.engine();e.push(dict(event('c1','Both cars went on different ramps.'),received_at_ms=100))
        old=e.prepare(200)
        e.push(dict(event('c1','Actually, we used the same ramp.',kind='TRANSCRIPT_CORRECTED'),received_at_ms=400))
        self.assertFalse(e.commit(old,500).get('issued'))
        new=e.prepare(600)
        self.assertEqual(new['delivery_origin']['final_received_at_ms'],400)
        self.assertEqual(new['delivery_origin']['transcript_version'],2)

    def test_stage_intervals_use_their_own_clocks_and_keep_early_preparation(self):
        candidate = dict(delivery_origin={'final_received_at_ms': 1000}, reasoner_elapsed_ms=250,
                         work_timing=dict(queued_at_ms=800, work_started_at_ms=820,
                                          generation_started_at_ms=900, generation_completed_at_ms=1050),
                         delivery_scope=dict(status='CONFIRMED', check_started_at_ms=1150,
                                             check_completed_at_ms=1300, applied_at_ms=1320))
        timing = issued(candidate, 1400)
        rendered({'delivery_timing': timing}, 1500)
        expected = dict(final_to_work_start_ms=-180, worker_queue_ms=20, work_start_to_generation_ms=80,
                        generation_ms=150, generation_to_scope_ms=100, scope_ms=150, scope_apply_wait_ms=20,
                        scope_to_issue_ms=100, issue_to_render_ack_ms=100, final_to_display_ms=500)
        self.assertEqual({key: timing[key] for key in expected}, expected)
        candidate['delivery_scope'] = {'status': 'SKIPPED_CONTINUATION'}
        skipped = issued(candidate, 1400)
        self.assertNotIn('scope_ms', skipped)
        self.assertEqual(skipped['generation_to_issue_ms'], 350)

    def test_first_scope_start_is_separate_from_later_scope_work(self):
        candidate = dict(delivery_origin={'final_received_at_ms':171052}, reasoner_elapsed_ms=12666,
                         work_timing={'generation_completed_at_ms':188826},
                         scope_attempts=[dict(check_started_at_ms=188838, check_completed_at_ms=192705),
                                         dict(check_started_at_ms=192709, check_completed_at_ms=197621)],
                         delivery_scope=dict(status='CONFIRMED', check_started_at_ms=192709,
                                             check_completed_at_ms=197621, applied_at_ms=197622))
        timing = issued(candidate,197622)
        self.assertEqual(timing['generation_to_first_scope_ms'],12)
        self.assertEqual(timing['scope_work_total_ms'],8779)
        self.assertEqual(timing['generation_to_scope_ms'],3883)
        self.assertEqual(timing['scope_ms'],4912)
