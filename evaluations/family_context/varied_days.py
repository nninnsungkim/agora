"""Exercise family memory over different days using fictional English dialogue."""
import argparse
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from evaluations.speech_pilot.fixed_coach import FrozenSpeech, dump, read
from evaluations.speech_pilot.run import secret
from src.ede import reasoner as transport
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.references import pack_turn_references, restore_turn_references
from src.ede.reasoner import ProviderError
from src.family.compiler import LLMCompiler
from src.family.repository import Repository, ref
from src.family.service import FamilyService
from src.session_starters import SessionWorkshop
from tests.test_family_voice import native_event


DATA = Path(__file__).with_suffix('.json')
MODEL = 'gpt-6.1-terra'
LIMIT = 24


class Ledger:
    """Reserve before dispatch and verify the exact outbound body without headers."""
    def __init__(self, out, *, limit=LIMIT):
        self.out = out
        self.path = out / 'request-budget.json'
        self.value = dict(approved_requests=limit, attempts=[])
        self.stage = None
        self.packet = None
        self.transport_error = None
        self.send = transport.urlopen
        dump(self.path, self.value)

    def wrap(self, provider, component):
        request = provider.request

        def audited(packet, **options):
            attempts = self.value['attempts']
            if self.transport_error:
                raise ProviderError(self.transport_error)
            if len(attempts) >= self.value['approved_requests']:
                raise ProviderError('EVALUATION_BUDGET_EXHAUSTED')
            row = dict(attempt=len(attempts) + 1, stage=self.stage, component=component,
                       task=options.get('task', 'COACHING'), status='RESERVED_BEFORE_TRANSPORT',
                       transport_attempted=False)
            attempts.append(row)
            dump(self.path, self.value)
            self.packet = deepcopy(packet)
            start = perf_counter()
            try:
                result = request(packet, **options)
                row['status'] = 'COMPLETED'
                dump(self.out / f"request-{row['attempt']:02d}-output.json",
                     dict(output=result, telemetry=provider.telemetry[-1]))
                return result
            except Exception as error:
                row.update(status='FAILED_COUNTS_AGAINST_LIMIT', error=str(error))
                failure = provider.telemetry[-1] if row['transport_attempted'] and provider.telemetry else {}
                if str(error) in ('PROVIDER_CONNECTION_ERROR', 'PROVIDER_HTTP_401', 'PROVIDER_HTTP_403',
                                  'PROVIDER_HTTP_404', 'PROVIDER_HTTP_429'):
                    self.transport_error = str(error)
                    row['provider_error_code'] = failure.get('provider_error_code')
                raise
            finally:
                row['elapsed_ms'] = round(1000 * (perf_counter() - start))
                dump(self.path, self.value)
                print(json.dumps(row), flush=True)

        provider.request = audited

    def wire(self, request, **options):
        row = self.value['attempts'][-1]
        assert request.full_url == 'https://api.openai.com/v1/responses'
        assert row['status'] == 'RESERVED_BEFORE_TRANSPORT' and not row['transport_attempted']
        body = json.loads(request.data)
        wire = json.loads(body['input'])
        _, decoder = pack_turn_references(self.packet)
        assert body['store'] is False
        assert wire == self.packet or restore_turn_references(wire, decoder) == self.packet
        dump(self.out / f"request-{row['attempt']:02d}-wire.json", body)
        row['transport_attempted'] = True
        dump(self.path, self.value)
        return self.send(request, **options)


class SourceSummaryFixture:
    mode = 'AUTHORED_SUMMARY_FOR_WIRING'

    def compile(self, packet):
        sources = packet['sources']
        return dict(entities=[], links=[], supersedes=[], claims=[dict(
            subject_id=None, entity_id=None, kind='SESSION_SUMMARY', basis='OBSERVED',
            source_refs=[ref(source) for source in sources],
            text=' '.join(source['text'] for source in sources), valid_from=None, valid_to=None)])


def stage(ledger, name):
    if ledger:
        ledger.stage = name


def open_service(repo, fid, compiler):
    return FamilyService(repo, fid, family_voice=True, transcribe=FrozenSpeech({}), compiler=compiler)


def play(family, child, item, *, end, ordinal=1):
    app = family.rehearsal
    with patch('src.family.repository.now', return_value=item['date'] + 'T18:00:00+00:00'):
        sid = app.begin_context(dict(child_id=child, topic=item['topic'], input_kind='ADULT_AUDIO',
                                     adult_script_consent=True, child_assent=True,
                                     share_recording_transcript=False))['session_id']
    clock = [0]
    app.now = lambda: clock[0]
    for index, (role, wording) in enumerate(item['turns'], 1):
        token = f"{item.get('id', 'probe')}-{ordinal}-{index}"
        event = native_event(sid, token, wording, role)
        start = clock[0] + 350
        duration = max(700, len(event['word_timings']) * 310)
        event.update(start_ms=start, end_ms=start + duration)
        for offset, word in enumerate(event['word_timings']):
            word.update(start_ms=start + offset * 310, end_ms=start + offset * 310 + 300)
        partial = dict(event, event_id=token + '-partial', event_type='TRANSCRIPT_PARTIAL',
                       text=wording.split()[0], end_ms=start + 300, word_timings=event['word_timings'][:1])
        clock[0] = start + 300
        app.ingest(sid, partial, include_diagnostics=False)
        clock[0] = event['end_ms'] + 50
        final = dict(event, event_id=token + '-final', transcript_version=2)
        app.ingest(sid, final, include_diagnostics=False)
        assert app.ingest(sid, final, include_diagnostics=False)['duplicate_event']
    if end:
        app.control(sid, 'end')
    return sid


def checkpoint(family, child, probe, histories, ledger, reasoner, label, *, control=False):
    app = family.rehearsal
    shelf = open_service(family.repo, family.family_id, family.worker.compiler)
    try:
        if reasoner:
            shelf.rehearsal.session_starters = SessionWorkshop(reasoner.provider)
        source_context = shelf._starter_context(child, probe['prompt'])
        feed = shelf.recommend_starters(child)
        recommendation = None
        if reasoner:
            stage(ledger, label + '-recommendation')
            try:
                recommendation = shelf.generate_starters(dict(
                    child_id=child, prompt=probe['prompt'], request_id=label + '-invitation'))
            except ValueError as error:
                recommendation = dict(error=str(error))
    finally:
        shelf.close()

    app.refresh_context()
    snapshot = app.engine.state.snapshot(app.now())
    evidence = {row['id']: row for row in snapshot['historical_evidence']}
    expected_sessions = {item['session_id']: name for name, item in histories.items()}
    sources = {row['id']: row for row in family.library()['sources']}
    assert all(row['id'] in sources and sources[row['id']]['revision'] == row['revision']
               and sources[row['id']]['text'] == row['text'] for row in evidence.values())
    for record in [*source_context, *snapshot['family_context']]:
        for reference in record['source_refs']:
            source = sources[reference['source_id']]
            assert source['revision'] == reference['revision']
            assert source['session_id'] in expected_sessions
            assert source['session_id'] != histories.get('sibling', {}).get('session_id')
    by_session = lambda ids: dict(Counter(expected_sessions[sources[key]['session_id']] for key in ids))
    recommendation_sessions = by_session({r['source_id'] for row in source_context for r in row['source_refs']})
    coaching_sessions = by_session(evidence)

    def decide(name, with_history):
        state = deepcopy(app.engine.state)
        # Preserve state version, current turns, roles, and timing in both arms.
        if not with_history:
            state.family_context = []
            state.context_source_manifest = []
            state.historical_evidence = []
        evaluator = Engine(state, reasoner)
        policy = state.snapshot(app.now())
        stage(ledger, label + name)
        candidate = evaluator.prepare_snapshot(policy)
        decision = evaluator.commit(candidate, app.now())
        return dict(guidance=candidate['reasoning'].get('guidance'), decision=decision['decision'],
                    reasons=decision['reason_codes'], error=candidate.get('error'),
                    validation_error=candidate.get('validation_error'),
                    context_source_ids=candidate['reasoning']['safeguards'].get('context_source_ids', []))

    return dict(recommendation_context=source_context, recommendation_sessions=recommendation_sessions,
                coaching_context=snapshot['family_context'], coaching_evidence=list(evidence.values()),
                coaching_sessions=coaching_sessions, feed=feed, recommendation=recommendation,
                coaching=decide('-coach', True) if reasoner else None,
                without_history=decide('-coach-no-history', False) if control else None)


def run(out, *, paid=False):
    out.mkdir(parents=True, exist_ok=False)
    families = read(DATA)['families']
    result = dict(mode='LIVE_MODELS_ON_FICTIONAL_TEXT' if paid else 'OFFLINE_WIRING',
                  source_sha256=sha256(DATA.read_bytes()).hexdigest(), families={})
    ledger = Ledger(out) if paid else None
    if paid:
        os.environ['OPENAI_API_KEY'] = secret('OPENAI_API_KEY')
        os.environ['EDE_MODEL'] = MODEL
        compiler = LLMCompiler(allow_paid_api=True, max_calls=LIMIT)
        reasoner = GuidedReasoner(allow_paid_api=True, max_calls=LIMIT, model=MODEL, reasoning_effort='low',
                                  context_enabled=True, enable_search=False, deep_nudges=False, evidence_review=False)
        ledger.wrap(compiler.provider, 'compiler')
        ledger.wrap(reasoner.provider, 'session_and_coach')
    else:
        compiler, reasoner = SourceSummaryFixture(), None

    def compile_session(family, sid, name):
        stage(ledger, name)
        scope = 'session:' + sid
        pending = [row['scope'] for row in family.library()['jobs']
                   if row['status'] in ('PENDING', 'RETRY')]
        if pending != [scope]:
            raise RuntimeError('Unexpected compile work; the evaluation does not retry failed jobs.')
        assert family.worker.run_once()
        job = next(row for row in family.library()['jobs'] if row['scope'] == scope)
        return dict(status=job['status'], error=job['error'])

    with TemporaryDirectory(prefix='agora-fictional-families-') as folder, patch(
            'src.ede.reasoner.urlopen', ledger.wire if ledger else no_network):
        url = 'sqlite:///' + (Path(folder) / 'family.db').as_posix()
        for index, case in enumerate(families):
            fid = 'varied-' + case['id']
            child = fid + '-child'
            repo = Repository(url, initialize=index == 0)
            family = open_service(repo, fid, compiler)
            row = result['families'][case['id']] = dict(history={}, checkpoints={})
            history = row['history']
            try:
                family.onboard(dict(context_consent_active=True, parent_name=case['parent'],
                                    child_name=case['child'], child_id=child))
                if case.get('sibling'):
                    repo.add_person(fid, 'CHILD', case['sibling'], fid + '-sibling')
                for entry in case['history']:
                    sid = play(family, fid + '-sibling' if entry.get('sibling') else child, entry, end=True)
                    history[entry['id']] = dict(session_id=sid, date=entry['date'], turns=len(entry['turns']),
                                                job=compile_session(family, sid, case['id'] + '-' + entry['id'] + '-compile'))
                saved = family.library()['sources']
                assert len(saved) == sum(h['turns'] for h in history.values())
                assert all(source['occurred_at'][:10] == next(h['date'] for h in history.values()
                           if h['session_id'] == source['session_id']) for source in saved)
                for entry in case['history']:
                    expected = [tuple(turn) for turn in entry['turns']]
                    actual = [(s['data']['speaker'], s['text']) for s in sorted(
                        (s for s in saved if s['session_id'] == history[entry['id']]['session_id']),
                        key=lambda s: s['occurred_at'])]
                    assert actual == expected
                for earlier in families[:index]:
                    earlier_id = 'varied-' + earlier['id']
                    foreign = repo.listing(earlier_id)['sources'][0]
                    assert foreign['id'] not in {source['id'] for source in saved}
                    try:
                        repo.source(fid, foreign['id'])
                    except ValueError:
                        pass
                    else:
                        raise AssertionError('Cross-family source readable')
                family.close()
                repo.close()
                repo = Repository(url)
                family = open_service(repo, fid, compiler)
                assert family.library()['sources'] == saved
                row['restart_preserved_sources'] = len(saved)

                probe = case['probe']
                play(family, child, probe, end=False)
                row['checkpoints']['original'] = checkpoint(
                    family, child, probe, history, ledger, reasoner, case['id'] + '-original',
                    control=bool(reasoner and case['id'] != 'ortiz'))
                if change := case.get('correction'):
                    sid = history[change['session']]['session_id']
                    target = next(source for source in saved if source['external_key']
                                  == f"{sid}:{change['session']}-1-{change['turn']}")
                    updated = family.note(dict(record_id=target['id'], revision=target['revision'], text=change['text']))
                    assert updated['revision'] == target['revision'] + 1 and updated['occurred_at'] == target['occurred_at']
                    row['correction'] = dict(before=ref(target), after=ref(updated),
                                             job=compile_session(family, sid, 'reed-correction-compile'))
                    fixed = row['checkpoints']['corrected'] = checkpoint(
                        family, child, probe, history, ledger, reasoner, 'reed-corrected')
                    assert target['text'] not in json.dumps(fixed)
                    family.erase(dict(record_id=updated['id'], revision=updated['revision']))
                    row['deletion'] = compile_session(family, sid, 'reed-deletion-compile')
                    deleted = row['checkpoints']['deleted'] = checkpoint(
                        family, child, probe, history, ledger, reasoner, 'reed-deleted')
                    assert updated['id'] not in json.dumps(deleted)
                    assert updated['text'] not in json.dumps(deleted)
                if index + 1 == len(families):
                    row['withdrawal'] = family.onboard(dict(context_consent_active=False))
                    assert not family.library()['sources'] and not family.library()['claims']
                    assert not family.rehearsal.engine
            finally:
                family.close()
                repo.close()
                dump(out / 'result.json', result)
    result['model_transport_count'] = len(ledger.value['attempts']) if ledger else 0
    dump(out / 'result.json', result)
    return result


def no_network(*args, **kwargs):
    raise AssertionError('Unexpected network request in offline evaluation')


def inspect_wire(out):
    """Audit the saved outbound packets independently of the model's citations."""
    out = Path(out)
    result = read(out / 'result.json')
    ledger = read(out / 'request-budget.json')
    fixture = {row['id']: row for row in read(DATA)['families']}
    assert result['source_sha256'] == sha256(DATA.read_bytes()).hexdigest()
    assert ledger['approved_requests'] == LIMIT and len(ledger['attempts']) <= LIMIT
    recorded = {}
    checks = {}
    for row in ledger['attempts']:
        if not row['transport_attempted']:
            continue
        body = read(out / f"request-{row['attempt']:02d}-wire.json")
        assert body['store'] is False and body['model'] == MODEL
        packet = json.loads(body['input'])
        recorded[row['stage']] = packet
        fid, phase, purpose = row['stage'].split('-', 2)
        if row['component'] == 'compiler':
            continue
        probe = fixture[fid]['probe']
        checkpoint = result['families'][fid]['checkpoints'][phase]
        if purpose == 'recommendation':
            expected = [{key: record[key] for key in ('record_kind', 'text', 'basis')}
                        for record in checkpoint['recommendation_context']]
            assert packet.get('child_context', []) == expected and packet['parent_request'] == probe['prompt']
        else:
            actual_turns = [(turn['speaker'], turn['text']) for turn in packet['session_evidence']]
            assert actual_turns == [tuple(turn) for turn in probe['turns']]
            expected = {row['id']: row for row in checkpoint['coaching_evidence']}
            evidence = packet.get('historical_evidence', [])
            if purpose == 'coach-no-history':
                assert not evidence and not packet['family_context']
            else:
                assert {entry['id'] for entry in evidence} == set(expected)
                assert all(entry['text'] == expected[entry['id']]['text'] for entry in evidence)
        checks[row['stage']] = 'EXACT'
    history_keys = {'family_context', 'context_source_manifest', 'historical_evidence'}
    for name, packet in recorded.items():
        if not name.endswith('-coach-no-history'):
            continue
        matched = recorded[name.removesuffix('-no-history')]
        assert {k: v for k, v in packet.items() if k not in history_keys} == {
            k: v for k, v in matched.items() if k not in history_keys}
    return checks


def recheck_compiler(previous):
    """Spend the one remaining request on the archived role-attribution failure."""
    previous = Path(previous)
    prior = read(previous / 'request-budget.json')
    if prior['approved_requests'] != LIMIT or len(prior['attempts']) != LIMIT - 1:
        raise ValueError('Expected one request remaining from the varied-days comparison.')
    if read(previous / 'result.json')['source_sha256'] != sha256(DATA.read_bytes()).hexdigest():
        raise ValueError('The archived requests used different dialogue.')
    old = next(row for row in prior['attempts'] if row['stage']=='ortiz-bus-compile')
    old_packet = json.loads(read(previous / f"request-{old['attempt']:02d}-wire.json")['input'])
    case = next(row for row in read(DATA)['families'] if row['id']=='ortiz')
    out = previous.parent / 'compiler-recheck'
    out.mkdir(exist_ok=False)
    ledger = Ledger(out, limit=1)
    os.environ['OPENAI_API_KEY'] = secret('OPENAI_API_KEY')
    os.environ['EDE_MODEL'] = MODEL
    compiler = LLMCompiler(allow_paid_api=True, max_calls=1)
    ledger.wrap(compiler.provider, 'compiler')
    with TemporaryDirectory() as folder, patch('src.ede.reasoner.urlopen', ledger.wire):
        repo = Repository('sqlite:///' + (Path(folder)/'fictional.db').as_posix(), initialize=True)
        family = open_service(repo, 'varied-ortiz', compiler)
        try:
            family.onboard(dict(context_consent_active=True, parent_name=case['parent'],
                                child_name=case['child'], child_id='varied-ortiz-child'))
            sid = play(family, 'varied-ortiz-child', case['history'][0], end=True)
            stage(ledger, 'ortiz-bus-compile-recheck')
            assert family.worker.run_once()
            current = json.loads(read(out / 'request-01-wire.json')['input'])
            turns = lambda packet: [(row['data']['speaker'], row['text'], row['occurred_at'])
                                    for row in packet['sources']]
            assert turns(old_packet) == turns(current)
            assert not current['reference_sources'] and not old_packet['reference_sources']
            assert all('input_kind' not in row['data'] for row in current['sources'])
            library = family.library()
            dump(out / 'result.json', dict(same_turns_roles_dates=True, archived_attempts=len(prior['attempts']),
                session_id=sid, job=library['jobs'][0], claims=library['claims']))
        finally:
            family.close()
            repo.close()


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--out', required=True, type=Path)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument('--paid', action='store_true')
    mode.add_argument('--audit', action='store_true')
    mode.add_argument('--recheck-compiler', action='store_true')
    options = cli.parse_args()
    if options.recheck_compiler:
        recheck_compiler(options.out)
    elif options.audit:
        dump(options.out / 'wire-checks.json', inspect_wire(options.out))
    else:
        run(options.out, paid=options.paid)
