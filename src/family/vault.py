"""Local Obsidian folder adapter. The database owns service records and revisions."""
from collections import defaultdict
from datetime import date
from hashlib import sha256
from pathlib import Path
import json
import os
import re
import stat
from threading import Event, RLock, Thread
from uuid import uuid4

from sqlalchemy import select

from .inquiry import project_markdown_lines, read_project, superseded_claims, valid_sources
from .models import claims, entities, inquiry_projects, jobs, links, sessions, sources, vault_connections
from .repository import ContextError, now, stable
from .vault_context import VAULT_ORIGIN


MANAGED = 'Little Agora'
GROUPS = ('Sessions', 'Children', 'Projects')
SAFE_ID = re.compile(r'[a-zA-Z0-9_-]{1,100}')


def safe_path(path):
    """Refuse links and Windows reparse points on paths the adapter traverses."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise OSError('Vault path is redirected')
    return info


def atomic_write(path, content):
    temporary = path.with_name('.agora-' + uuid4().hex + '.tmp')
    try:
        with temporary.open('x', encoding='utf-8', newline='\n') as stream:
            stream.write(content)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def md_text(text):
    # Preserve readable original words without interpreting speech as Markdown/HTML.
    return re.sub(r'([\\`*_{}\[\]<>#|!])',r'\\\1',text).replace('\r\n','\n').replace('\r','\n')


def fingerprint(info):
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns) if info else None


def frontmatter(markdown):
    lines = markdown.splitlines()
    if not lines or lines[0]!='---' or '---' not in lines[1:]:
        return ''
    return '\n'.join(lines[1:lines.index('---',1)])


def stated_date(markdown):
    match = re.search(r'^date: +[\'\"]?(\d{4}-\d{2}-\d{2})[\'\"]?\s*$',frontmatter(markdown),re.MULTILINE)
    try:
        return date.fromisoformat(match[1]).isoformat()+'T00:00:00+00:00' if match else None
    except ValueError:
        return None


def timestamp(milliseconds):
    value = max(0,int(milliseconds or 0))
    minutes, rest = divmod(value,60000)
    return f'{minutes:02}:{rest // 1000:02}.{rest % 1000:03}'


def note_id(group, identifier):
    if group not in GROUPS or not SAFE_ID.fullmatch(identifier):
        raise ContextError('INVALID_VAULT_NOTE_ID')
    return f'{group}/{identifier}.md'


class LocalVault:
    def __init__(self, repo, family, root, child):
        self.repo, self.family, self.child = repo, family, child
        self.root = Path(root).absolute()
        for path in reversed((self.root, *self.root.parents)):
            safe_path(path)
        if not self.root.is_dir() or not isinstance(child,str) or not SAFE_ID.fullmatch(child):
            raise ContextError('VAULT_FOLDER_AND_CHILD_REQUIRED')
        self.binding = stable(family,child,'local-vault',os.path.normcase(str(self.root.resolve())))
        self.marker = self.root / '.little-agora-vault'
        self.lock = RLock()
        self.stop_event = Event()
        self.worker = None
        self.live_session = lambda: False
        self.last_success = None
        self.status = 'WAITING_FOR_CONSENT'
        self.missing = set()
        self.projected_version = None
        with repo.transaction() as c:
            row = c.execute(select(vault_connections).where(vault_connections.c.family_id==family)).mappings().first()
            if row and row['binding_id'] != self.binding and row['enabled']:
                raise ContextError('DISABLE_EXISTING_VAULT_FIRST')
            if safe_path(self.marker):
                self._check_marker()
            elif row:
                raise ContextError('VAULT_MARKER_MISSING')
            else:
                inbox = self.root / 'Inbox'
                if safe_path(inbox) is None:
                    inbox.mkdir()
                if not inbox.is_dir():
                    raise ContextError('VAULT_INBOX_INVALID')
                with self.marker.open('x',encoding='utf-8') as stream:
                    stream.write(self.binding+'\n')
            if row is None:
                c.execute(vault_connections.insert().values(family_id=family,binding_id=self.binding,enabled=True))
            elif row['binding_id'] != self.binding:
                # A new folder after revocation must not strand the previous folder's deletion work.
                raise ContextError('USE_NEW_TEST_FAMILY_FOR_NEW_VAULT')

    def _check_marker(self):
        for path in reversed((self.root, *self.root.parents)):
            safe_path(path)
        if not safe_path(self.marker) or self.marker.read_text(encoding='utf-8').strip()!=self.binding:
            raise OSError('Vault marker is missing or changed')

    def info(self):
        return dict(status=self.status,last_success=self.last_success)

    def _inbox(self):
        inbox = self.root / 'Inbox'
        if not safe_path(inbox) or not inbox.is_dir():
            raise OSError('Inbox unavailable')
        files = {}
        for path in inbox.iterdir():
            if path.suffix.lower() != '.md' or path.name.startswith('.'):
                continue
            info = safe_path(path)
            if info is None:
                raise OSError('Inbox changed during scan')
            if not stat.S_ISREG(info.st_mode):
                continue
            with path.open('rb') as stream:
                data = stream.read(96004)
            if fingerprint(safe_path(path)) != fingerprint(info):
                raise OSError('Inbox changed during read')
            body = data.decode('utf-8-sig').strip()
            if not 1 <= len(body) <= 24000 or len(data) >= 96004:
                raise ContextError('INVALID_INBOX_MARKDOWN')
            key = path.name.casefold()
            if key in files:
                raise ContextError('VAULT_FILENAME_CONFLICT')
            files[key] = (path.name, body.replace('\r\n','\n'))
        return files

    def _import(self):
        files = self._inbox()
        prefix = f'vault:{self.binding}:'
        with self.repo.transaction() as c:
            self.repo._family(c,self.family)
            self.repo._person(c,self.family,self.child,'CHILD')
            rows = [dict(row) for row in c.execute(select(sources).where(sources.c.family_id==self.family,
                sources.c.external_key.startswith(prefix))).mappings()]
        active, generations = {}, defaultdict(int)
        for row in rows:
            path_hash, generation = row['external_key'][len(prefix):].split(':')
            generations[path_hash] = max(generations[path_hash],int(generation))
            if not row['deleted']:
                active[row['data']['vault_path'].casefold()] = row
        for key,(name,body) in files.items():
            old = active.get('inbox/'+key)
            digest = sha256(key.encode()).hexdigest()
            occurred_at = stated_date(body)
            philosophy = re.search(r'^kind: +[\'\"]?parenting-philosophy[\'\"]?\s*$', frontmatter(body), re.MULTILINE)
            kind = 'PHILOSOPHY' if philosophy else 'PARENT_NOTE'
            subject = stable(self.family,'owner') if philosophy else self.child
            metadata = dict(origin=VAULT_ORIGIN,vault_path='Inbox/'+name,basis='PARENT_REPORTED',
                            date_unknown=occurred_at is None,source_date=occurred_at)
            if old and old['text']==body and old['data']==metadata and old['subject_id']==subject and old['kind']==kind:
                continue
            self.repo.put_source(self.family,external_key=old['external_key'] if old else
                f'{prefix}{digest}:{generations[digest]+1}',text_value=body,kind=kind,subject_id=subject,
                expected_revision=old['revision'] if old else None,
                occurred_at=occurred_at or (old['occurred_at'] if old else None),data=metadata)
        absent = active.keys() - {'inbox/'+key for key in files}
        for key in absent & self.missing:
            old = active[key]
            self.repo.erase_source(self.family,old['id'],old['revision'])
        self.missing = absent

    def _directory(self, group, create):
        output = self.root / MANAGED
        for path in (output,output / group):
            if safe_path(path) is None:
                if not create:
                    return None
                path.mkdir()
            if not path.is_dir():
                raise OSError('Vault output is not a directory')
        return output / group

    def _owned(self,path):
        info = safe_path(path)
        if not info or not stat.S_ISREG(info.st_mode):
            return False
        with path.open('rb') as stream:
            return stream.read(len(self._header)) == self._header.encode()

    @property
    def _header(self):
        return f'---\nla_vault: {self.binding}\n'

    def _note(self, kind, identifier, child, day, body, tags, source_versions=()):
        revision_input = json.dumps([kind,identifier,child,day,body,tags,source_versions],ensure_ascii=False)
        revision = sha256(revision_input.encode()).hexdigest()[:16]
        scalar = dict(la_schema=1,la_id=identifier,kind=kind,child_id=child or '',date=day,revision=revision)
        header = '\n'.join(f'{key}: {json.dumps(value,ensure_ascii=False)}' for key,value in scalar.items())
        return self._header+header+'\ntags: '+json.dumps(tags)+'\n---\n\n'+body+'\n'

    def _source_link(self,row,ended):
        if row['session_id'] in ended:
            if row['kind']=='SESSION_DIGEST':
                return f'[[{MANAGED}/{note_id("Sessions",row["session_id"])}|Session summary]]'
            return f'[[{MANAGED}/{note_id("Sessions",row["session_id"])}#^turn-{row["id"]}|Conversation evidence]]'
        path = row['data'].get('vault_path')
        if path and not any(char in path for char in '[]#|\r\n'):
            return f'[[{path}|Parent document]]'
        return 'Family record '+row['id']

    def _render(self,c):
        family = self.family
        ended = {r['id']:r for r in c.execute(select(sessions.c.id,sessions.c.topic,sessions.c.child_id,sessions.c.created_at)
            .where(sessions.c.family_id==family,sessions.c.status=='ENDED')).mappings()}
        transcript = defaultdict(list)
        for row in c.execute(select(sources).join(sessions,sources.c.session_id==sessions.c.id).where(
                sources.c.family_id==family,sessions.c.family_id==family,sessions.c.status=='ENDED',
                sources.c.kind=='TRANSCRIPT',sources.c.deleted.is_(False)).order_by(sources.c.occurred_at)).mappings():
            transcript[row['session_id']].append(row)
        summaries = defaultdict(list)
        tags = defaultdict(list)
        child_context = defaultdict(list)
        superseded = superseded_claims(c,family)
        allowed = ('SESSION_SUMMARY','SESSION_TOPIC','INTEREST_TOPIC','INTEREST_ACTIVITY','LEARNING_TOPIC','CHILD_CONTEXT',
                   'REASONING_OBSERVATION','EXPERIENCE','OPEN_QUESTION')
        for claim in c.execute(select(claims,jobs.c.scope).join(jobs,claims.c.origin_job==jobs.c.id).where(
                claims.c.family_id==family,jobs.c.family_id==family,claims.c.active.is_(True),
                claims.c.kind.in_(allowed)).order_by(claims.c.recorded_at.desc())).mappings():
            if claim['id'] in superseded or (claim['valid_from'] and claim['valid_from']>now()):
                continue
            evidence = valid_sources(c,family,claim['source_refs'])
            if not evidence:
                continue
            scope = claim['scope']
            if claim['kind']=='SESSION_TOPIC' and scope.startswith('session:'):
                tags[scope[8:]].append(claim['text'])
                continue
            refs = ' · '.join(self._source_link(row,ended) for row in evidence)
            entry = md_text(claim['text'])+' — '+refs
            if claim['kind']=='SESSION_SUMMARY' and claim['scope'].startswith('session:'):
                summaries[claim['scope'][8:]].append(entry)
            elif claim['valid_to'] is None or claim['valid_to'] > now():
                occurred = max((row['occurred_at'] for row in evidence if not row['data'].get('date_unknown')),default='')
                label = 'Inference' if claim['basis']=='INFERRED' else ('Parent report' if all(
                    row['kind']=='PARENT_NOTE' for row in evidence) else claim['basis'].title())
                child_context[claim['subject_id']].append((occurred,claim['kind'],f'{label}: {entry}'))
        previous = defaultdict(list)
        for link in c.execute(select(links).where(links.c.family_id==family,links.c.relation=='CONTINUES',
                links.c.basis=='EXPLICIT',links.c.active.is_(True))).mappings():
            previous[link['from_id']].extend(self._source_link(row,ended) for row in valid_sources(c,family,link['source_refs']))
        files = {}
        digests={r['session_id']:r for r in c.execute(select(sources).where(
            sources.c.family_id==family,sources.c.kind=='SESSION_DIGEST',sources.c.deleted.is_(False))).mappings()}
        for sid,session in ended.items():
            if not transcript[sid]:
                digest=digests.get(sid)
                if digest:
                    body='# '+md_text(session['topic'])+'\n\n'+md_text(digest['text'])
                    files[note_id('Sessions',sid)]=self._note('session',sid,session['child_id'],
                        session['created_at'][:10],body,['conversation'],[(digest['id'],digest['revision'])])
                continue
            summary = '\n'.join(summaries[sid][:1]) or 'A source-linked summary is not available yet.'
            lines = [f'# {md_text(session["topic"])}','\n## Summary',summary,'\n## Transcript']
            for turn in transcript[sid]:
                data = turn['data']
                words = md_text(turn['text']).replace('\n','\n> ')
                lines.append(f'> **{timestamp(data.get("start_ms"))}** · {data.get("speaker","UNKNOWN").title()}: '
                             f'{words}\n\n^turn-{turn["id"]}\n')
            if previous[sid]:
                lines.extend(['## Related records',*dict.fromkeys(previous[sid])])
            files[note_id('Sessions',sid)] = self._note('session',sid,session['child_id'],session['created_at'][:10],
                '\n'.join(lines),list(dict.fromkeys(['conversation',*tags[sid]]))[:6],
                [(turn['id'],turn['revision']) for turn in transcript[sid]])
        by_child = defaultdict(list)
        for pid in c.execute(select(inquiry_projects.c.id).where(inquiry_projects.c.family_id==family)).scalars():
            project = read_project(c,family,pid)
            by_child[project['child_id']].append(f'[[{MANAGED}/{note_id("Projects",pid)}|{md_text(project["goal"])}]]')
            def link_evidence(entry):
                evidence = valid_sources(c,family,[entry])[0]
                return self._source_link(evidence,ended)
            lines = project_markdown_lines(project, link_evidence, md_text)
            lines.append('\n## Sessions')
            lines.extend(f'- [[{MANAGED}/{note_id("Sessions",sid)}|Conversation]]' for sid in
                dict.fromkeys([project['origin_session_id'],*project['session_ids']]) if sid and note_id('Sessions',sid) in files)
            files[note_id('Projects',pid)] = self._note('project',pid,project['child_id'],project['created_at'][:10],
                '\n'.join(lines),['project'])
        sections = (('INTEREST_TOPIC','Topics of interest'),('INTEREST_ACTIVITY','Activities they enjoy'),
                    ('LEARNING_TOPIC','Learning topics'),('CHILD_CONTEXT','Family observations'),
                    ('REASONING_OBSERVATION','Reasoning observations'),('EXPERIENCE','Experiences'),
                    ('OPEN_QUESTION','Open questions'))
        for row in c.execute(select(entities.c.id,entities.c.name).where(entities.c.family_id==family,
                entities.c.kind=='CHILD',entities.c.active.is_(True))).mappings():
            child = row['id']
            lines = ['# '+md_text(row['name']), '\nContext compiled from family records.']
            ordered = sorted(child_context[child],key=lambda item:item[0],reverse=True)
            for kind,title in sections:
                items = list(dict.fromkeys((day[:10]+' · ' if day else '')+entry for day,category,entry in ordered if category==kind))[:5]
                if items:
                    lines.extend(['\n## '+title,*('- '+item for item in items)])
            if by_child[child]:
                lines.extend(['\n## Projects',*('- '+item for item in by_child[child])])
            files[note_id('Children',child)] = self._note('child_context',child,child,date.today().isoformat(),
                '\n'.join(lines),['child-context'])
        return files

    def _project(self,files):
        for group in GROUPS:
            directory = self._directory(group, bool(files))
            if directory is None:
                continue
            for relative,content in files.items():
                if not relative.startswith(group+'/'):
                    continue
                path = directory / Path(relative).name
                if safe_path(path):
                    if not self._owned(path):
                        raise ContextError('VAULT_FILE_OWNERSHIP_CONFLICT')
                    if path.read_text(encoding='utf-8') == content:
                        continue
                atomic_write(path,content)
            for path in directory.glob('*.md'):
                if f'{group}/{path.name}' not in files and self._owned(path):
                    path.unlink()

    def sync_once(self):
        with self.lock:
            if self.live_session():
                self.status = 'WAITING_FOR_SESSION_END'
                return
            try:
                self._check_marker()
                with self.repo.transaction() as c:
                    binding = c.execute(select(vault_connections.c.enabled).where(vault_connections.c.family_id==self.family)).scalar_one()
                status = self.repo.status(self.family)
                if binding and status['consent']:
                    self._import()
                else:
                    self.missing.clear()
                # The service uses this adapter lock for revocation. Release the DB
                # transaction before touching files so local I/O does not hold up turns.
                files = None
                with self.repo.transaction() as c:
                    status = self.repo._family(c,self.family,consent=False) if status['version'] else status
                    binding = c.execute(select(vault_connections.c.enabled).where(
                        vault_connections.c.family_id==self.family)).scalar_one()
                    if not binding or not status['consent']:
                        files = {}
                        self.projected_version = None
                        self.status = 'DISABLED' if not binding else 'WAITING_FOR_CONSENT'
                    elif status['version'] != self.projected_version:
                        files = self._render(c)
                if files is not None:
                    self._project(files)
                if not binding or not status['consent']:
                    return
                self.projected_version = status['version']
                self.last_success, self.status = now(), 'SYNCED'
            except (OSError,UnicodeError,ContextError) as error:
                self.missing.clear()
                self.projected_version = None
                self.status = str(error) if isinstance(error,ContextError) else 'VAULT_UNAVAILABLE_OR_UNREADABLE'

    def start(self):
        def loop():
            while not self.stop_event.is_set():
                try:
                    self.sync_once()
                except Exception:
                    self.status = 'VAULT_SYNC_RETRY'
                self.stop_event.wait(2)
        self.worker = Thread(target=loop,daemon=True,name='local-vault')
        self.worker.start()

    def close(self):
        self.stop_event.set()
        if self.worker:
            self.worker.join(timeout=3)
