"""Codex App Server connection for conversation and browser-only projects."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from queue import Empty, Queue
from shutil import which
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from time import monotonic
from ..ede.session_language import WORKBENCH_VOICE, editorial_profile
from .workbench_preview import PROJECT_EDIT_REPLY_SCHEMA, PROJECT_REPLY_SCHEMA, prepare_preview, prepare_preview_edit


TOKEN_USAGE_FIELDS = ('totalTokens', 'inputTokens', 'cachedInputTokens', 'cacheWriteInputTokens',
                      'outputTokens', 'reasoningOutputTokens')


class CodexUnavailable(RuntimeError):
    pass


class WorkbenchCodex:
    def __init__(self, executable=None, *, model=None):
        self.executable = executable or which('codex')
        self.model = model
        self.process = None
        self.directory = None
        self.threads = {}
        self.preview_bases = {}
        self.recorded_turns = {}
        self.erasures = {}
        self.usage_totals = {}
        self.events = Queue()
        self.output_lock = Lock()
        self.sequence = 0

    def new_connection(self):
        return WorkbenchCodex(self.executable, model=self.model)

    def connect(self):
        """Check the local Codex protocol and isolated profile before admitting a turn."""
        process = self.process
        if process is not None and process.poll() is not None:
            self.close()
        if not self.process:
            try:
                self._open()
            except Exception:
                self.close()
                raise

    def _open(self):
        if not self.executable:
            raise CodexUnavailable('CODEX_NOT_INSTALLED')
        self.directory = TemporaryDirectory(prefix='agora-codex-')
        root = Path(self.directory.name).resolve()
        profile = root / 'profile'
        workspace = root / 'workspace'
        profile.mkdir()
        workspace.mkdir()
        self.cwd = str(workspace)
        env = {key: value for key, value in os.environ.items() if key.upper() in {
            'SYSTEMROOT', 'WINDIR', 'PATH', 'PATHEXT', 'TEMP', 'TMP', 'USERPROFILE',
            'APPDATA', 'LOCALAPPDATA', 'PROGRAMFILES', 'PROGRAMFILES(X86)', 'OPENAI_API_KEY'}}
        # A new SQLite directory still triggers backfill from the Codex home.
        # Give this subprocess its own profile, outside the model's read roots.
        env['CODEX_HOME'] = str(profile)
        # The rehearsal does not inherit the operator's model endpoint or API retry policy.
        provider = ('{name="OpenAI",base_url="https://api.openai.com/v1",env_key="OPENAI_API_KEY",'
                    'wire_api="responses",request_max_retries=0,stream_max_retries=0}')
        filesystem = '{'+json.dumps(self.cwd, ensure_ascii=False)+'="read"}'
        options = ('model_provider="agora-openai"', 'model_providers.agora-openai='+provider,
                   'default_permissions="agora-workbench"', 'permissions.agora-workbench.filesystem='+filesystem,
                   'permissions.agora-workbench.network.enabled=false',
                   'approval_policy="never"', 'web_search="disabled"',
                   'features.shell_tool=false', 'features.unified_exec=false', 'features.apps=false',
                   'features.plugins=false', 'features.multi_agent=false', 'features.memories=false',
                   'features.skip_host_skill_discovery=true',
                   'analytics.enabled=false', 'history.persistence="none"')
        if self.model:
            options += ('model='+json.dumps(self.model),)
        args = [self.executable, 'app-server', '--listen', 'stdio://']
        for option in options:
            args += ['-c', option]
        with self.output_lock:
            self.events = Queue()
            self.process = subprocess.Popen(
                args, cwd=self.cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding='utf-8',
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            Thread(target=self._read, args=(self.process.stdout, self.events),
                   name='workbench-codex-reader', daemon=True).start()
        self._call('initialize', {
            'clientInfo': {'name': 'agora-workbench', 'title': 'Agora Workbench', 'version': '1.0.0'},
            'capabilities': {'experimentalApi': True},
        })
        self._write({'method': 'initialized'})
        config = self._call('config/read', {'includeLayers': False, 'cwd': self.cwd})['config']
        # An enabled external tool can outlive sandbox flags. Refuse that profile before opening a turn.
        if (config.get('model_provider') != 'agora-openai' or config.get('default_permissions') != 'agora-workbench'
                or (self.model and config.get('model') != self.model)
                or any(value.get('enabled') is not False
                       for value in (config.get('mcp_servers') or {}).values())
                or config.get('hooks')):
            raise CodexUnavailable('CODEX_PROFILE_UNSUPPORTED')
        # Codex also discovers user skills outside CODEX_HOME. Its dedicated skill
        # setting writes overrides into this connection's disposable profile.
        enabled = self._enabled_skills()
        for path in enabled:
            self._call('skills/config/write', {'path':path, 'enabled':False})
        if enabled and self._enabled_skills():
            raise CodexUnavailable('CODEX_PROFILE_UNSUPPORTED')

    def _enabled_skills(self):
        inventories = self._call('skills/list', {'cwds':[self.cwd], 'forceReload':True})['data']
        if (len(inventories) != 1 or Path(inventories[0]['cwd']) != Path(self.cwd)
                or inventories[0]['errors']):
            raise CodexUnavailable('CODEX_PROFILE_UNSUPPORTED')
        return [skill['path'] for skill in inventories[0]['skills'] if skill['enabled'] is not False]

    @staticmethod
    def _read(stream, events):
        try:
            for line in stream:
                try:
                    events.put(json.loads(line))
                except ValueError:
                    continue
        finally:
            events.put(None)

    def _write(self, message):
        with self.output_lock:
            if not self.process or self.process.poll() is not None:
                raise CodexUnavailable('CODEX_DISCONNECTED')
            self.process.stdin.write(json.dumps(message) + '\n')
            self.process.stdin.flush()

    def _call(self, method, params, handle=lambda _event: None):
        self.sequence += 1
        request_id = self.sequence
        self._write(dict(id=request_id, method=method, params=params))
        until = monotonic() + 15
        while True:
            event = self._next(max(0, until - monotonic()))
            if event is None:
                raise CodexUnavailable('CODEX_RESPONSE_TIMEOUT')
            if event.get('id') == request_id and 'method' not in event:
                if 'error' in event:
                    raise CodexUnavailable('CODEX_REQUEST_FAILED')
                return event['result']
            self._handle_event(event, handle)

    def _next(self, timeout):
        try:
            event = self.events.get(timeout=timeout)
        except Empty:
            return None
        if event is None:
            raise CodexUnavailable('CODEX_DISCONNECTED')
        return event

    def _handle_event(self, event, handle):
        if 'id' in event and 'method' in event:
            self._write({'id': event['id'], 'error': {'code': -32601, 'message': 'Unavailable'}})
        else:
            handle(event)

    def can_resume(self, chat, actions):
        process = self.process
        return (actions.previous_turn_id is not None and self.recorded_turns.get(chat) == actions.previous_turn_id
                and self.erasures.get(chat, ()) == actions.erased_inputs
                and process is not None and process.poll() is None)

    def run(self, chat, text, history, actions, on_dispatched):
        self.connect()
        if not self.can_resume(chat, actions):
            self._forget_chat(chat)
        if chat not in self.threads:
            self.threads[chat] = self._call('thread/start', {
                'ephemeral': True, 'cwd': self.cwd, 'approvalPolicy': 'never', 'environments': [],
                'developerInstructions': 'Help the user think through what they want to make. Ask a short '
                'question when their choice changes the idea. For a build or edit, use the preview contract '
                'for the current turn. When the contract allows replacements, prefer short unique literal '
                'fragments for a local edit. Return a complete document for a redesign or title change. '
                'Leave preview null for brainstorming or a question. Use the saved working source if supplied. '
                'Preserve the child’s decisions when editing. ' + WORKBENCH_VOICE
                + '\nApply the matching language guide to the message shown to the child. Keep the preview code intact.\n'
                + editorial_profile('en') + '\n' + editorial_profile('ko'),
            })['thread']['id']
            if history:
                text = 'Earlier conversation for context:\n' + json.dumps(history, ensure_ascii=False) + '\n\n' + text
        base = self._preview_digest(actions.previous_preview)
        can_edit = bool(base and actions.previous_title and not actions.full_preview_only)
        if base != self.preview_bases.get(chat):
            if actions.previous_preview:
                text = ('Saved working project source:\n' + json.dumps(actions.previous_preview,
                        ensure_ascii=False) + '\n\n' + text)
            else:
                text = 'No working version has been confirmed yet.\n\n' + text
            self.preview_bases[chat] = base
        if can_edit:
            text = f'Working version SHA-256: {base}\n\n' + text
        thread_id = self.threads[chat]
        answers, usage, completed = {}, None, None
        baseline = self.usage_totals.get(chat, {})
        total = None
        active = None

        def receive(event, received_at=None):
            nonlocal total, usage, completed
            params = event.get('params') or {}
            if params.get('threadId') != thread_id:
                return
            method = event.get('method')
            turn_id = params.get('turnId') or (params.get('turn') or {}).get('id')
            if turn_id != active:
                return
            if method == 'item/agentMessage/delta' and params.get('delta'):
                if actions.first_reply_at is None:
                    actions.first_reply_at = received_at or datetime.now(timezone.utc).isoformat()
            elif method == 'item/completed':
                item = params['item']
                if item.get('type') == 'agentMessage':
                    if actions.first_reply_at is None:
                        actions.first_reply_at = received_at or datetime.now(timezone.utc).isoformat()
                    if item.get('phase') != 'commentary':
                        answers[item['id']] = item['text']
            elif method == 'thread/tokenUsage/updated':
                total = self._usage_total(params)
                if total is not None and baseline is not None and total['totalTokens'] == baseline.get('totalTokens', 0):
                    total = None
                usage = actions.usage = self._turn_usage(baseline, total)
            elif method == 'turn/completed':
                completed = params['turn']

        def inputs(value):
            return [{'type': 'text', 'text': value}]

        if actions.cancelled:
            return 'STOPPED', [], None
        on_dispatched()
        early_events = []

        def hold_until_turn_id(event):
            early_events.append((event, datetime.now(timezone.utc).isoformat()))

        result = self._call('turn/start', {'threadId': thread_id, 'input': inputs(text),
                            'outputSchema': PROJECT_EDIT_REPLY_SCHEMA if can_edit else PROJECT_REPLY_SCHEMA},
                            hold_until_turn_id)
        active = result['turn']['id']
        for event, received_at in early_events:
            receive(event, received_at)
        interrupted = False
        until = monotonic() + 180
        while completed is None and monotonic() < until:
            if actions.cancelled and not interrupted:
                self._call('turn/interrupt', {'threadId': thread_id, 'turnId': active}, receive)
                interrupted = True
            elif not interrupted:
                for action in actions.drain():
                    self._call('turn/steer', {'threadId': thread_id, 'expectedTurnId': active,
                                             'input': inputs(action)}, receive)
                    if completed is not None or actions.cancelled:
                        break
            if completed is None:
                event = self._next(0.15)
                if event is not None:
                    self._handle_event(event, receive)
        if completed is None:
            raise CodexUnavailable('CODEX_TURN_TIMEOUT')
        status = {'completed': 'COMPLETE', 'failed': 'FAILED', 'interrupted': 'STOPPED'}
        state = status.get(completed['status'], 'UNKNOWN')
        # A missing receipt leaves the next delta ambiguous. Its next observed
        # total becomes the new baseline without charging missing turns to it.
        self.usage_totals[chat] = total
        if state == 'COMPLETE' and usage is not None and all(field in usage for field in TOKEN_USAGE_FIELDS):
            usage['coverage'] = 'COMPLETE'
        if state != 'COMPLETE':
            self._forget_chat(chat)
            return state, [], usage
        try:
            answer = json.loads(next(reversed(answers.values())))
            reply = answer['reply']
            if not isinstance(reply, str):
                raise ValueError('Invalid project reply')
        except (KeyError, StopIteration, TypeError, ValueError):
            self._forget_chat(chat)
            return 'FAILED', [], usage
        preview = answer.get('preview')
        if preview is not None:
            try:
                if can_edit and isinstance(preview, dict) and 'base_sha256' in preview:
                    actions.preview = prepare_preview_edit(preview, source=actions.previous_preview,
                                                           title=actions.previous_title, digest=base)
                    actions.used_preview_edit = True
                    # The thread saw the edits. Send the canonical source on the next turn
                    # if the reconstructed version becomes the working version.
                else:
                    actions.preview = prepare_preview(preview)
                    self.preview_bases[chat] = self._preview_digest(actions.preview['html'])
            except ValueError:
                self._forget_chat(chat)
                return 'PREVIEW_FAILED', [], usage
        self.recorded_turns[chat] = actions.turn_id
        self.erasures[chat] = actions.erased_inputs
        return 'COMPLETE', [reply] if reply else [], usage

    @staticmethod
    def _usage_total(params):
        usage = params.get('tokenUsage')
        reported = usage.get('total') if isinstance(usage, dict) else None
        if not isinstance(reported, dict):
            return None
        total = {field: reported[field] for field in TOKEN_USAGE_FIELDS
                 if type(reported.get(field)) is int and reported[field] >= 0}
        if 'totalTokens' not in total:
            return None
        if ('inputTokens' in total and 'outputTokens' in total
                and total['totalTokens'] != total['inputTokens'] + total['outputTokens']):
            # Codex can publish a synthetic context-window count after an overflow.
            return None
        return total

    def _turn_usage(self, baseline, total):
        if baseline is None or total is None:
            return None
        counts = {field: count - baseline.get(field, 0) for field, count in total.items()
                  if not baseline or field in baseline}
        if any(count < 0 for count in counts.values()):
            return None
        usage = dict(counts, accounting='TURN_DELTA', coverage='PARTIAL')
        if self.model:
            usage['requestedModel'] = self.model
        return usage

    def _forget_chat(self, chat):
        self.threads.pop(chat, None)
        self.preview_bases.pop(chat, None)
        self.recorded_turns.pop(chat, None)
        self.erasures.pop(chat, None)
        self.usage_totals.pop(chat, None)

    @staticmethod
    def _preview_digest(source):
        return sha256(source.encode('utf-8')).hexdigest() if source else None

    def close(self):
        with self.output_lock:
            process, self.process = self.process, None
            self.threads.clear()
            self.preview_bases.clear()
            self.recorded_turns.clear()
            self.erasures.clear()
            self.usage_totals.clear()
            if process:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                process.stdin.close()
                process.stdout.close()
            if self.directory:
                self.directory.cleanup()
                self.directory = None
