"""Trace the public voice probe all the way to the actual HTTP request body.

No microphone, new ASR, search, reference answer or API retry. Six fresh requests
test creator + coach at three revisions. Previously saved actual Compiler outputs
are validated and published as fixed inputs, never counted as new AI results.
"""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from time import monotonic
from unittest.mock import patch

from evaluations.family_context import voice_model_probe as probe
from evaluations.speech_pilot.fixed_coach import dump, read
from evaluations.speech_pilot.fixed_coach import FrozenSpeech, protocol
from evaluations.speech_pilot.run import secret
from src.ede.references import pack_turn_references, restore_turn_references
from src.ede.guided_reasoner import GuidedReasoner
from src.family.compiler import prepare_output
from src.family.companion import CompanionPilot
from src.family.evidence import reliable_source
from src.family.repository import Repository
from src.family.service import FamilyService
from src.session_starters import SessionWorkshop
import src.ede.reasoner as transport


def checked_refs(refs, state):
    sources = {row['id']: row for row in state['sources']}
    for ref in refs:
        source = sources[ref['source_id']]
        if source['revision'] != ref['revision']:
            raise ValueError('AUDIT_STALE_SOURCE_REVISION')
        if not reliable_source(source):
            raise ValueError('AUDIT_INELIGIBLE_HISTORICAL_SOURCE')
        if datetime.fromisoformat(source['occurred_at']) > datetime.now(timezone.utc):
            raise ValueError('AUDIT_FUTURE_HISTORICAL_SOURCE')


def verify_coaching_sources(packet, state):
    """Check transmitted claims against saved revisions, not model assertions."""
    sources = {row['id']: row for row in state['sources']}
    claims = {row['id']: row for row in state['claims'] if row['active']}
    evidence = {row['id']: row for row in packet['historical_evidence']}
    manifest = {row['context_source_id']: row['source_refs']
                for row in packet['context_source_manifest']}
    if not any(row['record_kind'] == 'PAST_SESSION_CONTEXT' for row in packet['family_context']):
        raise ValueError('AUDIT_NO_PAST_CONTEXT_IN_COACH_REQUEST')
    for record in packet['family_context']:
        identifier = record['record_id']
        if identifier.startswith('ctx:'):
            claim = claims[identifier.removeprefix('ctx:')]
            if record['text'] != claim['text'] or record['source_refs'] != claim['source_refs']:
                raise ValueError('AUDIT_CHANGED_COMPILED_CONTEXT')
            if record['record_kind'] == 'PAST_SESSION_CONTEXT' and claim['kind'] != 'SESSION_SUMMARY':
                raise ValueError('AUDIT_SESSION_HISTORY_PROMOTED_TO_PERSONAL_ATTRIBUTE')
        elif identifier.startswith('src:'):
            source = sources[identifier.removeprefix('src:')]
            if (record['text'] != source['text'] or record['record_kind'] != source['kind']
                    or record['subject_id'] != source['subject_id']
                    or record['basis'] != 'SOURCE_STATEMENT'
                    or record['source_refs'] != [dict(source_id=source['id'], revision=source['revision'])]
                    or (source['kind'] == 'TRANSCRIPT'
                        and record.get('origin_session_id') != source['session_id'])):
                raise ValueError('AUDIT_CHANGED_ORIGINAL_CONTEXT')
        else:
            raise ValueError('AUDIT_UNKNOWN_CONTEXT_RECORD_KIND')
        if manifest.get(identifier) != record['source_refs']:
            raise ValueError('AUDIT_CONTEXT_MANIFEST_MISMATCH')
        checked_refs(record['source_refs'], state)
        for ref in record['source_refs']:
            source = sources[ref['source_id']]
            original = evidence[ref['source_id']]
            if source['revision'] != ref['revision'] or original['revision'] != ref['revision']:
                raise ValueError('AUDIT_STALE_SOURCE_REVISION')
            if original['text'] != source['text']:
                raise ValueError('AUDIT_CHANGED_HISTORICAL_TEXT')
    return dict(records=len(packet['family_context']), historical_sources=len(evidence),
                compiled_records=sum(row['record_id'].startswith('ctx:') for row in packet['family_context']),
                original_records=sum(row['record_id'].startswith('src:') for row in packet['family_context']),
                kinds=[row['record_kind'] for row in packet['family_context']],
                source_refs=[ref for refs in manifest.values() for ref in refs])


def verify_creation_sources(packet, state):
    """Creator text has no model-facing IDs; bindings remain on the server."""
    context = packet.get('child_context', [])
    if not context:
        raise ValueError('AUDIT_NO_PAST_CONTEXT_IN_CREATOR_REQUEST')
    matched = []
    for record in context:
        rows = [row for row in state['claims'] if row['active']
                and row['text'] == record['text'] and row['basis'] == record['basis']
                and (row['kind'] == record['record_kind'] or
                     (record['record_kind'] == 'PAST_SESSION_CONTEXT'
                      and row['kind'] == 'SESSION_SUMMARY'))]
        if len(rows) != 1:
            raise ValueError('AUDIT_CREATOR_CONTEXT_NOT_MATCHED_TO_COMPILED_SOURCE')
        checked_refs(rows[0]['source_refs'], state)
        matched.append(dict(record_kind=record['record_kind'], text=record['text'],
                            source_refs=rows[0]['source_refs']))
    return dict(records=len(context), source_bindings=matched)


class WireAudit:
    def __init__(self, out, send):
        self.out, self.send, self.rows = Path(out), send, []

    def __call__(self, request, **options):
        if request.full_url != 'https://api.openai.com/v1/responses':
            raise ValueError('AUDIT_UNEXPECTED_NETWORK_TARGET')
        ledger = read(self.out/'request-budget.json')
        number = len(ledger['attempts'])
        if number != len(self.rows)+1 or ledger['attempts'][-1]['status'] != 'RESERVED_BEFORE_TRANSPORT':
            raise ValueError('AUDIT_TRANSPORT_WITHOUT_UNIQUE_RESERVATION')
        recorded = read(self.out/f'request-{number}-input.json')
        body = json.loads(request.data)
        wire = json.loads(body['input'])
        # Exact round trip also covers request-local turn aliases, text, roles,
        # timestamps, confidence, current turns and the historical source IDs.
        _, decoder = pack_turn_references(recorded['input'])
        restored = restore_turn_references(wire, decoder)
        if restored != recorded['input']:
            raise ValueError('AUDIT_HTTP_PACKET_DIFFERS_FROM_PREPARED_INPUT')
        if body.get('store') is not False:
            raise ValueError('AUDIT_PROVIDER_STORAGE_NOT_DISABLED')
        stage, component = recorded['stage'], recorded['component']
        row = dict(attempt=number, stage=stage, component=component,
                   task=recorded['options'].get('task', 'COACHING'),
                   input_roundtrip_exact=True, provider_store=False,
                   request_sent=False)
        phase = stage.split('-')[1]
        state = read(self.out/f'{phase}-history.json')
        row['context'] = (verify_creation_sources(wire, state) if row['task'] == 'SESSION_CREATION'
                          else verify_coaching_sources(wire, state))
        # Never record request headers (they contain the secret). These files
        # hold only the same approved public transcript and model instructions.
        dump(self.out/f'request-{number}-wire.json', body)
        self.rows.append(row)
        dump(self.out/'wire-audit.json', self.rows)
        print(json.dumps(dict(audit_stage=stage, verified_input=True,
                              context=row.get('context', {}).get('records', 0))), flush=True)
        row['request_sent'] = True
        dump(self.out/'wire-audit.json', self.rows)
        return self.send(request, **options)


def execute_probe(out):
    saved = probe.OUT
    original = read(saved/'original-state.json')
    previous = read(saved/'result.json')
    parent = next(p for p in original['people'] if p['kind'] == 'PARENT')
    child = next(p for p in original['people'] if p['kind'] == 'CHILD')
    history = next(p for p in original['entities'] if p['kind'] == 'SESSION')
    family_id = history['family_id']
    fixed = protocol()
    attempts = probe.Attempts(out)
    os.environ['OPENAI_API_KEY'] = secret('OPENAI_API_KEY')
    os.environ['EDE_TIMEOUT_SECONDS'] = '90'
    reasoner = GuidedReasoner(allow_paid_api=True, max_calls=6, model='gpt-6.1-terra',
        reasoning_effort='low', context_enabled=True, enable_search=False,
        deep_nudges=False, evidence_review=False)
    attempts.wrap(reasoner.provider, 'session_and_coach')
    hashes = {p.relative_to(probe.ROOT).as_posix(): sha256(p.read_bytes()).hexdigest()
              for p in (probe.ROOT/'src').rglob('*') if p.is_file() and p.suffix in ('.py', '.txt')}
    repo = Repository('sqlite:///:memory:', initialize=True)
    # The idle session-picker and active conversation read the same family
    # store, like the actual two product paths, without bypassing a live
    # screen's prohibition on changing its session mid-conversation.
    family = FamilyService(repo, family_id, family_voice=True,
                           transcribe=FrozenSpeech(fixed['frozen_roles']))
    coach = None
    result = dict(mode='ACTUAL_MODELS_FIXED_COMPILED_PUBLIC_CONTEXT', status='RUNNING',
                  audio=False, search=False, new_roles=False, retries=False,
                  events_sha256=fixed['events_sha256'], compiler_mode='SAVED_ACTUAL_OUTPUTS',
                  actual_browser_delivery=False, phases=[], errors=[])
    try:
        family.onboard(dict(context_consent_active=True, parent_name=parent['name'],
                            child_name=child['name'], child_id=child['id']))
        repo.begin(family_id, history['id'], parent['id'], child['id'], history['name'])
        for source in original['sources']:
            assert datetime.fromisoformat(source['occurred_at']) < datetime.now(timezone.utc)
            restored = repo.put_source(family_id, external_key=source['external_key'], kind=source['kind'],
                text_value=source['text'], subject_id=source['subject_id'], session_id=source['session_id'],
                occurred_at=source['occurred_at'], data=source['data'], queue=False)
            assert restored['id'] == source['id'] and restored['revision'] == source['revision']
        repo.checkpoint(family_id, history['id'], {}, status='ENDED')
        family.rehearsal.session_starters = SessionWorkshop(reasoner.provider)
        family.companion = CompanionPilot(family, child['id'])

        def publish_saved(number, phase):
            repo.enqueue(family_id, 'session:'+history['id'])
            job = repo.claim_job(family_id)
            assert job['scope'] == 'session:'+history['id']
            inputs = repo.job_input(job)
            raw = read(saved/f'request-{number}-output.json')['output']
            repo.publish(job, prepare_output(raw, inputs, family_id+':'+job['scope']),
                         'SAVED_ACTUAL_COMPILER_OUTPUT_INPUT_AUDIT')
            state = probe.stored_state(family)
            dump(out/f'{phase}-history.json', state)
            result['phases'].append(dict(phase=phase, compiler_output=f'request-{number}-output.json',
                compiled_at='PREVIOUS_RUN_NOT_NEW_MODEL_OUTPUT'))

        def create(phase):
            attempts.stage = f'{len(attempts.value["attempts"])+1}-{phase}-creation'
            inbox = family.companion.reply(dict(text='Florida', request_id='input-audit-'+phase))
            dump(out/f'{phase}-inbox.json', inbox)
            choices = next(message['choices'] for message in reversed(inbox['messages']) if message.get('choices'))
            bindings = {choice['id']: deepcopy(family.rehearsal.session_starters.dependencies[choice['id']])
                        for choice in choices}
            dump(out/f'{phase}-creation-bindings.json', bindings)
            expected = [ref for row in family._starter_context(child['id'], 'Florida')
                        for ref in row['source_refs']]
            expected = sorted({(ref['source_id'], ref['revision']) for ref in expected})
            assert all(sorted((ref['source_id'], ref['revision']) for ref in binding['source_refs']) == expected
                       for binding in bindings.values())
            return choices

        publish_saved(1, 'original')
        choices = create('original')
        def begin_coaching(choices):
            # Each revision tests a newly started session. An ongoing session
            # keeps its original pack and can only lose invalidated sources.
            nonlocal coach
            if coach:
                coach.close()
            coach = FamilyService(repo, family_id, family_voice=True,
                                  transcribe=FrozenSpeech(fixed['frozen_roles']))
            app = coach.rehearsal
            app.reasoner = reasoner
            app.session_starters = family.rehearsal.session_starters
            current = app.begin_context(dict(adult_script_consent=True, child_assent=True, input_kind='ADULT_AUDIO',
                child_id=child['id'], starter={'id': choices[0]['id']}, share_recording_transcript=True))['session_id']
            app.coaching_jobs.submit = lambda *args, **kwargs: None
            app.coaching_jobs.pump = lambda *args, **kwargs: None
            app.engine.state.context_note = probe.SOURCE_CONTEXT
            cutoff = max(row['at_ms'] for row in fixed['events'] if row['event']['event_type'] == 'TRANSCRIPT_FINAL'
                         and row['event']['end_ms'] <= 46080)
            events = [row for row in fixed['events'] if row['at_ms'] <= cutoff]
            clock = [1000]
            app.now = lambda: clock[0]
            probe.set_replay_origin(coach, app, current, events)
            probe.ingest_saved(app, current, events, clock)
            wall, origin = monotonic(), clock[0]
            app.now = lambda: round(origin+(monotonic()-wall)*1000)
            return app

        app=begin_coaching(choices)

        def coaching(phase):
            stage = f'{len(attempts.value["attempts"])+1}-{phase}-coaching'
            item = probe.coach_once(app, attempts, stage, out)
            result['phases'][-1].update(
                guidance=item['candidate']['reasoning'].get('guidance'),
                decision=item['decision']['decision'], reasons=item['decision']['reason_codes'],
                context_cited=item['candidate']['reasoning']['safeguards'].get('context_source_ids', []),
                error=item['candidate'].get('error'), validation_error=item['candidate'].get('validation_error'))
            return item

        coaching('original')
        target = repo.source(family_id, previous['revision_probe']['source_id'])
        changed = family.note(dict(record_id=target['id'], revision=target['revision'], text=target['text']))
        result['revision_probe'] = dict(source_id=target['id'], old_revision=target['revision'],
            new_revision=changed['revision'], text_unchanged=True)
        assert not family._starter_context(child['id'], 'Florida')
        # Invalidate the derived summary, not still-valid related originals.
        assert not any(r['record_kind']=='PAST_SESSION_CONTEXT' for r in
                       coach.pack(child['id'], 'Florida', parent_id=parent['id'])['records'])
        publish_saved(4, 'revised')
        app=begin_coaching(create('revised'))
        coaching('revised')
        family.erase(dict(record_id=target['id'], revision=changed['revision']))
        assert not family._starter_context(child['id'], 'Florida')
        assert not any(r['record_kind']=='PAST_SESSION_CONTEXT' for r in
                       coach.pack(child['id'], 'Florida', parent_id=parent['id'])['records'])
        publish_saved(5, 'deleted')
        app=begin_coaching(create('deleted'))
        coaching('deleted')
        result['status'] = 'COMPLETED'
    except Exception as error:
        result['status'] = 'FAILED'
        result['errors'].append(type(error).__name__+': '+str(error))
        raise
    finally:
        if coach:
            coach.close()
        family.close()
        repo.close()
        result['attempts'] = len(attempts.value['attempts'])
        result['production_unchanged_during_run'] = all(
            sha256((probe.ROOT/path).read_bytes()).hexdigest() == digest for path, digest in hashes.items())
        dump(out/'result.json', result)


def run(out):
    out = Path(out)
    if (out/'result.json').exists() or (out/'wire-audit.json').exists():
        raise ValueError('Never overwrite a previous actual-model audit')
    audit = WireAudit(out, transport.urlopen)
    with patch.object(transport, 'urlopen', audit):
        execute_probe(out)
    result = read(out/'result.json')
    deleted = result['revision_probe']['source_id']
    original = next(row for row in audit.rows if row['stage'] == '2-original-coaching')
    final = next(row for row in audit.rows if row['stage'] == '6-deleted-coaching')
    if any(ref['source_id'] == deleted for ref in final['context']['source_refs']):
        raise ValueError('AUDIT_DELETED_SOURCE_TRANSMITTED')
    report = dict(mode='ACTUAL_HTTP_INPUT_AUDIT', request_count=len(audit.rows),
                  original_coach=deepcopy(original['context']),
                  after_deletion_coach=deepcopy(final['context']),
                  deleted_source_absent=True, all_wire_inputs_equal_prepared=True,
                  browser_delivery_measured=False, learning_effect_measured=False)
    dump(out/'input-audit-result.json', report)
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--allow-paid-api', action='store_true')
    args = parser.parse_args()
    if not args.allow_paid_api:
        parser.error('Explicit paid-call authorization is required')
    run(args.out)
