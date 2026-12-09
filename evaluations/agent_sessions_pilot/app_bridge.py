"""Isolated production Companion in its existing synthetic-text mode, one case per process.

Only the testing controller writes input/<id>.json and consumes ack/<id>.json.
The parent uses the browser, the child receives conversation text, and only the
observer sees server/. No external ASR, search, compiler or synthetic coach.
"""
import argparse
from contextlib import ExitStack, closing
from functools import partial
from hashlib import sha256
import json
import os
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory
from threading import Lock, Thread
import time
from urllib.request import Request, urlopen
from uuid import uuid4

from src.ede.guided_reasoner import GuidedReasoner
from src.ede.reasoner import ProviderError
from src.family.companion import CompanionPilot
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import Handler, create_server


PEOPLE = dict(A=('Taylor', 'Sam'), B=('Avery', 'Robin'), C=('Morgan', 'Kit'))
ROOT = Path(__file__).resolve().parents[2]
LIMIT = 10


def millis():
    return time.time_ns() // 1_000_000


def write(path, obj):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)


class Recorder:
    def __init__(self, folder):
        self.folder = folder
        self.lock = Lock()
        self.charged = 0
        self.views = None

    def row(self, name, **data):
        with self.lock:
            self.append(name, data)

    def append(self, name, data):
        with (self.folder / (name + '.jsonl')).open('a', encoding='utf-8') as out:
            out.write(json.dumps(dict(unix_ms=millis(), **data), ensure_ascii=False) + '\n')
            out.flush()
            os.fsync(out.fileno())

    def meter(self, provider):
        request = provider.request
        def measured(packet, **options):
            task = options.get('task', 'COACHING')
            with self.lock:
                if self.charged >= LIMIT:
                    self.append('blocked', dict(task=task, code='TEST_ALLOWANCE_EXHAUSTED'))
                    raise ProviderError('CALL_BUDGET_EXHAUSTED')
                n = self.charged + 1
                self.append('calls', dict(n=n, status='RESERVED_BEFORE_SEND', task=task,
                    model=provider.model, effort=options.get('reasoning_effort') or provider.reasoning_effort,
                    max_output_tokens=options['max_output_tokens'],
                    prompt_sha256=sha256(options['prompt'].encode()).hexdigest(),
                    state_version=packet.get('state_version')))
                self.charged = n
            try:
                result = request(packet, **options)
            except Exception as exc:
                self.row('calls', n=n, task=task, status='FAILED', error=str(exc))
                raise
            self.row('calls', n=n, task=task, status='RETURNED', output=result)
            return result
        provider.request = measured

    def observe(self, path, incoming, status, data, app):
        # Read only the responses that the actual UI / input controller requested.
        if path == '/session/view':
            key = (data.get('state_version'), data.get('presentation', {}).get('revision'),
                   data.get('status', {}).get('decision'), data.get('verified_display_id'))
            if key == self.views and not data.get('verified_display_id'):
                return
            self.views = key
            selected = ('session_id', 'server_now_ms', 'state_version', 'presentation',
                        'guidance_stack', 'status', 'verified_display_id', 'delivery_cadence')
            self.row('views', route=path, status=status, data={k:data[k] for k in selected if k in data})
        elif path in ('/start','/events','/control','/guidance/rendered','/session/review',
                      '/family/plans/save','/family/plans/revise','/family/plans/open',
                      '/family/plans/list','/companion/reply'):
            self.row('actions', route=path, status=status, request=incoming,
                     response={k:v for k,v in data.items() if k!='diagnostics'})
            if path == '/control' and incoming.get('action')=='end' and data.get('ended'):
                row = app.context_service.repo.session(app.context_service.family_id, incoming['session_id'])
                self.row('actions', route='STORED_END', id=incoming['session_id'], status=row['status'])


def utterance(app, base, key, item):
    role, text = item['role'], item['text']
    if role not in ('PARENT','CHILD') or not isinstance(text,str) or not text.strip():
        raise ValueError('Need one spoken utterance and its actual role.')
    if app.phase != 'live' or app.input_kind != 'SYNTHETIC_TEXT':
        raise ValueError('No active text session.')
    now = max(0,app.now()-20)
    turn_id = uuid4().hex
    body = dict(schema_version='guided.turn.v1',session_id=app.engine.state.session_id,
                event_id=uuid4().hex,event_type='TRANSCRIPT_FINAL',turn_id=turn_id,transcript_version=1,
                speaker=role,speaker_id=role.lower(),role_source='MANUAL_INPUT',text=text,start_ms=now,
                end_ms=now,source='PARENT_ENTERED_TEXT',input_kind='SYNTHETIC_TEXT',timing_source='SYNTHETIC',
                asr_confidence=1,speaker_confidence=None,overlap_ms=None,word_timings=[])
    req = Request(base+'/events',data=json.dumps(body).encode(),headers={'Content-Type':'application/json','X-Agora-Key':key})
    with urlopen(req,timeout=15) as response:
        result=json.load(response)
    if result.get('turn',{}).get('turn_id') != turn_id:
        raise RuntimeError('Server did not acknowledge the submitted turn.')
    return dict(turn_id=turn_id,session_ms=now,unix_ms=millis(),ok=True)


def run(case, out, allow_paid):
    out=out.resolve()
    info=out/'server'
    info.mkdir(exist_ok=True, parents=True)
    # A second process or replay must never silently reset this case's cap.
    with (info/'run.lock').open('x') as f:
        f.write(str(os.getpid()))
    for folder in ('input','ack'):
        (out/folder).mkdir(exist_ok=True)
    recorder=Recorder(info)
    with ExitStack() as stack:
        tmp=Path(stack.enter_context(TemporaryDirectory(prefix='agora-synthetic-'+case+'-')))
        repo=stack.enter_context(closing(Repository('sqlite:///'+(tmp/'agent.db').as_posix(),initialize=True)))
        reasoner=None
        if allow_paid:
            if not os.environ.get('OPENAI_API_KEY') and os.name=='nt':
                import winreg
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as reg:
                    os.environ['OPENAI_API_KEY']=winreg.QueryValueEx(reg,'OPENAI_API_KEY')[0]
            reasoner=GuidedReasoner(allow_paid_api=True,max_calls=LIMIT,context_enabled=True,enable_search=False)
            recorder.meter(reasoner.provider)
        family=stack.enter_context(closing(FamilyService(repo,'agents-synthetic-'+case,reasoner=reasoner,
                                                         prepare_sessions=allow_paid)))
        app=family.rehearsal
        child_id='agent-child-'+case
        parent,child=PEOPLE[case]
        family.onboard(dict(context_consent_active=True,parent_name=parent,child_name=child,child_id=child_id))
        family.companion=CompanionPilot(family,child_id)
        key=token_hex(16)
        server=stack.enter_context(create_server('127.0.0.1',0,key,app))
        class LoggedHandler(Handler):
            def _dispatch_post(self, body, recording, recording_request):
                incoming=json.loads(body)
                if self.path=='/control' and incoming.get('action')=='end' and app.engine:
                    with app.engine.lock:
                        state=app.engine.state
                        write(info/'end-state.json',dict(session_id=state.session_id, session_ms=app.now(),
                            plan=state.session_brief, turns=state.turns, decisions=state.decisions,
                            display_history=state.display_history,presentation_events=state.presentation_events,
                            invalidations=state.invalidations))
                status,data=super()._dispatch_post(body,recording,recording_request)
                recorder.observe(self.path,incoming,status,data,app)
                return status,data
        server.RequestHandlerClass=partial(LoggedHandler,rehearsal=app,token=key)
        worker=Thread(target=server.serve_forever,kwargs={'poll_interval':.1},daemon=True)
        worker.start()
        stack.callback(worker.join,3)
        stack.callback(server.shutdown)
        base=f'http://127.0.0.1:{server.server_port}'
        address=base+'/library?companion=1#local-key='+key
        manifest=dict(case=case, family=[parent,child], started_unix_ms=millis(),
            implementation='Existing Family Companion synthetic-text session; actual Edge controlled separately',
            model=reasoner.provider.model if reasoner else None, effort=reasoner.provider.reasoning_effort if reasoner else None,
            cadence_ms=reasoner.delivery_interval_ms if reasoner else None, search=False, audio=False,
            product_call_cap=LIMIT if allow_paid else 0, retries=0, source_sha256={name:sha256((ROOT/name).read_bytes()).hexdigest()
                for name in ('src/ede/paced_coaching_prompt.txt','src/ede/guided_reasoner.py','src/ede/governor.py',
                             'src/soniox_live.py','src/iphone_experiment.py','web/library.js')})
        write(info/'run.json',manifest)
        write(out/'private.json',{'url':address})
        (out/'url.txt').write_text(address,encoding='utf-8')
        try:
            while not (out/'STOP').exists():
                for path in sorted((out/'input').glob('*.json')):
                    ack=out/'ack'/path.name
                    if ack.exists():
                        continue
                    try:
                        result=utterance(app,base,key,json.loads(path.read_text(encoding='utf-8-sig')))
                    except Exception as error:
                        result=dict(ok=False,error=str(error),unix_ms=millis())
                    write(ack,result)
                time.sleep(.15)
        finally:
            (out/'private.json').unlink(missing_ok=True)
            (out/'url.txt').unlink(missing_ok=True)
            write(info/'telemetry.json',reasoner.provider.telemetry if reasoner else [])


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('command',choices=['serve'])
    p.add_argument('--case',choices=PEOPLE,required=True)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--allow-paid',action='store_true')
    a=p.parse_args()
    run(a.case,a.out,a.allow_paid)
