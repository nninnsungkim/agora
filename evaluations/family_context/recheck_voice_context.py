"""Offline recheck using saved real compiler outputs, with zero new API calls.

Saved creation output is a transport fixture only. No new coaching/card or
educational benefit is claimed from this replay.
"""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import json

from evaluations.speech_pilot.fixed_coach import FrozenSpeech,protocol,dump,read
from src.family.compiler import prepare_output
from src.family.companion import CompanionPilot
from src.family.repository import Repository
from src.family.service import FamilyService
from src.session_starters import SessionWorkshop
from src.ede.context import coaching_request_context
from src.ede.contracts import validate_guidance

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'reports/family-voice-model-20261121'


def run(out=OUT):
    original=read(out/'original-state.json')
    real=read(out/'result.json')
    parent=next(p for p in original['people'] if p['kind']=='PARENT')
    child=next(p for p in original['people'] if p['kind']=='CHILD')
    session=next(p for p in original['entities'] if p['kind']=='SESSION')
    family_id=session['family_id']
    assert all(datetime.fromisoformat(s['occurred_at'])<datetime.now(timezone.utc) for s in original['sources'])
    repo=Repository('sqlite:///:memory:',initialize=True)
    family=FamilyService(repo,family_id,family_voice=True,transcribe=FrozenSpeech(protocol()['frozen_roles']))
    captured=[]
    class SavedCreation:
        def request(self,packet,**options):
            captured.append(deepcopy(packet))
            return read(out/'request-2-output.json')['output']
    try:
        family.onboard(dict(context_consent_active=True,parent_name=parent['name'],child_name=child['name'],child_id=child['id']))
        repo.begin(family_id,session['id'],parent['id'],child['id'],session['name'])
        for source in original['sources']:
            restored=repo.put_source(family_id,external_key=source['external_key'],text_value=source['text'],
                kind=source['kind'],subject_id=source['subject_id'],session_id=source['session_id'],
                occurred_at=source['occurred_at'],data=source['data'],queue=False)
            assert restored['id']==source['id']
        repo.checkpoint(family_id,session['id'],{},status='ENDED')

        def publish_saved(number):
            repo.enqueue(family_id,'session:'+session['id'])
            job=repo.claim_job(family_id);inputs=repo.job_input(job)
            raw=read(out/f'request-{number}-output.json')['output']
            repo.publish(job,prepare_output(raw,inputs,family_id+':'+job['scope']),
                         'SAVED_ACTUAL_MODEL_OUTPUT_OFFLINE_RECHECK')

        def capture_context(stage):
            packet=read(out/'3-original-coaching-snapshot.json')
            pack=family.pack(child['id'],'Florida',parent_id=parent['id'])
            packet.update(family_context=pack['records'],context_source_manifest=pack['source_manifest'],
                          historical_evidence=pack['evidence'],family_context_version=pack['version'])
            model=coaching_request_context(packet,compact=True,lookup_enabled=False)
            dump(out/(stage+'-constructed-coaching-input.json'),model)
            creator=family._starter_context(child['id'],'Florida')
            dump(out/(stage+'-session-context.json'),creator)
            return pack,creator

        publish_saved(1)
        before,creator=capture_context('offline-original')
        assert any(r['record_kind']=='PAST_SESSION_CONTEXT' and r['subject_id'] is None for r in before['records'])
        assert any(r['record_kind']=='PAST_SESSION_CONTEXT' for r in creator)
        assert not any(r['record_kind'] in ('INTEREST_TOPIC','INTEREST_ACTIVITY','PARENT_PHILOSOPHY') for r in creator)
        family.rehearsal.session_starters=SessionWorkshop(SavedCreation())
        family.companion=CompanionPilot(family,child['id'])
        family.companion.reply(dict(text='Florida',request_id='offline-input-plumbing-only'))
        assert any(r['record_kind']=='PAST_SESSION_CONTEXT' for r in captured[0]['child_context'])
        dump(out/'offline-constructed-session-creation-input.json',captured[0])

        target=repo.source(family_id,real['revision_probe']['source_id'])
        changed=family.note(dict(record_id=target['id'],revision=target['revision'],text=target['text']))
        assert not family._starter_context(child['id'],'Florida')
        publish_saved(4)
        corrected,_=capture_context('offline-revised')
        assert any(ref['source_id']==target['id'] and ref['revision']==changed['revision']
                   for item in corrected['source_manifest'] for ref in item['source_refs'])
        family.erase(dict(record_id=target['id'],revision=changed['revision']))
        assert not family._starter_context(child['id'],'Florida')
        publish_saved(5)
        deleted,_=capture_context('offline-deleted')
        assert all(ref['source_id']!=target['id'] for item in deleted['source_manifest'] for ref in item['source_refs'])

        raw=read(out/'request-6-output.json')['output']
        snapshot=read(out/'6-after-deletion-coaching-snapshot.json')
        response={k:v for k,v in raw.items() if k not in ('speaker_assignments','guidance_change')}
        failures=[]
        try:validate_guidance(response,snapshot)
        except ValueError as error:failures.append(str(error))
        # Diagnostic copy: even repairing only the annotation's citation cannot
        # make the core message's low-confidence cited turn admissible.
        response=deepcopy(response)
        response['learning_update']['plan']['evidence_turn_ids']=['9f52a8d78c944b9b952fb1a581c529d4']
        try:validate_guidance(response,snapshot)
        except ValueError as error:failures.append(str(error))
        assert failures==['INVALID_LEARNING_EVIDENCE','UNMEASURED_TRANSCRIPT_EVIDENCE']
        result=dict(mode='OFFLINE_RECHECK_OF_SAVED_ACTUAL_OUTPUTS',new_external_calls=0,
            original_summary_records=sum(r['record_kind']=='PAST_SESSION_CONTEXT' for r in before['records']),
            original_summary_sources=len(before['evidence']),
            creator_received_past_session_context=True,creator_context_not_an_interest=True,
            correction_invalidated_old_summary_before_republish=True,corrected_summary_sources=len(corrected['evidence']),
            deletion_invalidated_old_summary_before_republish=True,deleted_source_absent_after_republish=True,
            remaining_summary_sources=len(deleted['evidence']),core_asr_rejection_reproduced=failures,
            actual_model_after_fix='NOT_RUN',actual_browser_after_fix='NOT_RUN')
        dump(out/'offline-recheck.json',result)
        print(json.dumps(result))
    finally:family.close();repo.close()


if __name__=='__main__':run()
