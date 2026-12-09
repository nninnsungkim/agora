"""Transport equivalence and source-boundary checks; no paid requests."""
from copy import deepcopy
from io import BytesIO
import json
import os
import unittest
from unittest.mock import patch

from src.ede.references import pack_ledger_evidence, pack_turn_references, restore_turn_references
from src.ede.reasoner import OpenAIReasoner


FIRST = '0123456789abcdef0123456789abcdef'
SECOND = 'abcdef0123456789abcdef0123456789'


class TurnReferenceTests(unittest.TestCase):
    def ledger_packet(self):
        rows = [dict(turn_id=FIRST if i == 0 else f't{i}',
                     speaker='PARENT' if i == 0 else 'CHILD', speaker_id=f'speaker-{i%2}',
                     text=f'Words {i}', start_ms=i*2000, end_ms=i*2000+1500,
                     role_source='MANUAL_INPUT', transcript_version=1, transcript_status='FINAL',
                     asr_confidence=None, speaker_confidence=None, overlap_ms=None,
                     transcription_evidence=dict(eligible=True,reason='TEXT_INPUT'), metadata_index=0)
                for i in range(12)]
        rows[1].update(speaker='UNKNOWN',transcript_version=3,transcript_status='CORRECTED',
                       asr_confidence=.25,transcription_evidence=dict(eligible=False,reason='UNCERTAIN_TRANSCRIPT'))
        rows[2].update(overlap_ms=500,overlap_with_turn_id=FIRST,start_ms=2100)
        del rows[3]['speaker_confidence']
        return dict(state_version=21,session_evidence=rows, latest_turn_id=rows[-1]['turn_id'],
                    evidence_window=dict(continuous_spans=[dict(first_turn_id=FIRST,last_turn_id='t11')]))

    def test_ledger_defaults_losslessly_preserve_exceptions_and_missing_values(self):
        original=self.ledger_packet()
        untouched=deepcopy(original)
        wire=pack_ledger_evidence(original)
        defaults=wire['session_evidence_defaults']['fields']
        self.assertNotIn('speaker_confidence',defaults)
        self.assertNotIn('speaker',defaults)
        self.assertNotIn('text',defaults)
        self.assertEqual(wire['session_evidence'][1]['transcript_status'],'CORRECTED')
        self.assertEqual(wire['session_evidence'][2]['overlap_with_turn_id'],FIRST)
        restored={**wire,'session_evidence':[{**defaults,**r} for r in wire['session_evidence']]}
        del restored['session_evidence_defaults']
        self.assertEqual(json.dumps(restored,sort_keys=True),json.dumps(original,sort_keys=True))
        self.assertEqual(original,untouched)
        self.assertLess(len(json.dumps(wire)),len(json.dumps(original)))

    def test_short_or_uncompressible_ledger_keeps_ordinary_evidence_format(self):
        for rows in ([],[{'turn_id':'c'}],[{'turn_id':'c','text':'a'},{'turn_id':'d','text':'b'}]):
            packet={'session_evidence':rows}
            self.assertIs(pack_ledger_evidence(packet),packet)

    def test_only_ledger_wire_uses_inherited_fields_and_restores_response_before_validation(self):
        captured=[]
        def reply(request,timeout):
            wire=json.loads(json.loads(request.data)['input'])
            captured.append(wire)
            source=wire['session_evidence'][0]['turn_id']
            value=dict(context_update=dict(child_idea_turn_ids=[source,'unknown-ref']))
            return BytesIO(json.dumps(dict(status='completed',output=[dict(content=[
                dict(type='output_text',text=json.dumps(value))])])).encode())
        with patch.dict(os.environ,{'OPENAI_API_KEY':'offline'}), patch('src.ede.reasoner.urlopen',side_effect=reply):
            provider=OpenAIReasoner(allow_paid_api=True,model='offline',compact_input=True,max_calls=2)
            for task in ('LIVE_LEDGER','LIVE_CARD'):
                result=provider.request(self.ledger_packet(),task=task,prompt='test',output_schema={},max_output_tokens=50)
                self.assertEqual(result['context_update']['child_idea_turn_ids'],[FIRST,'unknown-ref'])
        self.assertEqual(captured[0]['session_evidence'][0]['turn_id'],'T1')
        self.assertIn('session_evidence_defaults',captured[0])
        self.assertNotIn('session_evidence_defaults',captured[1])

    def packet(self):
        return dict(state_version=17, session_id=FIRST,
            session_evidence=[dict(turn_id=FIRST, speaker_id='native:speaker:0', speaker='CHILD',
                transcript_version=3, text='T1 is a label; '+SECOND,
                transcription_evidence=dict(eligible=False, reason='UNCERTAIN_TRANSCRIPT')),
                dict(turn_id=SECOND, speaker_id='native:speaker:1', speaker='PARENT', text='Try a different case.')],
            latest_turn_id=SECOND,
            current_inquiry_evidence=dict(recent_child_turn_ids=[FIRST]),
            speaker_hypotheses=dict(context_attributions=[dict(turn_id=FIRST, confidence='LOW')]),
            guidance_history=[dict(display_id=FIRST, guidance=dict(message=FIRST, evidence_turn_ids=[FIRST,SECOND]))],
            historical_evidence=[dict(turn_id='outside-session', text='Older words')])

    def test_round_trip_preserves_words_uncertainty_speaker_and_version(self):
        packet=self.packet()
        original=deepcopy(packet)
        wire,decoder=pack_turn_references(packet)
        self.assertEqual(restore_turn_references(wire,decoder),packet)
        self.assertEqual(packet,original)
        self.assertLess(len(json.dumps(wire)),len(json.dumps(packet)))
        self.assertEqual(wire['session_evidence'][0]['text'],packet['session_evidence'][0]['text'])
        self.assertEqual(wire['session_evidence'][0]['transcription_evidence'],packet['session_evidence'][0]['transcription_evidence'])
        self.assertEqual(wire['session_id'],FIRST)
        self.assertEqual(wire['guidance_history'][0]['display_id'],FIRST)
        self.assertEqual(wire['guidance_history'][0]['guidance']['message'],FIRST)
        self.assertEqual(wire['historical_evidence'],packet['historical_evidence'])

    def test_collisions_and_unknown_references_cannot_resolve_to_another_turn(self):
        packet=self.packet()
        packet['historical_evidence'][0]['turn_id']='T1'
        wire,decoder=pack_turn_references(packet)
        self.assertNotIn('T1',decoder)
        self.assertEqual(wire['historical_evidence'][0]['turn_id'],'T1')
        output=dict(state_version=16,guidance=dict(message='Keep T1 literal.',evidence_turn_ids=['T999']))
        self.assertEqual(restore_turn_references(output,decoder),output)
        self.assertEqual(restore_turn_references(wire,decoder),packet)

    def test_aliases_are_local_to_the_captured_request(self):
        first,decoder_first=pack_turn_references(self.packet())
        second,decoder_second=pack_turn_references(dict(session_evidence=[dict(turn_id=SECOND)]))
        self.assertEqual(first['session_evidence'][0]['turn_id'],second['session_evidence'][0]['turn_id'])
        response=dict(evidence_turn_ids=['T1'])
        self.assertEqual(restore_turn_references(response,decoder_first)['evidence_turn_ids'],[FIRST])
        self.assertEqual(restore_turn_references(response,decoder_second)['evidence_turn_ids'],[SECOND])

    def test_meaningful_and_short_ids_keep_the_original_contract(self):
        packet=dict(session_evidence=[dict(turn_id='child-counterexample')],latest_turn_id='child-counterexample')
        wire,decoder=pack_turn_references(packet)
        self.assertEqual(wire,packet)
        self.assertEqual(decoder,{})

    @patch.dict(os.environ,{'OPENAI_API_KEY':'fixture-not-sent','EDE_MODEL':'fixture-model'})
    def test_real_transport_boundary_restores_ids_before_callers_validate(self):
        provider=OpenAIReasoner(allow_paid_api=True,compact_input=True,max_calls=1)
        message='T1 is a literal label in this question.'
        wire_output=dict(state_version=17,speaker_assignments=[dict(turn_id='T1',speaker_id='native:speaker:0',role='CHILD',confidence='MEDIUM')],
            guidance=dict(message=message,evidence_turn_ids=['T1','T999'],confidence='HIGH'))
        response=dict(status='completed',output=[dict(content=[dict(type='output_text',text=json.dumps(wire_output))])])
        packet=self.packet()
        with patch('src.ede.reasoner.urlopen',return_value=BytesIO(json.dumps(response).encode())) as request:
            result=provider.request(packet,prompt='Fixture',output_schema={},max_output_tokens=500)
        sent=json.loads(json.loads(request.call_args.args[0].data)['input'])
        self.assertEqual(sent['session_evidence'][0]['turn_id'],'T1')
        self.assertEqual(result['guidance']['evidence_turn_ids'],[FIRST,'T999'])
        self.assertEqual(result['speaker_assignments'][0]['speaker_id'],'native:speaker:0')
        self.assertEqual(result['speaker_assignments'][0]['turn_id'],FIRST)
        self.assertEqual(result['guidance']['message'],message)
        self.assertEqual(result['state_version'],17)
        self.assertEqual(provider.calls,1)
        self.assertEqual(provider.telemetry[0]['reference_encoding'],'OPAQUE_TURN_ALIASES_V1')
        self.assertNotIn(message,json.dumps(provider.telemetry))


if __name__=='__main__':
    unittest.main()
