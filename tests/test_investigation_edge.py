"""The comparison inherits the same evidence gates, stack state and admission checks."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from evaluations.speech_pilot.fixed_coach import protocol, SESSION_ID
from evaluations.speech_pilot.investigation_edge import (
    ANCHOR, SLOTS, AdmissionEnvelope, capture, commit_result, eligible_packet, reserve_probe
)
from src.ede.engine import Engine
from src.ede.state import ConversationState
from tests.archive_fixtures import requires_archive


class InvestigationBudgetTests(unittest.TestCase):
    def test_paid_probe_cannot_get_a_new_allowance_with_a_fresh_output_folder(self):
        with TemporaryDirectory() as directory:
            root=Path(directory)
            for arm in ('single','parallel'):
                reserve_probe(arm,root/'first',grants=root)
                with self.assertRaises(FileExistsError):
                    reserve_probe(arm,root/'second',grants=root)


@requires_archive('reports/education-coach-20261118/classroom/actual-delivery-after/export.json')
class FixedInvestigationChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trial = protocol()

    def engine(self):
        engine = Engine(ConversationState(SESSION_ID), AdmissionEnvelope(), stack_enabled=True)
        engine.controls(consent_active=True, soniox_native_confidence_trial=True)
        self.addCleanup(engine.close)
        return engine

    def visit_slots(self, engine):
        cursor = 0
        for slot in SLOTS:
            while cursor < len(self.trial['events']) and self.trial['events'][cursor]['at_ms'] <= slot * 1000:
                event = deepcopy(self.trial['events'][cursor]['event'])
                for key in ('start_ms','end_ms'):
                    event[key] += ANCHOR
                    for word in event['word_timings']:
                        word[key] += ANCHOR
                engine.push(event)
                cursor += 1
            yield slot, capture(engine, slot, cursor)

    def test_no_prefix_can_contain_a_future_or_interim_turn(self):
        for slot,(packet,_,reason) in self.visit_slots(self.engine()):
            expected = {row['event']['turn_id']:row['event']['text'] for row in self.trial['events']
                        if row['at_ms'] <= slot*1000 and row['event']['event_type']=='TRANSCRIPT_FINAL'}
            self.assertEqual({t['turn_id']:t['text'] for t in packet['session_evidence']},expected)
            self.assertEqual(reason is not None,slot in (20,40,80))

    def test_only_first_valid_sibling_can_change_the_current_stack(self):
        engine=self.engine()
        for slot,(packet,template,reason) in self.visit_slots(engine):
            if slot!=60:continue
            self.assertIsNone(reason)
            tid=next(t['turn_id'] for t in reversed(packet['session_evidence']) if t['transcription_evidence']['eligible'])
            row=dict(card=dict(message='What could turn a good visit into a difficult move?',evidence_turn_ids=[tid],
                               confidence='HIGH'),plan=dict(opportunity='Distinguish moving from visiting.',
                               intended_child_action='Choose a different criterion.',evidence_turn_ids=[tid]),
                     safeguards=dict(participation_boundary_turn_ids=[],requires_verified_knowledge=False,
                                     knowledge_source_ids=[],context_source_ids=[]),error=None)
            invalid=deepcopy(row)
            invalid['card']['evidence_turn_ids']=['unseen_turn']
            bad=commit_result(engine,template,invalid,ANCHOR+slot*1000+5)
            self.assertIsNone(bad.get('display_id'))
            first=commit_result(engine,template,row,ANCHOR+slot*1000+10)
            self.assertTrue(first['issued'])
            second=commit_result(engine,template,row,ANCHOR+slot*1000+20)
            self.assertEqual(second['error'],'LEARNING_STATE_CHANGED')
            self.assertEqual(len(engine.state.display_history),1)
            break

    def test_probe_never_reconstructs_or_changes_missing_speech(self):
        for slot,(packet,template,reason) in self.visit_slots(self.engine()):
            if slot!=60:continue
            before=deepcopy(packet)
            filtered=eligible_packet(packet)
            self.assertIsNone(reason)
            accepted=[t for t in before['session_evidence'] if t['transcription_evidence']['eligible']]
            self.assertEqual(accepted,filtered['session_evidence'])
            self.assertLess(len(accepted),len(before['session_evidence']))
            self.assertEqual(packet,before)
            self.assertEqual(len(template['reference_basis']['session_evidence']),len(before['session_evidence']))
            break


if __name__=='__main__':
    unittest.main()
