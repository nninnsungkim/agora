"""Delivery/state regression tests. All messages are fixtures, not AI results."""
from threading import Event
from threading import Thread
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import json
import unittest

from src.coaching_jobs import CoachingJobs
from src.ede.presentation import automatic_set_count
from src.ede.contracts import empty_guidance
from src.iphone_experiment import Rehearsal, create_server
from tests.test_unified_guidance import engine, Fixture
from tests.test_guided_events import event


class PresentationTests(unittest.TestCase):
    def test_partial_updates_and_final_do_not_withdraw_previous_guidance(self):
        e = engine()
        first = e.decide(200)
        for i, kind in enumerate(('TRANSCRIPT_PARTIAL', 'TRANSCRIPT_PARTIAL', 'TRANSCRIPT_FINAL')):
            e.push(dict(turn_id='new', speaker='CHILD', text='Maybe ' + str(i), start_ms=200,
                        end_ms=210+i, event_type=kind))
            self.assertEqual(e.state.active_card['display_id'], first['display_id'])
            self.assertFalse(e.state.display_history[0]['invalidated'])
        self.assertEqual(e.state.invalidations, [])
        candidate = e.prepare(212)
        e.push(dict(turn_id='new', speaker='CHILD', text='Actually, a different rule.', start_ms=200,
                    end_ms=212, event_type='TRANSCRIPT_CORRECTED'))
        self.assertIsNone(e.state.active_card)
        self.assertTrue(e.state.display_history[0]['invalidated'])
        self.assertEqual(e.commit(candidate, 213)['reason_codes'], ['STALE_STATE_INVALIDATED'])

    def test_noop_controls_do_not_stale_candidate_or_clear_card(self):
        e = engine()
        candidate, version = e.prepare(200), e.state.version
        e.controls(asr_reliability='ADEQUATE', paused=False)
        self.assertEqual(e.state.version, version)
        self.assertEqual(e.commit(candidate, 201)['decision'], 'SHOW')
        e.controls(child_is_speaking=True)
        self.assertIsNotNone(e.state.active_card)
        e.controls(paused=True)
        self.assertIsNone(e.state.active_card)

    def test_issue_is_not_render_and_ack_is_idempotent_without_reasoning_revision(self):
        e = engine()
        result = e.decide(200)
        self.assertTrue(result['issued'])
        self.assertFalse(result['displayed'])
        self.assertIsNone(result['displayed_at_ms'])
        version, revision = e.state.version, e.state.presentation_revision
        e.acknowledge_render(result['display_id'], 250, client_kind='BROWSER')
        ack = e.acknowledge_render(result['display_id'], 260)
        self.assertTrue(ack['duplicate'])
        self.assertEqual(e.state.display_history[0]['rendered_at_ms'], 250)
        self.assertEqual(e.state.display_history[0]['rendered_by'], 'BROWSER')
        self.assertEqual(e.state.version, version)
        self.assertEqual(e.state.presentation_revision, revision)
        self.assertEqual(len(e.state.presentation_events), 2)

    def test_wait_preserves_card_and_correction_rejects_unconfirmed_ack(self):
        e = engine()
        first = e.decide(200)
        e.reasoner.build = empty_guidance
        self.assertEqual(e.decide(201)['decision'], 'WAIT')
        self.assertEqual(e.presentation(201)['card']['display_id'], first['display_id'])
        e.push(dict(turn_id='c1', speaker='CHILD', text='I meant something else.', start_ms=100,
                    end_ms=200, event_type='TRANSCRIPT_CORRECTED'))
        with self.assertRaises(ValueError):
            e.acknowledge_render(first['display_id'], 202)

    def test_expiry_replacement_and_pause_reject_first_ack(self):
        for change in ('expiry', 'replacement', 'pause'):
            e = engine()
            first = e.decide(200)
            now = 201
            if change == 'expiry':
                now = 5201
            elif change == 'replacement':
                e.reasoner.build = lambda s: {**empty_guidance(s), 'guidance':
                    dict(message='A different fixture.', evidence_turn_ids=['c1'], confidence='MEDIUM')}
                e.decide(now)
            else:
                e.controls(paused=True)
            with self.assertRaises(ValueError):
                e.acknowledge_render(first['display_id'], now)

    def test_ack_loss_and_withdrawal_do_not_refund_automatic_exposures(self):
        e = engine(lambda s: {**empty_guidance(s), 'guidance': dict(message=str(s['now_ms']),
            evidence_turn_ids=['c1'], confidence='MEDIUM')})
        for i in range(10):
            self.assertEqual(e.decide(200+i)['decision'], 'SHOW')
        e.controls(paused=True)
        e.controls(paused=False)
        self.assertEqual(e.decide(60210)['reason_codes'], ['RATE_LIMIT_10_SETS_60S'])
        self.assertEqual(automatic_set_count(e.state.display_history, 65209), 0)
        self.assertEqual(e.decide(65209)['decision'], 'SHOW')

    def test_lean_view_has_no_transcript_and_ack_does_not_claim_reading(self):
        app = Rehearsal(reasoner=Fixture())
        sid = app.begin(True, 'SYNTHETIC_TEXT')['session_id']
        app.now = lambda: 200
        app.ingest(sid, event(sid, event_type='TRANSCRIPT_FINAL', speaker='CHILD',
            role_source='MANUAL_INPUT', text='A fixture thought.', end_ms=100))
        view = app.view(sid)
        for key in ('turns', 'events', 'context', 'reasoning', 'display_history'):
            self.assertNotIn(key, view)
        did = view['presentation']['card']['display_id']
        self.assertIn('NOT_READ_OR_USED', app.acknowledge_render(sid, did)['interpretation'])
        app.control(sid, 'end')
        with self.assertRaises(ValueError):
            app.acknowledge_render(sid, did)

    def test_closed_or_other_session_result_cannot_issue(self):
        e = engine()
        candidate = e.prepare(200)
        candidate['session_id'] = 'another-session'
        self.assertEqual(e.commit(candidate, 200)['error'], 'SESSION_CLOSED_OR_MISMATCH')
        candidate['session_id'] = e.state.session_id
        e.closed = True
        self.assertEqual(e.commit(candidate, 201)['error'], 'SESSION_CLOSED_OR_MISMATCH')
        self.assertEqual(e.state.display_history, [])

    def test_latest_only_jobs_and_close_ignore_late_provider_result(self):
        started, release = Event(), Event()
        e = engine()
        original = e.reasoner.build
        def wait(snapshot):
            started.set()
            release.wait(2)
            return original(snapshot)
        e.reasoner.build = wait
        jobs = CoachingJobs(e)
        try:
            jobs.submit(200)
            self.assertTrue(started.wait(1))
            jobs.submit(201)  # same version must not queue a duplicate
            self.assertIsNone(jobs.pending)
            for i in range(3):
                e.push(dict(turn_id=f'new{i}', speaker='CHILD', text='More fixture evidence.',
                            start_ms=200+i, end_ms=201+i))
                jobs.submit(201+i)
            self.assertEqual(jobs.pending['state_version'], e.state.version)
            future = jobs.future
            jobs.close()
            release.set()
            future.result(timeout=2)
            jobs.pump(210)
            self.assertEqual(e.state.display_history, [])
        finally:
            release.set()
            jobs.close()

    def test_authenticated_view_and_render_ack_http_end_to_end(self):
        app = Rehearsal(reasoner=Fixture())
        server = create_server('127.0.0.1', 0, 'fixture-key', app)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def post(path, value, key='fixture-key'):
            req = Request(f'http://127.0.0.1:{server.server_port}{path}',
                data=json.dumps(value).encode(), headers={'Content-Type':'application/json','X-Agora-Key':key})
            with urlopen(req, timeout=3) as response:
                return json.load(response)
        try:
            sid = post('/start', dict(adult_script_consent=True, input_kind='SYNTHETIC_TEXT'))['session_id']
            post('/events', event(sid,event_type='TRANSCRIPT_FINAL',speaker='CHILD',
                role_source='MANUAL_INPUT',text='A fixture thought.'))
            view = post('/session/view',dict(session_id=sid))
            self.assertNotIn('turns', view)
            did = view['presentation']['card']['display_id']
            self.assertTrue(post('/guidance/rendered',dict(session_id=sid,display_id=did))['acknowledged'])
            self.assertTrue(post('/guidance/rendered',dict(session_id=sid,display_id=did))['duplicate'])
            with self.assertRaises(HTTPError) as denied:
                post('/session/view',dict(session_id=sid),key='wrong-key')
            self.assertEqual(denied.exception.code, 403)
            denied.exception.close()
            post('/control',dict(session_id=sid,action='end'))
            with self.assertRaises(HTTPError) as ended:
                post('/guidance/rendered',dict(session_id=sid,display_id=did))
            self.assertEqual(ended.exception.code, 400)
            ended.exception.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
