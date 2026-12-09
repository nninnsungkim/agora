"""Small prefix-only practice/revision study. No microphone or production family store."""
import argparse
from contextlib import ExitStack
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

from src.coaching_cadence import CoachingCadence
from src.ede.guided_reasoner import GuidedReasoner
from src.family.repository import Repository
from src.family.service import FamilyService

CASES = json.loads(Path(__file__).with_name('planned_response_cases.json').read_text(encoding='utf-8'))
LIMITS = {'before': 4, 'after': 19, 'edits': 3, 'second': 1, 'recheck': 4}
STAGES = ('independent', 'stuck', 'addressed', 'pivot')


def write(path, data):
    pending = path.with_suffix('.tmp')
    pending.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    pending.replace(path)


class Capture:
    def __init__(self, original, folder, limit):
        self.original, self.folder, self.limit = original, folder, limit
        self.records = []
        self.label = None
        self.halted = False
        write(folder/'ledger.json', self.records)

    def __getattr__(self, key):
        return getattr(self.original, key)

    def request(self, packet, **options):
        if self.halted or len(self.records) >= self.limit:
            raise RuntimeError('Study has stopped or reached its registered cap')
        ix = len(self.records) + 1
        record = dict(number=ix, label=self.label, task=options['task'], state='RESERVED',
                      prompt_sha256=sha256(options['prompt'].encode()).hexdigest())
        self.records.append(record)
        write(self.folder/'ledger.json', self.records)
        write(self.folder/f'{ix:02d}-input.json', packet)
        try:
            out = self.original.request(packet, **options)
            write(self.folder/f'{ix:02d}-output.json', out)
            record['state'] = 'COMPLETED'
            return out
        except Exception as exc:
            record.update(state='FAILED_NO_RETRY', error=str(exc))
            if self.original.telemetry:
                telemetry = self.original.telemetry[-1]
                self.halted = (telemetry.get('error') in ('PROVIDER_HTTP_401','PROVIDER_HTTP_403','PROVIDER_HTTP_429','PROVIDER_CONNECTION_ERROR')
                               or telemetry.get('provider_error_code') in ('credit_balance_exhausted','insufficient_quota'))
            raise
        finally:
            if self.original.telemetry:
                record['telemetry'] = deepcopy(self.original.telemetry[-1])
            write(self.folder/'ledger.json', self.records)


def create_family(stack, coach):
    repo = Repository('sqlite:///:memory:', initialize=True)
    stack.callback(repo.close)
    family = FamilyService(repo, 'study', reasoner=coach)
    stack.callback(family.close)
    family.onboard(dict(context_consent_active=True, parent_name='Casey', child_name='Maya', child_id='child'))
    return family


def start(family, selection):
    plan = family.plans.save(dict(child_id='child', starter=dict(id=selection)))['plan']
    family.rehearsal.begin_context(dict(child_id='child', adult_script_consent=True,
                                starter=dict(id=plan['id']), input_kind='SYNTHETIC_TEXT'))
    return family.rehearsal.engine


def say(engine, index, at, speaker, text):
    engine.push(dict(turn_id=f't{index}', text=text, speaker=speaker, speaker_id=speaker.lower(),
        event_type='TRANSCRIPT_FINAL', start_ms=at-1200, end_ms=at-50, received_at_ms=at,
        asr_confidence=1, speaker_confidence=.40 if speaker=='OTHER' else 1,
        source='TIMED_TEXT', input_kind='SYNTHETIC_TEXT'))


def trial(case, coach, cap, folder, *, archived=None, replay_all=False):
    rows = []
    with ExitStack() as managed:
        family = create_family(managed, coach)
        if archived is None:
            engine = start(family, case['plan'])
        else:
            past = json.loads((archived/(case['id']+'.json')).read_text(encoding='utf-8'))
            # A targeted recheck restored the original clean WAIT at checkpoint
            # zero. Resolve its actual recorded input/output rather than generating.
            sources = [(archived, row) for row in past]
            if past[0]['archived_output'] and not past[0]['request_numbers']:
                origin = archived.parent/'after'
                original_rows = json.loads((origin/(case['id']+'.json')).read_text(encoding='utf-8'))
                sources[0] = (origin, original_rows[0])
            first_folder, first_row = sources[0]
            head = json.loads((first_folder/f"{first_row['request_numbers'][0]:02d}-input.json").read_text(encoding='utf-8'))
            with patch('src.iphone_experiment.uuid4',return_value=SimpleNamespace(hex=head['session_id'])):
                engine = start(family,case['plan'])
        cadence = CoachingCadence(opportunity_led=True)
        say(engine, 1, 2000, 'PARENT', case['opening'])
        assert not engine.state.learning_history
        for i, step in enumerate(case['steps']):
            if cap.halted:
                break
            who, words, expected = step if case.get('edge') else ('CHILD', *step)
            at = 20000 + i * 45000
            say(engine, i+2, at, who, words)
            snap = engine.state.snapshot(at)
            if engine.discussion_boundary:
                snap['discussion_boundary'] = deepcopy(engine.discussion_boundary)
            cadence.observe(snap['latest_turn'], snap['controls'], at)
            snap['delivery_policy'] = cadence.policy()
            assert all(t['end_ms'] <= at for t in snap['session_evidence'])
            cap.label = case['id'] + '/' + (case['id'] if case.get('edge') else STAGES[i])
            before = len(cap.records)
            started = perf_counter()
            cached = archived is not None and (replay_all or i==0)
            if cached:
                source_folder, saved = sources[i]
                if not replay_all and (saved['decision']!='WAIT' or saved['stack'] or saved['reviews']):
                    raise ValueError('First checkpoint is not a clean recorded WAIT.')
                entries = saved['request_numbers']
                if len(entries)!=1:
                    raise ValueError('This evidence replay expects one archived request per checkpoint.')
                prefix = source_folder/f'{entries[0]:02d}-input.json'
                raw = json.loads((source_folder/f'{entries[0]:02d}-output.json').read_text(encoding='utf-8'))
                original = json.loads(prefix.read_text(encoding='utf-8'))
                def playback(packet, **kwargs):
                    compare = lambda p: [(t['turn_id'], t['speaker'], t['text']) for t in p['session_evidence']]
                    assert compare(packet) == compare(original)
                    assert packet['session_id'] == original['session_id']
                    return deepcopy(raw)
                with patch.object(cap, 'request', side_effect=playback):
                    candidate = engine.prepare_snapshot(snap)
                elapsed = saved['elapsed_to_server_decision_ms']
            else:
                candidate = engine.prepare_snapshot(snap)
                elapsed = round(1000*(perf_counter()-started))
            response = engine.commit(candidate, at+elapsed)
            cadence.finish(response, at+elapsed)
            if response.get('issued'):
                # Controlled ACK feeds exposure history to the next checkpoint;
                # only the separate Windows runs measure actual screen display.
                engine.acknowledge_render(response['display_id'], at+elapsed+1)
            stack = engine.presentation(at+elapsed+1)['guidance_stack']
            rows.append(dict(label=cap.label, speaker=who, child_or_parent_words=words,
                received_at_ms=at, expectation=expected, decision=response['decision'],
                session_phase=family.rehearsal.phase, paused=engine.state.controls['paused'],
                child_wants_stop=engine.state.controls['child_wants_stop'],
                reason_codes=response['reason_codes'], validation_error=candidate.get('validation_error'),
                error=candidate.get('error'), elapsed_to_server_decision_ms=elapsed,
                request_numbers=list(range(before+1,len(cap.records)+1)), archived_output=cached,
                metadata_issues=response.get('metadata_issues', []),
                guidance=response.get('guidance'), stack=stack,
                reviews=[r for item in engine.state.learning_history for r in item.get('reviews',[])],
                updates=candidate.get('stack_updates'), selected=candidate.get('prepared_investigation_id'),
                evidence_ids=[t['turn_id'] for t in snap['session_evidence']]))
            write(folder/(case['id']+'.json'),rows)
    return rows


def edits(coach, cap, folder, *, feed_second=False):
    from src.session_starters import SessionWorkshop
    with ExitStack() as managed:
        family = create_family(managed, coach)
        family.rehearsal.session_starters = SessionWorkshop(cap)
        if feed_second:
            choices = family.recommend_starters('child')['items']
            write(folder/'initial-feed.json',choices)
            index = 1
            cases = [('five-minutes', choices[index]['id'], 'Five minutes and only paper.')]
        else:
            cap.label = 'create/actual-parent-brief'
            generation = family.generate_starters(dict(child_id='child',prompt='Something about space',request_id='study-original'))
            choices = generation['candidates']
            write(folder/'generated.json', generation)
            index = 1 if len(choices)>1 else 0
            cases = [('five-minutes', choices[index]['item']['id'], 'Five minutes and only paper.'),
                     ('easier', 'LG205', 'Make it easier. Can we just talk it through without building anything?')]
        for label, selected, change in cases:
            cap.label = 'revise/'+label
            original = family.plans.save(dict(child_id='child',starter=dict(id=selected)))['plan']
            edit = family.plans.revise(dict(child_id='child',starter=dict(id=original['id']),text=change,
                                        request_id='study-'+label))['choices'][0]
            final = family.plans.save(dict(child_id='child',starter=dict(id=edit['id']),
                plan_id=original['plan_id'],expected_version=original['version']))['plan']
            app = family.rehearsal
            opened = app.begin_context(dict(child_id='child',adult_script_consent=True,
                                input_kind='SYNTHETIC_TEXT',starter=dict(id=final['id'])))
            say(app.engine,1,2000,'PARENT','What would you like to try?')
            packet = coach.build_context(app.engine.state.snapshot(2000))
            assert opened['session_brief'] == final['brief']
            write(folder/(label+'.json'), dict(change=change, selected_position=index+1 if label=='five-minutes' else None,
                initial=original, saved=final, live_brief=packet['session_brief'],
                live_routes=packet.get('prepared_investigations')))
            app.control(opened['session_id'],'end')


def main():
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument('mode', choices=[*LIMITS, 'audit'])
    arg.add_argument('folder',type=Path)
    arg.add_argument('--case',choices=[c['id'] for c in CASES])
    arg.add_argument('--archive',choices=['after','recheck'],default='after')
    arg.add_argument('--allow-paid-api',action='store_true')
    args = arg.parse_args()
    if args.mode != 'audit' and (args.mode=='recheck') != bool(args.case):
        arg.error('Choose one registered recheck case only for recheck mode.')
    if args.archive=='recheck' and (args.mode!='audit' or not args.case):
        arg.error('To audit a targeted recheck, name the case it recorded.')
    if args.mode=='audit':
        from .benchmark import NetworkFence
        args.folder.mkdir(parents=True,exist_ok=False)
        with NetworkFence() as fence, patch.dict('os.environ',{'OPENAI_API_KEY':'offline'}):
            coach = GuidedReasoner(allow_paid_api=True, enable_search=False, context_enabled=True)
            cap = coach.provider = Capture(coach.provider,args.folder,0)
            for case in CASES:
                if not args.case or case['id']==args.case:
                    trial(case,coach,cap,args.folder,archived=args.folder.parent/args.archive,replay_all=True)
        assert not fence.attempts
        return
    if not args.allow_paid_api:
        arg.error('Real model runs require --allow-paid-api.')
    # Enforce the common partition even when the optional fallback is needed.
    # The before/edits arms can run independently. Remaining modes are sequential.
    recorded = sum(len(json.loads(path.read_text(encoding='utf-8')))
                   for path in args.folder.parent.glob('*/ledger.json'))
    allowance = min(LIMITS[args.mode], 30-recorded)
    if allowance < 1:
        arg.error('No requests remain in this partition.')
    args.folder.mkdir(parents=True, exist_ok=False)
    coach = GuidedReasoner(allow_paid_api=True,max_calls=LIMITS[args.mode],enable_search=False,context_enabled=True)
    cap = coach.provider = Capture(coach.provider,args.folder,allowance)
    if args.mode in ('edits','second'):
        edits(coach,cap,args.folder,feed_second=args.mode=='second')
        return
    chosen = [args.case] if args.case else ['critical'] if args.mode=='before' else [c['id'] for c in CASES]
    for case in CASES:
        if case['id'] in chosen and not cap.halted:
            trial(case,coach,cap,args.folder,archived=args.folder.parent/'after' if args.mode=='recheck' else None)


if __name__=='__main__':
    main()
