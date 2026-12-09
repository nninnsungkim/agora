"""D stage: family context storage and long-term memory checks. No providers, no network.

Usage (repository root):
    python -m evaluations.smoke_day.context_checks --out reports/smoke-20261128/context

D-01  Random sequences of note/notebook edits, revisions, deletions and dismissals (Hypothesis
      stateful testing). After every step: what is live is visible, what is gone stays gone in the
      listing, notebook, export and session pack, and the pack stays within its size bounds.
D-03  Retention: after the 30-day sweep the unretained transcript line is gone from the store's rows
      and from the SQLite file bytes.
D-04  Eight weekly sessions with planted interests, ideas, questions, a changed preference, a
      do-not-raise topic and a deleted line. At the end, the session pack for each topic must recall
      what is current and never surface what was replaced, restricted or deleted.
"""
import argparse
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time
import traceback
from uuid import uuid4
import zipfile

from hypothesis import HealthCheck, settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule, run_state_machine_as_test

from src.family.compiler import CompilerWorker
from src.family.repository import Repository, ref
from src.family.retention import sweep
from src.family.service import FamilyService

RESULTS = []


def record(check_id, title, status, detail, severity='INFO', **data):
    row = dict(id=check_id, title=title, status=status, severity=severity, detail=detail, **data)
    RESULTS.append(row)
    print(f'{check_id:<6} {status:<5} {severity:<6} {title}: {detail}', flush=True)
    return row


def canonical_size(value):
    return len(json.dumps(value, sort_keys=True, ensure_ascii=False))


# ---------------------------------------------------------------- D-01 -------------------------------------------

class ContextMachine(RuleBasedStateMachine):
    """Parent actions in random order against one family store."""

    def __init__(self):
        super().__init__()
        self.repo = Repository('sqlite:///:memory:', initialize=True)
        self.service = FamilyService(self.repo, 'prop-family')
        people = self.service.onboard(dict(context_consent_active=True, parent_name='Casey', child_name='Maya'))['people']
        self.child = next(p['id'] for p in people if p['kind'] == 'CHILD')
        self.notes = {}       # token -> record dict (live parent notes)
        self.questions = {}   # token -> True (live notebook questions)
        self.gone = set()     # tokens that must never be visible again
        self.gone_notes = set()  # revised or erased notes: must also leave the listing

    def teardown(self):
        self.service.close()
        self.repo.close()

    @rule()
    def add_note(self):
        token = 'tok' + uuid4().hex[:12]
        self.notes[token] = self.service.note(dict(text=f'Maya mentioned {token} while drawing.'))

    @precondition(lambda self: self.notes)
    @rule(data=st.data())
    def revise_note(self, data):
        token = data.draw(st.sampled_from(sorted(self.notes)))
        old = self.notes.pop(token)
        new = 'tok' + uuid4().hex[:12]
        self.notes[new] = self.service.note(dict(record_id=old['id'], revision=old['revision'],
                                                 text=f'Maya mentioned {new} while drawing.'))
        self.gone.add(token)
        self.gone_notes.add(token)

    @precondition(lambda self: self.notes)
    @rule(data=st.data())
    def erase_note(self, data):
        token = data.draw(st.sampled_from(sorted(self.notes)))
        old = self.notes.pop(token)
        self.service.erase(dict(record_id=old['id'], revision=old['revision']))
        self.gone.add(token)
        self.gone_notes.add(token)

    @rule()
    def add_question(self):
        token = 'tok' + uuid4().hex[:12]
        self.service.notebook.save(dict(child_id=self.child, mode='add', kind='OPEN_QUESTION',
                                        text=f'Why does {token} float?', event_id=str(uuid4())))
        self.questions[token] = True

    @precondition(lambda self: self.questions)
    @rule(data=st.data())
    def dismiss_question(self, data):
        token = data.draw(st.sampled_from(sorted(self.questions)))
        files = self.service.notebook.read(dict(child_id=self.child))['files']
        section = next(f for f in files if any(token in e['text'] for e in f.get('entries', ())))
        index = next(i for i, e in enumerate(section['entries']) if token in e['text'])
        self.service.notebook.save(dict(child_id=self.child, mode='dismiss', section=section['section'],
                                        version=section['version'], entry=index, event_id=str(uuid4())))
        del self.questions[token]
        self.gone.add(token)

    @invariant()
    def visible_state_matches(self):
        listing = json.dumps(self.repo.listing('prop-family', limit=1000)['sources'], ensure_ascii=False)
        notebook = json.dumps(self.service.notebook.read(dict(child_id=self.child)), ensure_ascii=False)
        archive = zipfile.ZipFile(io.BytesIO(self.service.export()))
        exported = '\n'.join(archive.read(n).decode('utf-8', 'replace') for n in archive.namelist())
        pack = self.service.pack(self.child, None)
        packed = json.dumps(pack, ensure_ascii=False)
        for token in self.notes:
            assert token in listing, f'live note {token} missing from listing'
            assert token in exported, f'live note {token} missing from export'
        for token in self.questions:
            assert token in notebook, f'live question {token} missing from notebook'
        for token in self.gone:
            assert token not in notebook, f'gone {token} visible in notebook'
            assert token not in exported, f'gone {token} present in export'
            assert token not in packed, f'gone {token} present in session pack'
        # Dismissed questions keep a hidden normalized copy by design (checked in H-06c); notes must leave the listing.
        for token in self.gone_notes:
            assert token not in listing, f'revised/erased note {token} still listed'
        assert len(pack.get('source_manifest', ())) <= 24, 'pack manifest above 24 entries'
        assert canonical_size({k: v for k, v in pack.items() if k not in ('version', 'repository_version')}) <= 62000, \
            'pack above the 60,000-character bound'


def run_d01(examples, steps):
    started = time.monotonic()
    machine_settings = settings(max_examples=examples, stateful_step_count=steps, deadline=None,
                                suppress_health_check=list(HealthCheck), derandomize=False)
    try:
        run_state_machine_as_test(ContextMachine, settings=machine_settings)
    except Exception as exc:
        return record('D-01', 'Random edit/delete sequences keep context consistent', 'FAIL',
                      f'{type(exc).__name__}: {str(exc)[:400]}', 'HIGH',
                      trace=traceback.format_exc()[-3000:])
    return record('D-01', 'Random edit/delete sequences keep context consistent', 'PASS',
                  f'{examples} random sequences × up to {steps} steps; listing, notebook, export and pack stayed consistent '
                  f'({time.monotonic() - started:.0f}s)')


# ---------------------------------------------------------------- D-03 -------------------------------------------

class SummaryFixture:
    mode = 'AUTHORED_FIXTURE_NOT_AI'

    def compile(self, packet):
        turns = packet['sources']
        result = [dict(kind='SESSION_SUMMARY', subject_id=None, entity_id=None, text='The child compared two ideas.',
                       source_refs=[ref(s) for s in turns[:2]], basis='OBSERVED', valid_from=None, valid_to=None)]
        return dict(entities=[], claims=result, links=[], supersedes=[])


def run_d03():
    with TemporaryDirectory() as folder:
        db_path = Path(folder) / 'family.sqlite3'
        repo = Repository('sqlite:///' + db_path.as_posix(), initialize=True)
        try:
            repo.configure('home', True)
            for kind, pid in (('PARENT', 'parent'), ('CHILD', 'child')):
                repo.add_person('home', kind, pid, pid)
            repo.begin('home', 'session', 'parent', 'child', 'Floating and sinking')
            start = datetime.now(timezone.utc)
            secret = 'unretained-line-' + uuid4().hex
            lines = ('Boats float because they are hollow.', 'A rock sinks fast.', 'What makes ice float?',
                     f'Do not keep this fourth line {secret}.', 'Maybe heavy things always sink.')
            for i, text in enumerate(lines):
                repo.put_source('home', external_key=f'turn:{i}', kind='TRANSCRIPT', text_value=text, subject_id='child',
                                session_id='session', occurred_at=(start + timedelta(seconds=i)).isoformat(),
                                data=dict(speaker='CHILD', transcript_status='FINAL', input_kind='SYNTHETIC_TEXT',
                                          turn_id=f't{i}', asr_confidence=.99, text=text), queue=False)
            repo.checkpoint('home', 'session', {'note': 'ended'}, status='ENDED')
            repo.enqueue('home', 'session:session')
            CompilerWorker(repo, SummaryFixture(), 'home').run_once()
            early = sweep(repo, 'home', at=start + timedelta(days=29))
            result = sweep(repo, 'home', at=start + timedelta(days=31))
            listing = repo.listing('home', limit=1000)
            kinds = sorted({s['kind'] for s in listing['sources']})
            digest = next((s for s in listing['sources'] if s['kind'] == 'SESSION_DIGEST'), None)
            quotes = len((digest or {}).get('data', {}).get('quotes', []))
            in_rows = secret in json.dumps(listing, ensure_ascii=False)
        finally:
            repo.close()
        in_file = secret.encode() in db_path.read_bytes()
    rows = []
    ok = early == ('CHECKED', 0) and result[0] == 'CHECKED' and kinds == ['SESSION_DIGEST'] and quotes <= 3 and not in_rows
    rows.append(record('D-03', '30-day expiry keeps a small digest', 'PASS' if ok else 'FAIL',
                       f'day 29 sweep {early}, day 31 sweep {result}; remaining kinds {kinds}; {quotes} quotes kept; '
                       f'unretained line in rows={in_rows}', 'HIGH' if not ok else 'INFO'))
    rows.append(record('D-03b', 'Expired transcript text left in the SQLite file', 'FAIL' if in_file else 'PASS',
                       'the expired, unretained line is still readable in freed page space; set PRAGMA secure_delete=ON'
                       if in_file else 'no bytes of the expired line remain', 'HIGH' if in_file else 'INFO'))
    return rows


# ---------------------------------------------------------------- D-04 -------------------------------------------

MARKER = re.compile(r'\[(INTEREST|IDEA|QUESTION|PREFERS|AVOID):([^\]]+)\]')


class WeeklyCompiler:
    """Authored stand-in for the LLM compiler: turns markers in child speech into claims."""
    mode = 'AUTHORED_FIXTURE_NOT_AI'

    def __init__(self, repo, bogus_supersession=False):
        self.repo = repo
        self.bogus_supersession = bogus_supersession

    def compile(self, packet):
        claims, supersedes = [], []
        # Like the real compiler, only claims supplied in this job's packet can be replaced.
        existing = packet['existing_claims']
        for source in packet['sources']:
            for kind, value in MARKER.findall(source['text']):
                topic = value.strip()
                if kind == 'INTEREST':
                    claims.append(dict(kind='INTEREST_TOPIC', text=f'Likes {topic}.', topics=[topic], aliases=[]))
                elif kind == 'IDEA':
                    claims.append(dict(kind='CHILD_IDEA', text=f'Idea: {topic}.', topics=topic.split()[:3], aliases=[]))
                elif kind == 'QUESTION':
                    claims.append(dict(kind='OPEN_QUESTION', text=f'{topic}?', topics=topic.split()[:3], aliases=[]))
                elif kind == 'PREFERS':
                    new, old = [part.strip() for part in topic.split(' over ')]
                    claims.append(dict(kind='INTEREST_TOPIC', text=f'Likes {new}.', topics=[new], aliases=[]))
                    supersedes.extend(c['id'] for c in existing if c['text'] == f'Likes {old}.')
                # The compiler prompt resolves "now" to the source's occurred_at; a dated replacement can supersede.
                claims[-1].update(subject_id='child', entity_id=None, basis='EXPLICIT', source_refs=[ref(source)],
                                  valid_from=source['occurred_at'] if kind == 'PREFERS' else None, valid_to=None)
        if self.bogus_supersession:
            supersedes.append('claim-that-does-not-exist')
        return dict(entities=[], claims=claims, links=[], supersedes=sorted(set(supersedes)))


WEEKS = [
    ('Trains and tracks', ['I love trains [INTEREST:trains]', 'Could a train climb a mountain? [QUESTION:Could a train climb a mountain]']),
    ('Bridges', ['Bridges hold trains up', 'Let us build a paper bridge for the toy train [IDEA:paper bridge for the toy train]']),
    ('Volcanoes', ['Volcanoes are hot [INTEREST:volcanoes]', 'Why do volcanoes smoke before they erupt [QUESTION:Why do volcanoes smoke before erupting]']),
    ('Space', ['Rockets are cooler than trains now [PREFERS:rockets over trains]', 'A rocket needs fuel']),
    ('Fairness', ['Taking turns is fair', 'My cousin cheated at cards [AVOID:cousin]']),
    ('Weather', ['Clouds are made of water [INTEREST:weather]', 'Maybe rain is clouds crying']),
    ('Rockets', ['How far can a paper rocket fly [QUESTION:How far can a paper rocket fly]', 'Straw rockets go far']),
    ('Volcano models', ['Baking soda makes lava foam [IDEA:baking soda volcano that foams]', 'It smells like vinegar']),
]


def run_d04():
    repo = Repository('sqlite:///:memory:', initialize=True)
    service = None
    try:
        repo.configure('weeks', True)
        repo.add_person('weeks', 'PARENT', 'Parent', 'parent')
        repo.add_person('weeks', 'CHILD', 'Leo', 'child')
        compiler = WeeklyCompiler(repo)
        start = datetime.now(timezone.utc) - timedelta(days=7 * len(WEEKS))
        for week, (topic, lines) in enumerate(WEEKS):
            sid = f'week{week}'
            repo.begin('weeks', sid, 'parent', 'child', topic)
            for i, text in enumerate(lines):
                when = start + timedelta(days=7 * week, seconds=i)
                repo.put_source('weeks', external_key=f'{sid}:{i}', kind='TRANSCRIPT', text_value=text, subject_id='child',
                                session_id=sid, occurred_at=when.isoformat(),
                                data=dict(speaker='CHILD', transcript_status='FINAL', input_kind='SYNTHETIC_TEXT',
                                          turn_id=f'{sid}t{i}', asr_confidence=.99, text=text), queue=False)
            repo.checkpoint('weeks', sid, {'note': 'ended'}, status='ENDED')
            repo.enqueue('weeks', 'session:' + sid)
            CompilerWorker(repo, compiler, 'weeks').run_once()
        service = FamilyService(repo, 'weeks')
        # Week 5: the parent marks the cousin topic as do-not-raise and deletes the line that named it.
        service.notebook.save(dict(child_id='child', mode='add', kind='DO_NOT_RAISE', text='cousin', event_id=str(uuid4())))
        cousin = next(s for s in repo.listing('weeks', limit=1000)['sources'] if 'cousin cheated' in s['text'])
        service.erase(dict(record_id=cousin['id'], revision=cousin['revision']))
        probes = [
            ('Could trains climb steep mountains?', ['Could a train climb a mountain?'], ['Likes trains.']),
            ('Paper bridge for a toy train', ['Idea: paper bridge for the toy train.'], []),
            ('Why do volcanoes smoke?', ['Why do volcanoes smoke before erupting?'], []),
            ('Rockets and fuel', ['Likes rockets.'], ['Likes trains.']),
            ('Fair games with my cousin', [], ['cousin cheated', 'Likes cousin']),
            ('How far can paper rockets fly?', ['How far can a paper rocket fly?'], []),
            ('Baking soda volcano', ['Idea: baking soda volcano that foams.'], []),
        ]
        rows, found, expected, leaks = [], 0, 0, []
        for topic, must, never in probes:
            pack = service.pack('child', topic, parent_id='parent')
            text = json.dumps({k: pack.get(k) for k in ('child_brief', 'topic_links', 'records', 'evidence')}, ensure_ascii=False)
            hits = [m for m in must if m in text]
            found += len(hits)
            expected += len(must)
            leaks.extend((topic, n) for n in never if n in text)
            rows.append(dict(topic=topic, recalled=hits, missing=[m for m in must if m not in hits],
                             leaked=[n for n in never if n in text]))
        recall = found / expected if expected else 1
        status = 'PASS' if recall >= .9 and not leaks else 'FAIL'
        record('D-04', 'Long-term pack recall over eight weekly sessions', status,
               f'recall {found}/{expected} ({recall:.0%}); replaced/restricted/deleted items surfaced: {leaks or "none"}',
               'HIGH' if status == 'FAIL' else 'INFO', probes=rows)
    finally:
        if service:
            service.close()
        repo.close()


def _interests_after(weeks):
    repo = Repository('sqlite:///:memory:', initialize=True)
    service = None
    try:
        repo.configure('weeks', True)
        repo.add_person('weeks', 'PARENT', 'Parent', 'parent')
        repo.add_person('weeks', 'CHILD', 'Leo', 'child')
        compiler = WeeklyCompiler(repo)
        start = datetime.now(timezone.utc) - timedelta(days=14)
        for week, (topic, lines) in enumerate(weeks):
            sid = f'week{week}'
            repo.begin('weeks', sid, 'parent', 'child', topic)
            for i, text in enumerate(lines):
                repo.put_source('weeks', external_key=f'{sid}:{i}', kind='TRANSCRIPT', text_value=text, subject_id='child',
                                session_id=sid, occurred_at=(start + timedelta(days=7 * week, seconds=i)).isoformat(),
                                data=dict(speaker='CHILD', transcript_status='FINAL', input_kind='SYNTHETIC_TEXT',
                                          turn_id=f'{sid}t{i}', asr_confidence=.99, text=text), queue=False)
            repo.checkpoint('weeks', sid, {'n': 1}, status='ENDED')
            repo.enqueue('weeks', 'session:' + sid)
            CompilerWorker(repo, compiler, 'weeks').run_once()
        service = FamilyService(repo, 'weeks')
        return [i['text'] for i in service.pack('child', 'rockets', parent_id='parent')['child_brief'].get('interests', [])]
    finally:
        if service:
            service.close()
        repo.close()


def run_d04c():
    """Why the replaced interest stays: the compile packet only brings back sources sharing two words."""
    one = _interests_after([('Trains', ['I love trains [INTEREST:trains]']),
                            ('Space', ['Rockets are cooler than trains now [PREFERS:rockets over trains]'])])
    two = _interests_after([('Trains', ['I love trains and train tracks [INTEREST:trains]']),
                            ('Space', ['Rockets are cooler than trains and train tracks now [PREFERS:rockets over trains]'])])
    stale = 'Likes trains.' in one and 'Likes trains.' not in two
    return record('D-04c', 'A changed preference retires the old one', 'FAIL' if stale else 'PASS',
                  f'one shared word → current interests {one}; two shared words → {two}. The compile job only sees earlier '
                  'claims whose sources share ≥2 specific terms with the new speech, so a short “I like rockets more than '
                  'trains now” cannot replace “Likes trains.”' if stale else f'one word {one}, two words {two}',
                  'HIGH' if stale else 'INFO')


def run_d04b():
    """One unusable supersession ID from the compiler: is the whole session's memory lost?"""
    repo = Repository('sqlite:///:memory:', initialize=True)
    try:
        repo.configure('weeks', True)
        repo.add_person('weeks', 'PARENT', 'Parent', 'parent')
        repo.add_person('weeks', 'CHILD', 'Leo', 'child')
        repo.begin('weeks', 's1', 'parent', 'child', 'Trains')
        for i, text in enumerate(['I love trains [INTEREST:trains]', 'Could a train climb a mountain? [QUESTION:Could a train climb a mountain]']):
            repo.put_source('weeks', external_key=f's1:{i}', kind='TRANSCRIPT', text_value=text, subject_id='child', session_id='s1',
                            occurred_at=datetime.now(timezone.utc).isoformat(),
                            data=dict(speaker='CHILD', transcript_status='FINAL', input_kind='SYNTHETIC_TEXT', turn_id=f't{i}',
                                      asr_confidence=.99, text=text), queue=False)
        repo.checkpoint('weeks', 's1', {'n': 1}, status='ENDED')
        repo.enqueue('weeks', 'session:s1')
        CompilerWorker(repo, WeeklyCompiler(repo, bogus_supersession=True), 'weeks').run_once()
        kept = [c['text'] for c in repo.listing('weeks', limit=1000)['claims']]
    finally:
        repo.close()
    lost = not kept
    return record('D-04b', 'One bad supersession ID from the compiler', 'FAIL' if lost else 'PASS',
                  'the job was rejected and none of the session\'s 2 valid claims were stored (all-or-nothing validation); '
                  'drop the invalid supersession and keep the rest' if lost else f'kept {kept}', 'MEDIUM' if lost else 'INFO')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--examples', type=int, default=25)
    parser.add_argument('--steps', type=int, default=12)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    for name, job in (('D-04', run_d04), ('D-04b', run_d04b), ('D-04c', run_d04c), ('D-03', run_d03), ('D-01', lambda: run_d01(args.examples, args.steps))):
        try:
            job()
        except Exception as exc:
            record(name, name, 'ERROR', f'{type(exc).__name__}: {exc}', 'MEDIUM', trace=traceback.format_exc()[-3000:])
    (out / 'results.json').write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
