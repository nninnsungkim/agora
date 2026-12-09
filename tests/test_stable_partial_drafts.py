import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from src.ede.guided_reasoner import GuidedReasoner
from src.ede.partial_draft import PartialDraft
from src.iphone_experiment import Rehearsal
from tests.test_fast_live_worklist import Provider
from tests.test_guided_events import event


class StableChildDraftTests(unittest.TestCase):
    words = 'I would keep the last bus waiting.'

    def setUp(self):
        with patch.dict('os.environ', {'OPENAI_API_KEY':'fixture'}):
            reasoner = GuidedReasoner(allow_paid_api=True, enable_search=False, fast_live=True)
        self.provider = reasoner.provider = Provider()
        self.app = Rehearsal(reasoner=reasoner)
        self.time = 0
        self.app.now = lambda: self.time
        self.sid = self.app.begin(True, 'SYNTHETIC_TEXT', 'Should the last bus wait?')['session_id']
        self.engine, self.jobs = self.app.engine, self.app.coaching_jobs
        self.engine.controls(soniox_native_confidence_trial=True)
        self.addCleanup(self.jobs.close)
        self.addCleanup(self.provider.release.set)

    def say(self, tid, role, words, start, end, *, partial=False, version=1, score=.98):
        self.time = end
        incoming = event(self.sid, event_id=f'{tid}-{version}', turn_id=tid, transcript_version=version,
            event_type='TRANSCRIPT_PARTIAL' if partial else 'TRANSCRIPT_FINAL',
            speaker=role, speaker_id=role.lower(), role_source='MANUAL_INPUT', text=words,
            start_ms=start, end_ms=end, speaker_confidence=1, asr_confidence=score)
        self.app.ingest(self.sid, incoming, include_diagnostics=False)

    def stage(self):
        self.say('p', 'PARENT', 'Who has to get home tonight?', 500, 1200)
        self.say('c', 'CHILD', self.words, 1800, 2600, partial=True)
        turn = self.engine.state.turns['c']
        self.jobs.prepare_from_speech(turn, self.words, 2610)
        self.jobs.prepare_from_speech(turn, self.words, 2700)
        self.assertEqual(self.jobs.partial_draft.started, 1)
        self.jobs.partial_draft.entry[2].result(2)
        self.assertEqual(len(self.provider.fast_packets), 1)
        self.assertFalse(self.engine.state.display_history)
        self.assertNotIn('c', [t['turn_id'] for t in self.engine.state.snapshot(2700)['session_evidence']])

    def finish(self, words, score=.98):
        self.say('c', 'CHILD', words, 1800, 3200, version=2, score=score)
        if self.jobs.future:
            self.jobs.future.result(2)
        self.time = 3300
        self.jobs.pump(self.time)

    def test_identical_final_reuses_provider_reply_through_regular_governor(self):
        self.stage()
        self.finish(self.words)
        self.assertEqual(self.jobs.partial_draft.reused, 1)
        self.assertEqual(len(self.provider.fast_packets), 1)
        self.assertEqual(self.engine.state.active_card['guidance']['evidence_turn_ids'], ['c'])

    def test_reversal_rebuilds_from_final_and_never_releases_preview_wording(self):
        self.stage()
        old = self.provider.message
        self.provider.message = 'Who would be left waiting if it went now?'
        self.finish("I would let the bus leave.")
        self.assertEqual(self.jobs.partial_draft.reused, 0)
        self.assertEqual(self.jobs.partial_draft.mismatched, 1)
        self.assertNotIn(old, [r['guidance']['message'] for r in self.engine.state.display_history])
        self.assertIn("let the bus leave", self.provider.fast_packets[-1]['session_evidence'][-1]['text'])

    def test_explicit_revision_can_use_local_move_without_issuing_the_stale_draft(self):
        self.stage()
        self.finish("Actually, no. I'd let the bus leave.")
        self.assertEqual(self.jobs.partial_draft.reused, 0)
        self.assertNotIn(self.provider.message, [r['guidance']['message'] for r in self.engine.state.display_history])

    def test_low_scoring_final_cannot_use_speculation(self):
        self.stage()
        self.finish(self.words, score=.12)
        self.assertEqual(self.jobs.partial_draft.reused, 0)
        self.assertFalse(self.engine.state.display_history)

    def test_known_local_help_and_stop_do_not_schedule_a_speculative_call(self):
        self.say('p', 'PARENT', 'Who has to get home tonight?', 500, 1200)
        for version, text in enumerate(('Could you give me a hint?', 'Can I go play now?'), 1):
            self.say('c','CHILD',text,1800,2600+version,partial=True,version=version)
            self.jobs.prepare_from_speech(self.engine.state.turns['c'],text,2700+version)
        self.assertEqual(self.jobs.partial_draft.started, 0)

    def test_discard_or_retraction_drops_unsent_result(self):
        self.stage()
        self.jobs.retract_preparation('c')
        self.assertIsNone(self.jobs.partial_draft.entry)
        self.finish(self.words)
        self.assertEqual(len(self.provider.fast_packets), 2)
        self.assertEqual(self.jobs.partial_draft.reused, 0)

    def test_identical_words_do_not_override_an_edited_plan(self):
        self.stage()
        self.engine.state.session_brief = {'opening':'Would the rule work for an express bus?'}
        self.finish(self.words)
        self.assertEqual(self.jobs.partial_draft.reused, 0)
        self.assertEqual(self.jobs.partial_draft.mismatched, 1)
        self.assertIn('express bus', self.provider.fast_packets[-1]['plan']['opening'])

    def test_no_delayed_network_send_or_false_hit_after_revocation(self):
        store = PartialDraft()
        key = ('c','child')
        packet = {'state_version':1,'session_evidence':[{'text':self.words}]}
        with ThreadPoolExecutor(max_workers=1) as pool:
            store.stage(key,pool,self.provider,packet,still_allowed=lambda:False,
                        billing_session=self.sid,task='LIVE_CARD')
            store.entry[2].result(1)
            reply = store.for_final(key,self.provider,lambda:False)(packet,task='LIVE_CARD')
        self.assertEqual(reply, {'card':None})
        self.assertFalse(self.provider.fast_packets)
        self.assertEqual(store.reused, 0)
