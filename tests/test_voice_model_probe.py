"""Offline checks for public-source evaluation bookkeeping, not model quality."""
from copy import deepcopy
from datetime import datetime,timezone
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evaluations.family_context.voice_model_probe import set_replay_origin,ingest_saved
from src.family.repository import Repository
from src.family.service import FamilyService
from tests.test_family_voice import native_event
from tests.test_companion_recording import ReadySpeech
from tests.archive_fixtures import requires_archive


class VoiceModelProbeTests(unittest.TestCase):
    @requires_archive('reports/context-input-audit-20261121/2-original-coaching-snapshot.json')
    def test_wire_audit_checks_neighbor_originals_without_treating_them_as_claims(self):
        from evaluations.family_context import verify_voice_inputs as audit
        from evaluations.speech_pilot.fixed_coach import read
        from src.family.evidence import reliable_source
        folder=audit.probe.ROOT/'reports/context-input-audit-20261121'
        packet=read(folder/'2-original-coaching-snapshot.json')
        state=read(folder/'original-history.json')
        cited={row['id'] for row in packet['historical_evidence']}
        source=next(row for row in state['sources'] if row['id'] not in cited and reliable_source(row))
        source_ref=dict(source_id=source['id'],revision=source['revision'])
        record=dict(record_id='src:'+source['id'],record_kind=source['kind'],
            subject_id=source['subject_id'],text=source['text'],basis='SOURCE_STATEMENT',
            occurred_at=source['occurred_at'],source_refs=[source_ref],origin_session_id=source['session_id'])
        packet['family_context'].append(record)
        packet['context_source_manifest'].append(dict(context_source_id=record['record_id'],source_refs=[source_ref]))
        packet['historical_evidence'].append(source)
        self.assertEqual(audit.verify_coaching_sources(packet,state)['original_records'],1)
        for field,value in [('text','Changed original words.'),('subject_id','another-person'),
                            ('source_refs',[dict(source_id=source['id'],revision=source['revision']+1)])]:
            damaged=deepcopy(packet)
            damaged['family_context'][-1][field]=value
            with self.subTest(field=field),self.assertRaisesRegex(ValueError,'AUDIT_CHANGED_ORIGINAL_CONTEXT'):
                audit.verify_coaching_sources(damaged,state)

    @requires_archive('reports/family-voice-model-20261121/request-2-output.json')
    def test_wire_audit_follows_all_three_revisions_without_network(self):
        """Transport fixture only: exercise real projection and six-call accounting."""
        from evaluations.family_context import verify_voice_inputs as audit
        from evaluations.speech_pilot.fixed_coach import dump, read
        from src.ede.contracts import empty_attentive_guidance
        from src.inquiry_routes import plan_routes
        creation = read(audit.probe.OUT/'request-2-output.json')['output']
        # This transport fixture exercises source binding across revisions. The
        # archived generation predates the practice field and conditional
        # routes. Adapt this in-memory fixture; the archived response is intact.
        for candidate in creation['candidates']:
            candidate['educational_opportunity'] = candidate['session_guide']['wrap_up']
            candidate['topics'] = ['florida']
            candidate['inquiry_routes'] = [{k: value for k, value in path.items() if k != 'id'}
                                           for path in plan_routes(candidate)]
        calls = []

        def respond(request, **options):
            body = json.loads(request.data)
            packet = json.loads(body['input'])
            calls.append(packet)
            if 'parent_request' in packet:
                result = creation
            else:
                result = dict(empty_attentive_guidance(packet), speaker_assignments=[], guidance_change=None)
            response = BytesIO(json.dumps(dict(status='completed', id='OFFLINE_TRANSPORT_FIXTURE',
                model='OFFLINE_TRANSPORT_FIXTURE', usage={}, output=[dict(content=[dict(
                    type='output_text', text=json.dumps(result))])])).encode())
            response.headers = {'Content-Type': 'application/json'}
            return response

        with TemporaryDirectory() as directory:
            out = Path(directory)
            dump(out/'request-budget.json', dict(approved_requests=6, attempts=[]))
            with patch.object(audit, 'secret', return_value='OFFLINE_NO_KEY'), \
                    patch.dict('os.environ', {'EDE_STREAM': '0'}), \
                    patch.object(audit.transport, 'urlopen', respond):
                audit.run(out)
            result = read(out/'input-audit-result.json')
            self.assertEqual(len(calls), 6)
            self.assertEqual(result['request_count'], 6)
            self.assertTrue(result['deleted_source_absent'])
            self.assertEqual([len(p.get('child_context', [])) for p in calls[::2]], [1, 1, 1])
            self.assertEqual([len(p['child_context'][0]['text']) for p in calls[::2]], [178, 263, 263])
            self.assertTrue(all(p['family_context'] and p['historical_evidence'] for p in calls[1::2]))
            for packet, expected_support in zip(calls[1::2], [4, 6, 5]):
                summary = next(row for row in packet['family_context']
                               if row['record_kind'] == 'PAST_SESSION_CONTEXT')
                self.assertEqual(len(summary['source_refs']), expected_support)
                cited = {ref['source_id'] for entry in packet['context_source_manifest']
                         for ref in entry['source_refs']}
                self.assertEqual({row['id'] for row in packet['historical_evidence']}, cited)
                originals = [row for row in packet['family_context'] if row['record_id'].startswith('src:')]
                self.assertTrue(originals)
                self.assertTrue(all(row['record_kind'] == 'TRANSCRIPT' for row in originals))
            self.assertEqual(len(read(out/'request-budget.json')['attempts']), 6)

    def test_fast_replay_keeps_source_dates_in_the_past(self):
        repo=Repository('sqlite:///:memory:',initialize=True);self.addCleanup(repo.close)
        family=FamilyService(repo,'probe-date',family_voice=True,transcribe=ReadySpeech())
        self.addCleanup(family.close)
        child=next(p['id'] for p in family.onboard(dict(context_consent_active=True,
            parent_name='Public educator',child_name='Adult learner'))['people'] if p['kind']=='CHILD')
        app=family.rehearsal
        sid=app.begin_context(dict(input_kind='ADULT_AUDIO',child_assent=True,adult_script_consent=True,
            child_id=child,topic='Public lesson'))['session_id']
        event=native_event(sid,'last','An earlier public lesson turn.','PARENT')
        event.update(start_ms=140000,end_ms=144000,word_timings=[])
        events=[dict(at_ms=146000,event=event)]
        set_replay_origin(family,app,sid,events)
        clock=[0];app.now=lambda:clock[0]
        ingest_saved(app,sid,events,clock)
        record=family.library()['sources'][0]
        self.assertLess(datetime.fromisoformat(record['occurred_at']),datetime.now(timezone.utc))
        self.assertEqual(record['data']['start_ms'],141000)
        self.assertEqual(record['data']['end_ms'],145000)


if __name__=='__main__':unittest.main()
