import json
from threading import Event
from time import monotonic, sleep
import unittest

from src.speakers import SessionSpeakers
from src.iphone_experiment import Rehearsal
from src.ede.reasoner import blank_reasoning, proposal
from src.ede.engine import Engine
from src.ede.state import ConversationState
from tests.test_live_transcription import FixtureDecoder, FixtureSpeech, hint, PCM


def vector(axis):
    return [1.0 if i == axis else 0.0 for i in range(128)]


class SpeakersTests(unittest.TestCase):
    def test_multiple_speakers_best_match_and_context_repair_without_manual_input(self):
        app = Rehearsal()
        sid = app.begin(True)['session_id']
        ids = [app.speakers.identify(vector(i), 500)['speaker_id'] for i in range(3)]
        from tests.test_guided_events import event
        for i, speaker_id in enumerate(ids):
            app.ingest(sid, event(sid, event_id=f'e{i}', turn_id=f't{i}', input_kind='ADULT_AUDIO',
                event_type='TRANSCRIPT_FINAL', speaker='OTHER', speaker_id=speaker_id, role_source='PROVIDER',
                source='VOSK_LOCAL_STREAM_EN_US', asr_confidence=.95, text=f'Utterance {i}'))
        candidate = dict(snapshot_version=app.engine.state.version, speaker_assignments=[
            dict(turn_id='t0', speaker_id=ids[0], role='PARENT', confidence='HIGH'),
            dict(turn_id='t1', speaker_id=ids[1], role='PARENT', confidence='MEDIUM'),
            dict(turn_id='t2', speaker_id=ids[2], role='CHILD', confidence='MEDIUM')])
        self.assertTrue(app.apply_model_speakers(candidate))
        self.assertEqual([t['speaker'] for t in app.engine.state.turns.values()], ['PARENT','PARENT','CHILD'])
        version = app.engine.state.version
        self.assertFalse(app.apply_model_speakers(candidate)) # A late role guess cannot overwrite newer evidence.
        self.assertEqual(app.engine.state.version, version)
        repaired = dict(snapshot_version=version, speaker_assignments=[
            dict(turn_id='t1', speaker_id=ids[2], role='CHILD', confidence='MEDIUM')])
        app.apply_model_speakers(repaired)
        self.assertEqual(app.engine.state.turns['t1']['speaker_id'], ids[2])
        self.assertEqual(app.engine.state.turns['t1']['text'], 'Utterance 1')
        self.assertTrue(app.engine.state.invalidations)
        self.assertEqual(app.speakers.public()['context_attributions'][-1]['confidence'], 'MEDIUM')
        app.control(sid, 'end')

    def test_clusters_confirmed_roles_unknowns_and_no_probability_claim(self):
        speakers = SessionSpeakers()
        parent = speakers.identify(vector(0), 500)
        child = speakers.identify(vector(1), 500)
        self.assertNotEqual(parent['speaker_id'], child['speaker_id'])
        speakers.assign(parent['speaker_id'], 'PARENT')
        speakers.assign(child['speaker_id'], 'CHILD')
        self.assertEqual(speakers.identify(vector(0), 500)['speaker'], 'PARENT')
        self.assertEqual(speakers.identify(vector(1), 500)['speaker'], 'CHILD')
        self.assertEqual(speakers.identify(vector(0), 50)['speaker_id'], child['speaker_id'])
        self.assertEqual(speakers.identify([float('nan')] * 128, 500)['speaker_id'], child['speaker_id'])
        ambiguous = [(a+b) for a,b in zip(vector(0), vector(1))]
        self.assertIsNotNone(speakers.identify(ambiguous, 500)['speaker_id'])
        speakers.assign(child['speaker_id'], 'PARENT')
        self.assertEqual(sum(p['role']=='PARENT' for p in speakers.profiles.values()), 2)
        self.assertNotIn('vector', json.dumps(speakers.public()))
        retained = speakers.profiles[parent['speaker_id']]['vector']
        speakers.clear()
        self.assertTrue(all(x == 0 for x in retained))
        self.assertEqual(speakers.profiles, {})

    def test_auto_stream_uses_audio_identity_and_role_corrections_revise_evidence(self):
        decoder = FixtureDecoder([(False, {'partial': 'can'}),
            (True, dict(hint(), spk=vector(0), spk_frames=500)),
            (True, dict(hint(), spk=vector(0), spk_frames=500))])
        speech = FixtureSpeech(decoder)
        speech.open_speaker_stream = lambda: decoder
        app = Rehearsal(speech)
        sid = app.begin(True)['session_id']
        app.now = lambda: 10000
        app.start_stream(sid, 'auto-1', 'AUTO')
        partial = app.stream_chunk(sid, 'auto-1', 0, PCM)['updates'][0]
        self.assertEqual(partial['turn']['speaker'], 'UNKNOWN')
        first = app.stream_chunk(sid, 'auto-1', 1, PCM)['updates'][0]
        self.assertEqual(first['turn']['speaker_id'], 'speaker-1')
        self.assertEqual(first['turn']['speaker'], 'OTHER')
        with self.assertRaises(ValueError):
            app.assign_speaker(sid, 'speaker-1', 'CHILD')
        app.finish_stream(sid, 'auto-1')
        assigned = app.assign_speaker(sid, 'speaker-1', 'CHILD')
        updated = assigned['diagnostics']['turns'][0]
        self.assertEqual(updated['speaker'], 'CHILD')
        self.assertEqual(updated['transcript_version'], 3)
        self.assertAlmostEqual(updated['asr_confidence'], .95) # Role review is not ASR review.
        app.start_stream(sid, 'auto-2', 'AUTO')
        matched = app.stream_chunk(sid, 'auto-2', 0, PCM)['updates'][0]['turn']
        self.assertEqual(matched['speaker'], 'CHILD')
        self.assertEqual(matched['role_source'], 'PROVIDER')
        self.assertIsNone(matched['speaker_confidence']) # Cosine distance is not calibrated confidence.
        raw = app.speakers.profiles['speaker-1']['vector']
        app.control(sid, 'end')
        self.assertTrue(all(x == 0 for x in raw))
        self.assertEqual(app.speakers.public()['profiles'], [])

    def test_role_assignment_does_not_turn_unmeasured_asr_into_reviewed_text(self):
        app = Rehearsal()
        sid = app.begin(True)['session_id']
        from tests.test_guided_events import event
        speaker_id = app.speakers.identify(vector(0), 500)['speaker_id']
        app.ingest(sid, event(sid, event_type='TRANSCRIPT_FINAL', input_kind='ADULT_AUDIO',
                             source='VOSK_LOCAL_STREAM_EN_US', speaker_id=speaker_id,
                             speaker='UNKNOWN', asr_confidence=None))
        result = app.assign_speaker(sid, speaker_id, 'CHILD')
        self.assertFalse(result['diagnostics']['turns'][0]['reliable'])
        self.assertEqual(result['updates'][0]['decision'], 'DEFER')


class SlowReasoner:
    mode = 'REAL_LLM'

    def __init__(self):
        self.entered, self.release = Event(), Event()
        self.calls = 0

    def reason(self, snapshot):
        self.calls += 1
        self.entered.set()
        self.release.wait(3)
        return blank_reasoning(snapshot)


class CoachingJobsTests(unittest.TestCase):
    def test_context_attribution_is_applied_then_coaching_uses_updated_roles(self):
        class ContextFixture:
            mode = 'REAL_LLM' # Fixture only: no network/model call.
            speaker_assignments = []
            def reason(self, snapshot):
                turn = snapshot['session_evidence'][-1]
                self.speaker_assignments = []
                r = blank_reasoning(snapshot)
                if turn['speaker'] == 'OTHER':
                    self.speaker_assignments = [dict(turn_id=turn['turn_id'], speaker_id=turn['speaker_id'],
                                                    role='CHILD', confidence='MEDIUM')]
                else:
                    r.update(recommendation='SHOW', proposals=[proposal(snapshot, 'TEST_AN_EXAMPLE',
                        'Invite one concrete example.', [turn['turn_id']])])
                    r['opportunity'].update(why_now='The child has offered a claim.', why_not_wait='Test a boundary.',
                        supporting_evidence=[turn['turn_id']], confidence='MEDIUM')
                return r
        app = Rehearsal(reasoner=ContextFixture())
        sid = app.begin(True)['session_id']
        speaker_id = app.speakers.identify(vector(0), 500)['speaker_id']
        from tests.test_guided_events import event
        app.ingest(sid, event(sid, event_type='TRANSCRIPT_FINAL', speaker='OTHER', speaker_id=speaker_id,
            role_source='PROVIDER', input_kind='ADULT_AUDIO', asr_confidence=.95))
        deadline = monotonic()+2
        while monotonic() < deadline:
            data = app.diagnostics(sid)
            if data['last_decision'] and data['last_decision']['decision'] == 'SHOW':
                break
            sleep(.01)
        self.assertEqual(data['turns'][0]['speaker'], 'CHILD')
        self.assertEqual(data['last_decision']['decision'], 'SHOW')
        self.assertEqual(app.speakers.profiles[speaker_id]['role'], 'CHILD')
        app.control(sid, 'end')

    def test_latest_pending_snapshot_replaces_intermediate_corrections(self):
        class Recording(SlowReasoner):
            def __init__(self):
                super().__init__()
                self.seen = []
            def reason(self, snapshot):
                self.seen.append(snapshot['session_evidence'][-1]['text'])
                return super().reason(snapshot)
        reasoner = Recording()
        app = Rehearsal(reasoner=reasoner)
        sid = app.begin(True, 'SYNTHETIC_TEXT')['session_id']
        from tests.test_guided_events import event
        app.ingest(sid, event(sid, event_type='TRANSCRIPT_FINAL', speaker='CHILD',
                             role_source='MANUAL_INPUT', text='First idea', asr_confidence=.95))
        self.assertTrue(reasoner.entered.wait(1))
        app.correct(sid, dict(turn_id='turn-1', speaker='CHILD', text='Intermediate correction'))
        app.correct(sid, dict(turn_id='turn-1', speaker='CHILD', text='Latest correction'))
        reasoner.release.set()
        deadline = monotonic()+2
        while monotonic() < deadline:
            app.coaching_jobs.pump(app.now())
            if len(app.engine.state.decisions) == 2:
                break
            sleep(.01)
        self.assertEqual(reasoner.seen, ['First idea', 'Latest correction'])
        self.assertEqual(app.engine.state.decisions[0]['reason_codes'], ['STALE_STATE_INVALIDATED'])
        self.assertEqual(app.engine.state.decisions[-1]['decision'], 'WAIT')
        app.control(sid, 'end')

    def test_end_ignores_a_late_reasoner_result(self):
        reasoner = SlowReasoner()
        app = Rehearsal(reasoner=reasoner)
        sid = app.begin(True, 'SYNTHETIC_TEXT')['session_id']
        from tests.test_guided_events import event
        app.ingest(sid, event(sid, event_type='TRANSCRIPT_FINAL', speaker='CHILD',
                             role_source='MANUAL_INPUT', asr_confidence=.95))
        self.assertTrue(reasoner.entered.wait(1))
        jobs, old_state, future = app.coaching_jobs, app.engine.state, app.coaching_jobs.future
        app.control(sid, 'end')
        reasoner.release.set()
        future.result(timeout=2)
        jobs.pump(app.now())
        self.assertEqual(old_state.decisions, [])
        self.assertIsNone(app.engine)
        self.assertTrue(jobs.closed)

    def test_slow_reasoning_does_not_block_input_and_stale_result_is_suppressed(self):
        reasoner = SlowReasoner()
        app = Rehearsal(reasoner=reasoner)
        sid = app.begin(True, 'SYNTHETIC_TEXT')['session_id']
        from tests.test_guided_events import event
        started = monotonic()
        result = app.ingest(sid, event(sid, event_type='TRANSCRIPT_FINAL', speaker='CHILD',
                                      role_source='MANUAL_INPUT', asr_confidence=.95))
        self.assertEqual(result['decision'], 'DEFER')
        self.assertLess(monotonic()-started, 1)
        self.assertTrue(reasoner.entered.wait(1))
        app.engine.controls(paused=True)
        reasoner.release.set()
        deadline = monotonic() + 2
        while not app.coaching_jobs.future.done() and monotonic() < deadline:
            sleep(.01)
        diag = app.diagnostics(sid)
        self.assertEqual(diag['last_decision']['decision'], 'SUPPRESS')
        self.assertEqual(diag['last_decision']['reason_codes'], ['PAUSED'])
        app.control(sid, 'end')
        self.assertIsNone(app.coaching_jobs)

    def test_contextual_stop_can_offer_optional_challenge_but_boundary_cannot(self):
        # Use a schema-valid fixture to test the Governor, not LLM interpretation.
        class Challenge:
            mode = 'FIXTURE'
            def reason(self, snapshot):
                r = blank_reasoning(snapshot)
                tid = snapshot['session_evidence'][-1]['turn_id']
                r.update(recommendation='SHOW', proposals=[proposal(snapshot, 'OFFER_SMALLER_STEP',
                    'Ask whether they would like to try one smaller example.', [tid])])
                r['observations'] = [dict(tag=self.tag, status='OBSERVED', evidence_turn_ids=[tid], alternative_interpretations=[])]
                r['opportunity'].update(why_now='A small optional step may help.', why_not_wait='Check willingness.',
                                        supporting_evidence=[tid], confidence='MEDIUM')
                return r
        reasoner = Challenge()
        state = ConversationState('stop-context')
        e = Engine(state, reasoner)
        e.controls(consent_active=True)
        e.push(dict(turn_id='t', speaker='CHILD', text='I want to stop', start_ms=0, end_ms=0))
        reasoner.tag = 'CHILD:EXPLICIT_STOP'
        self.assertEqual(e.decide(0)['decision'], 'SHOW')
        reasoner.tag = 'CHILD:PARTICIPATION_BOUNDARY'
        self.assertEqual(e.decide(0)['decision'], 'WAIT')
