"""Chronological, real-source memory/preparation comparison; never an ASR test.

The earlier and later portions are from ONE lesson, not invented family days.
Compiler and preparation see only the past. Later answers remain sealed.
"""
import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from unittest.mock import patch

from evaluations.family_context import compare_compiled_context as paired
from evaluations.family_context.compare_prepared_context import PoolReasoner, digest
from evaluations.family_context.session_preparation import (
    PREPARATION_PROMPT, PREPARATION_SCHEMA, material_from_output,
)
from evaluations.speech_pilot.fixed_coach import dump, read
from evaluations.speech_pilot.run import secret
from src.ede.reasoner import OpenAIReasoner
from src.ede.state import ConversationState
from src.ede.research import ResearchBroker
from src.family.compiler import COMPILER_SCHEMA, LLMCompiler, prepare_output
from src.family.repository import Repository
from src.family.service import FamilyService
import src.ede.reasoner as transport


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT/'.local/evaluations/authentic-conversations-20261115/replay-inputs/area-stream.json'
PAST_END = 310000
CURRENT_START = 337000
MOMENTS = (('independent-work', 388000), ('revised-answer', 411000))
# Two samples per cell, counterbalanced within each moment. No adaptive rerun.
CELLS = tuple((task, moment, arm, sample)
    for task, arms in (('MEMORY', ('RAW', 'COMPILED', 'COMPILED', 'RAW')),
                       ('PREPARATION', ('CURRENT', 'PREPARED', 'PREPARED', 'CURRENT')))
    for moment, _ in MOMENTS
    for sample, arm in enumerate(arms, 1))
ORDER = ('COMPILE', 'PREPARE', *(f'{task}:{moment}:{arm}:{sample}'
                              for task, moment, arm, sample in CELLS))
ORIGIN = datetime(2026, 11, 1, tzinfo=timezone.utc)
FAMILY = 'public-lesson-context-evaluation'
PARENT, CHILD, PAST_SESSION = 'source-tutor', 'source-learner', 'same-lesson-earlier-portion'


def source_turns(protocol, start, end):
    return [(index, row) for index, row in enumerate(protocol['source_turns'])
            if start <= row['start_ms'] and row['end_ms'] <= end]


def event(index, row):
    return dict(turn_id='published-'+str(index), speaker='PARENT' if row['role']=='Tutor' else 'CHILD',
        speaker_id='source-'+row['role'].lower(), text=row['text'], start_ms=row['start_ms'],
        end_ms=row['end_ms'], source='TUTORMOMENTS_PUBLISHED_TEXT_REPLAY',
        input_kind='SYNTHETIC_TEXT', asr_confidence=None, speaker_confidence=None,
        timing_source='SERVER_ESTIMATE', event_type='TRANSCRIPT_FINAL')


def setup_store(protocol):
    if protocol['rights']['license'] != 'CC-BY-4.0' or protocol['source']['subset'] != 'transcripts':
        raise ValueError('Use the cleared actual dialogue, not AI rollout or unlicensed text')
    repo = Repository('sqlite:///:memory:', initialize=True)
    repo.configure(FAMILY, True)
    repo.add_person(FAMILY, 'PARENT', 'Source tutor', PARENT)
    repo.add_person(FAMILY, 'CHILD', 'Source learner', CHILD)
    repo.begin(FAMILY, PAST_SESSION, PARENT, CHILD, protocol['topic'])
    for index, row in source_turns(protocol, 0, PAST_END):
        value = event(index, row)
        repo.put_source(FAMILY, external_key=value['turn_id'], kind='TRANSCRIPT',
            subject_id=PARENT if value['speaker']=='PARENT' else CHILD,
            session_id=PAST_SESSION, text_value=row['text'],
            occurred_at=(ORIGIN+timedelta(milliseconds=row['start_ms'])).isoformat(),
            data=dict(value, transcript_status='FINAL', transcript_version=1), queue=False)
    repo.checkpoint(FAMILY, PAST_SESSION, {}, status='ENDED')
    repo.enqueue(FAMILY, 'session:'+PAST_SESSION)
    return repo, FamilyService(repo, FAMILY)


def brief(protocol):
    # Actual setup already spoken before the preparation cutoff. No model answer.
    rows = [row for _, row in source_turns(protocol, 0, PAST_END)
            if row['role']=='Tutor' and 'eighteen times eighteen' in row['text'].lower()]
    if not rows:
        raise ValueError('Missing authentic problem setup')
    opening = rows[-1]['text']
    return dict(schema_version='session.brief.v3', starter_id='public-area-setup',
        content_revision=digest(opening)[:16], parent_request=opening, title=protocol['topic'],
        opening=opening, parent_brief=None, origin='EVALUATION_AUTHENTIC_SETUP',
        evidence_status='SETUP_NOT_CONVERSATION_EVIDENCE',
        use='Actual tutor setup, not a required script or a learner answer.')


def snapshot(protocol, pack, cutoff):
    state = ConversationState('same-lesson-later-portion', topic=protocol['topic'])
    state.set_controls(consent_active=True, context_consent_active=True)
    state.context_note = protocol['context_note']+' Earlier history and current turns are '
    state.context_note += 'chronological portions of the same lesson, not separate family days.'
    state.session_brief = brief(protocol)
    # Capture the same search-disabled state that Engine installs at startup.
    # A default ConversationState uses different diagnostic fields; capturing
    # it before Engine initialization would make its dependency fence fail.
    research = ResearchBroker()
    state.knowledge_context = research.context()
    research.close()
    state.family_context = deepcopy(pack['records'])
    state.family_context_version = pack['version']
    state.context_source_manifest = deepcopy(pack['source_manifest'])
    state.historical_evidence = deepcopy(pack['evidence'])
    for index, row in source_turns(protocol, CURRENT_START, cutoff):
        state.append(event(index, row))
    result = state.snapshot(cutoff)
    paired.state_from_snapshot(result)
    return result


def prepare_input(protocol, pack):
    # Whitelist past sources and setup. No current transcript, child answer,
    # previous coaching, expected card, or hidden later answer can cross here.
    return dict(state_version=0, session_brief=brief(protocol),
        family_context=deepcopy(pack['records']), historical_evidence=deepcopy(pack['evidence']),
        evaluation_context=dict(source=protocol['source'], rights=protocol['rights'],
            cutoff_ms=PAST_END, setting='REAL_TUTOR_STUDENT_TEXT_NOT_FAMILY_AUDIO',
            chronology='One lesson split into earlier history and later current dialogue.'))


def run(out):
    out = Path(out)
    if (out/'result.json').exists():
        raise ValueError('Never overwrite actual results')
    protocol = read(SOURCE)
    repo, service = setup_store(protocol)
    result = dict(status='RUNNING', responses=[], errors=[])
    baselines = {}
    pool = []
    frozen_hash = None

    def normalize_wire(body, row):
        if row['arm'] in ('COMPILE', 'PREPARE'):
            return None
        task, moment, arm, _ = row['arm'].split(':')
        packet = body['input']
        packet.pop('prepared_investigations')
        if task == 'MEMORY':
            packet.pop('family_context')
        key = (task, moment)
        if key in baselines and body != baselines[key]:
            raise ValueError('Uncontrolled prompt/schema/evidence/settings difference: '+str(key))
        baselines[key] = deepcopy(body)
        if digest(pool) != frozen_hash:
            raise ValueError('Preparation changed in response to later coaching')
        return None

    calls = paired.Calls(out, approved_requests=18, order=ORDER,
        allowed_tasks=('COACHING', 'PRESESSION_PREPARATION'), normalize_wire=normalize_wire)
    calls.send = transport.urlopen
    dump(out/'protocol.json', dict(source=str(SOURCE.relative_to(ROOT)),
        source_sha256=sha256(SOURCE.read_bytes()).hexdigest(), source_details=protocol['source'],
        rights=protocol['rights'], past_end_ms=PAST_END, current_start_ms=CURRENT_START,
        moments=MOMENTS, order=ORDER, model='gpt-6.1-terra', coaching_effort='low',
        future_answer_first_at_ms=421000, no_reference_coaching_or_expected_answers_in_input=True,
        comparison='Identical raw sources and citation ability. Only Compile text or prepared pool differs.',
        measures=['Source fidelity', 'Contribution beyond current speech', 'Historical evidence changes help',
                  'Preparation opens a different usable investigation', 'Useful silence', 'Core validation'],
        limitations=['Text snapshots, not continuing browser display or Soniox accuracy.',
                    'One actual math lesson; source machine-transcribed roles may be wrong.',
                    'No verified individual age, visible worksheet, parent uptake or learning outcome.']))
    protected = {p:sha256(p.read_bytes()).hexdigest() for p in (
        ROOT/'src/ede/governor.py', ROOT/'src/soniox_live.py')}
    os.environ['OPENAI_API_KEY'] = secret('OPENAI_API_KEY')
    os.environ['EDE_TIMEOUT_SECONDS'] = '90'
    try:
        with patch.object(transport, 'urlopen', calls.wire):
            provider = OpenAIReasoner(allow_paid_api=True, max_calls=1,
                prompt_path=ROOT/'src/family/compiler_prompt.txt', model='gpt-6.1-terra',
                reasoning_effort='low', max_output_tokens=6000, output_schema=COMPILER_SCHEMA)
            calls.wrap(provider, 'COMPILE', 0)
            job = repo.claim_job(FAMILY)
            if job is None or job['scope'] != 'session:'+PAST_SESSION:
                raise ValueError('Expected exactly the earlier source scope')
            inputs = repo.job_input(job)
            compiler = LLMCompiler(provider=provider)
            compiled = compiler.compile(inputs)
            repo.publish(job, prepare_output(compiled, inputs, FAMILY+':'+job['scope']), compiler.mode)
            pack = service.pack(CHILD, 'area square eighteen multiply', parent_id=PARENT)
            if not pack['records']:
                raise ValueError('No valid Compile context; do not fabricate one')
            dump(out/'compiled-context.json', pack)
            preparation_packet = prepare_input(protocol, pack)
            dump(out/'preparation-input.json', preparation_packet)
            provider = OpenAIReasoner(allow_paid_api=True, max_calls=1,
                model='gpt-6.1-terra', reasoning_effort='medium')
            calls.wrap(provider, 'PREPARE', 0)
            material = provider.request(preparation_packet, prompt=PREPARATION_PROMPT,
                output_schema=PREPARATION_SCHEMA, max_output_tokens=4000, task='PRESESSION_PREPARATION')
            pool = material_from_output(material)
            frozen_hash = digest(pool)
            dump(out/'frozen-preparation.json', dict(material=pool, sha256=frozen_hash,
                frozen_before_all_coaching=True, cutoff_ms=PAST_END))
            snapshots = {name:snapshot(protocol, pack, cutoff) for name, cutoff in MOMENTS}
            for name, value in snapshots.items():
                dump(out/(name+'-snapshot.json'), value)
            for task, moment, arm, sample in CELLS:
                value = deepcopy(snapshots[moment])
                if arm == 'RAW':
                    value['family_context'] = []
                options = pool if arm == 'PREPARED' else []
                coach = PoolReasoner(options, allow_paid_api=True, max_calls=1,
                    model='gpt-6.1-terra', reasoning_effort='low', context_enabled=True,
                    enable_search=False, deep_nudges=False, evidence_review=False)
                label = f'{task}:{moment}:{arm}:{sample}'
                item = paired.coaching_trial(value, coach, calls, out, label, sample)
                item.update(comparison=task, moment=moment, condition=arm)
                result['responses'].append(item)
                dump(out/'progress.json', result)
                if not item['model_response_received'] or item['provider_error']:
                    raise ValueError('Stop on provider error; no retries')
            result['status'] = 'COMPLETED'
    except Exception as error:
        result['status']='FAILED'
        result['errors'].append(type(error).__name__+': '+str(error))
        raise
    finally:
        result['attempts'] = len(calls.value['attempts'])
        result['wire_requests'] = len(calls.sent)
        result['soniox_governor_unchanged'] = all(sha256(p.read_bytes()).hexdigest()==v
                                                   for p,v in protected.items())
        dump(out/'result.json', result)
        service.close()
        repo.close()


def continue_preparation(previous, out):
    """Use the seven unspent cells after an interrupted first prep cell.

    Earlier actual generations are never regenerated. Frozen Compile and prep
    are reused, not earlier coaching cards. A separate seven-call ledger is
    allocated from the original eighteen; the interrupted call still counts.
    """
    previous, out = Path(previous), Path(out)
    ledger = read(previous/'request-budget.json')
    if len(ledger['attempts']) != 11 or ledger['approved_requests'] != 18:
        raise ValueError('Expected the recorded eleven attempts, including one interrupted call')
    if (out/'result.json').exists():
        raise ValueError('Never overwrite actual results')
    protocol = read(SOURCE)
    pack = read(previous/'compiled-context.json')
    frozen = read(previous/'frozen-preparation.json')
    pool = frozen['material']
    if digest(pool) != frozen['sha256']:
        raise ValueError('Prepared material changed')
    cells = CELLS[9:]
    order = tuple(f'{task}:{moment}:{arm}:{sample}' for task,moment,arm,sample in cells)
    baselines = {}

    def normalize_wire(body, row):
        _, moment, arm, _ = row['arm'].split(':')
        material = body['input'].pop('prepared_investigations')
        if material != dict(available=pool if arm=='PREPARED' else [], already_offered=[]):
            raise ValueError('Unexpected prepared material')
        if moment in baselines and baselines[moment] != body:
            raise ValueError('Wire differs outside the optional prepared pool')
        baselines[moment] = deepcopy(body)
        return None

    calls = paired.Calls(out,approved_requests=7,order=order,
        allowed_tasks=('COACHING',),normalize_wire=normalize_wire)
    calls.send=transport.urlopen
    os.environ['OPENAI_API_KEY']=secret('OPENAI_API_KEY')
    os.environ['EDE_TIMEOUT_SECONDS']='90'
    result=dict(status='RUNNING',responses=[],errors=[],
        previous=str(previous),allocation='Seven remaining from the original 18. No retry of interrupted cell.',
        snapshot_change='Search-disabled initialization diagnostics now match Engine before dispatch.')
    try:
        snapshots={name:snapshot(protocol,pack,cutoff) for name,cutoff in MOMENTS}
        for name,value in snapshots.items():dump(out/(name+'-snapshot.json'),value)
        with patch.object(transport,'urlopen',calls.wire):
            for task,moment,arm,sample in cells:
                coach=PoolReasoner(pool if arm=='PREPARED' else [],allow_paid_api=True,max_calls=1,
                    model='gpt-6.1-terra',reasoning_effort='low',context_enabled=True,
                    enable_search=False,deep_nudges=False,evidence_review=False)
                label=f'{task}:{moment}:{arm}:{sample}'
                item=paired.coaching_trial(deepcopy(snapshots[moment]),coach,calls,out,label,sample)
                item.update(comparison=task,moment=moment,condition=arm)
                result['responses'].append(item)
                dump(out/'progress.json',result)
                if not item['model_response_received'] or item['provider_error']:
                    raise ValueError('Stop on provider error; no retries')
        result['status']='COMPLETED'
    except Exception as error:
        result['status']='FAILED';result['errors'].append(type(error).__name__+': '+str(error))
        raise
    finally:
        result['attempts']=len(calls.value['attempts'])
        result['wire_requests']=len(calls.sent)
        dump(out/'result.json',result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--allow-paid-api', action='store_true')
    parser.add_argument('--prepared-from', type=Path)
    args=parser.parse_args()
    if not args.allow_paid_api:
        parser.error('Fresh paid-call approval and an 18-request ledger are required')
    if args.prepared_from:
        continue_preparation(args.prepared_from,args.out)
    else:
        run(args.out)
