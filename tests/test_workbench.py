from contextlib import ExitStack, closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic
from unittest import TestCase, SkipTest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

try:
    from src.family.repository import Repository
except ModuleNotFoundError as exc:
    if exc.name == 'sqlalchemy':
        raise SkipTest('Family Context dependencies required.') from exc
    raise
from src.family.service import FamilyService
from src.family.workbench import Workbench
from src.family.workbench_codex import CodexUnavailable
from src.family.workbench_evidence import message_id
from src.family.workbench_preview import prepare_preview
from src.family.models import workbench_turns
from src.family.repository import now, stable
from src.iphone_experiment import create_server


class Runner:
    def __init__(self):
        self.started, self.release = Event(), Event()
        self.calls = []

    def run(self, chat, text, history, actions, on_dispatched):
        on_dispatched()
        self.calls.append((chat, text, history))
        self.actions = actions
        self.started.set()
        if not self.release.wait(5):
            raise RuntimeError('Test never released its runner')
        if actions.cancelled:
            return 'STOPPED', [], {'totalTokens': 8}
        return 'COMPLETE', ['Which key should make thunder?'], {'totalTokens': 11}

    def close(self):
        self.release.set()


class AffinityRunner:
    def __init__(self, label=1, calls=None, pauses=None):
        self.label = label
        self.calls = [] if calls is None else calls
        self.pauses = {} if pauses is None else pauses
        self.recorded = {}

    def new_connection(self):
        return AffinityRunner(2, self.calls, self.pauses)

    def can_resume(self, chat, actions):
        return self.recorded.get(chat) == (actions.previous_turn_id, actions.erased_inputs)

    def run(self, chat, text, history, actions, dispatch):
        dispatch()
        self.calls.append((self.label, chat, text, self.can_resume(chat, actions), history, actions.erased_inputs))
        if text in self.pauses:
            ready, release = self.pauses[text]
            ready.set()
            if not release.wait(5):
                raise RuntimeError('Test never released its runner')
        if text == 'Make a model bus':
            actions.preview = prepare_preview({'title': 'Bus',
                'html': '<!doctype html><html><body><button>Drive</button></body></html>'})
        self.recorded[chat] = actions.turn_id, actions.erased_inputs
        return 'COMPLETE', ['Try it'], None

    def close(self):
        self.recorded.clear()
        for _, release in self.pauses.values():
            release.set()


class WorkbenchTests(TestCase):
    def open_server(self):
        self.repo = self.stack.enter_context(closing(Repository(self.url, initialize=True)))
        self.family = self.stack.enter_context(closing(FamilyService(self.repo, 'household')))
        self.runner = Runner()
        self.workbench = Workbench(self.family, self.runner, max_turns=2)
        self.server = self.stack.enter_context(create_server('127.0.0.1', 0, 'parent-secret', self.family.rehearsal,
                                                      workbench=self.workbench))
        self.site = 'http://127.0.0.1:' + str(self.server.server_port)
        thread = Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(self.server.shutdown)

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        directory = self.stack.enter_context(TemporaryDirectory())
        self.url = 'sqlite:///' + (Path(directory)/'family.db').as_posix()
        self.open_server()
        self.repo.configure('household', True)
        self.repo.add_person('household', 'CHILD', 'Maya', 'maya')
        self.repo.add_person('household', 'CHILD', 'Eli', 'eli')

    def post(self, path, body, *, grant=None, parent=False, origin=None):
        headers = {'Content-Type': 'application/json'}
        if grant:
            headers['X-Agora-Workbench'] = grant
        if parent:
            headers['X-Agora-Key'] = 'parent-secret'
        if origin:
            headers['Origin'] = origin
        request = Request(self.site + path, json.dumps(body).encode(), headers)
        try:
            with urlopen(request, timeout=4) as result:
                return result.status, json.load(result)
        except HTTPError as error:
            with error:
                return error.code, json.load(error)

    def grant(self, child):
        status, body = self.post('/workbench/open', {'child_id': child}, parent=True)
        self.assertEqual(status, 200)
        return body['grant']

    def test_onboarding_note_is_private_and_only_child_text_is_sent_after_restart(self):
        setup = dict(child_id='maya', version=0, observation='I saw a paper ticket.',
                     parent_wish='I want to listen first.', shared_idea='Build a ticket machine?', remember=False)
        self.assertEqual(self.post('/workbench/onboarding/save', setup, parent=True)[0], 200)
        self.assertFalse(self.repo.listing('household')['sources'])
        self.server.shutdown()
        self.open_server()
        maya, eli = self.grant('maya'), self.grant('eli')
        parent = self.post('/workbench/onboarding/view', {'child_id':'maya'}, parent=True)[1]
        self.assertEqual(parent['observation'], setup['observation'])
        self.assertEqual(parent['parent_wish'], setup['parent_wish'])
        view = self.post('/workbench/view', {}, grant=maya)[1]
        self.assertEqual(view['starting_idea'], setup['shared_idea'])
        self.assertNotIn(setup['observation'], json.dumps(view))
        self.assertNotIn(setup['parent_wish'], json.dumps(view))
        self.assertEqual(self.post('/workbench/view', {}, grant=eli)[1]['starting_idea'], '')
        self.assertEqual(self.post('/workbench/onboarding/view', {'child_id':'maya'}, grant=maya)[0], 403)
        self.assertEqual(self.post('/workbench/onboarding/save', setup, grant=eli)[0], 403)
        self.assertEqual(self.runner.calls, [])
        self.runner.release.set()
        message = {'request_id':str(uuid4()), 'text':'I want a drum my cat can play.'}
        self.assertEqual(self.post('/workbench/send', message, grant=maya)[0], 200)
        self.workbench.executor.shutdown(wait=True)
        self.assertEqual(self.runner.calls, [(view['chat_id'], message['text'], [])])
        self.server.shutdown()
        self.open_server()
        maya = self.grant('maya')
        after = self.post('/workbench/onboarding/view', {'child_id':'maya'}, parent=True)[1]
        self.assertEqual(after, dict(version=2, observation=setup['observation'], parent_wish=setup['parent_wish'], shared_idea='',
                                     remember=False, can_offer=False))
        self.assertEqual(self.post('/workbench/send', message, grant=maya)[0], 200)
        self.assertFalse(self.runner.calls)
        resumed = self.post('/workbench/view', {}, grant=maya)[1]
        self.assertEqual(resumed['starting_idea'], '')
        self.assertNotIn(setup['observation'], json.dumps(resumed))
        self.assertNotIn(setup['parent_wish'], json.dumps(resumed))
        self.assertFalse(self.repo.listing('household')['sources'])
        self.assertEqual(self.post('/family/setup', {'context_consent_active':False}, parent=True)[0], 200)
        self.repo.configure('household', True)
        self.repo.add_person('household', 'CHILD', 'Maya', 'maya')
        self.assertEqual(self.post('/workbench/onboarding/view', {'child_id':'maya'}, parent=True)[1]['version'], 0)

    def test_notebook_correction_and_erasure_retract_pending_onboarding_idea(self):
        setup = dict(child_id='maya', version=0, observation='We made a bus.', parent_wish='',
                     shared_idea='Want to draw your bus?', remember=True)
        maya = self.grant('maya')
        status, first = self.post('/workbench/onboarding/save', setup, parent=True)
        self.assertEqual(status, 200)
        self.assertEqual(self.post('/workbench/onboarding/save', setup, parent=True)[1], first)
        record, = self.repo.listing('household')['sources']
        self.assertEqual((record['subject_id'], record['text'], record['data']['basis']),
                         ('maya', setup['observation'], 'PARENT_REPORTED'))
        self.family.note(dict(record_id=record['id'], revision=record['revision'], text='We made a tram.'))
        updated = self.post('/workbench/onboarding/view', {'child_id':'maya'}, parent=True)[1]
        self.assertEqual((updated['observation'], updated['shared_idea']), ('We made a tram.', ''))
        self.assertEqual(self.post('/workbench/view', {}, grant=maya)[1]['starting_idea'], '')
        self.assertEqual(self.post('/workbench/send', dict(request_id=str(uuid4()), text='Make that bus.',
            starting_idea_version=first['version']), grant=maya), (400, {'error':'WORKBENCH_STARTING_IDEA_CHANGED'}))
        self.assertEqual(self.runner.calls, [])
        self.assertEqual(self.post('/workbench/onboarding/save', setup, parent=True)[0], 400)
        self.family.erase(dict(record_id=record['id'], revision=record['revision']+1))
        deleted = self.post('/workbench/onboarding/view', {'child_id':'maya'}, parent=True)[1]
        self.assertEqual((deleted['observation'], deleted['remember']), ('', False))

    def test_notebook_dismissal_clears_handoff_and_legacy_work_is_not_a_first_visit(self):
        setup = dict(child_id='maya', version=0, observation='We built a tiny ferry.', remember=True,
                     parent_wish='', shared_idea='How would a ferry cross your pond?')
        self.assertEqual(self.post('/workbench/onboarding/save', setup, parent=True)[0], 200)
        notebook = self.family.notebook
        book = next(f for f in notebook.read({'child_id':'maya'})['files'] if f['section'] == 'ideas')
        notebook.save(dict(child_id='maya', mode='dismiss', section=book['section'], version=book['version'],
                           entry=0, event_id=str(uuid4())))
        changed = self.post('/workbench/onboarding/view', {'child_id':'maya'}, parent=True)[1]
        self.assertEqual((changed['observation'], changed['remember'], changed['shared_idea']), ('', False, ''))
        original = self.grant('eli')
        self.runner.release.set()
        self.assertEqual(self.post('/workbench/send', dict(request_id=str(uuid4()), text='Make a drum.'),
                                   grant=original)[0], 200)
        self.workbench.executor.shutdown(wait=True)
        self.assertFalse(self.post('/workbench/onboarding/view', {'child_id':'eli'}, parent=True)[1]['can_offer'])
        self.assertEqual(self.post('/workbench/onboarding/save', dict(setup, child_id='eli'), parent=True)[1]['shared_idea'], '')

    def test_only_remembered_parent_observation_is_used_in_later_topic_matching(self):
        from src.family.session_feed import _index
        from src.family.starter_context import starter_context
        setup = dict(child_id='maya', version=0, observation='We drew the moon.', remember=False,
                     parent_wish='I want to talk about dinosaurs.', shared_idea='What should we build?')
        def feed(child):
            return starter_context(self.repo, 'household', child, for_feed=True)
        status, saved = self.post('/workbench/onboarding/save', setup, parent=True)
        self.assertEqual(status, 200)
        self.assertEqual(feed('maya'), [])
        self.post('/workbench/onboarding/save', dict(setup, remember=True, version=saved['version']), parent=True)
        evidence, = feed('maya')
        self.assertEqual((evidence['record_kind'], evidence['text'], evidence['basis'], evidence['days']),
                         ('EXPERIENCE', setup['observation'], 'PARENT_REPORTED', []))
        self.assertIn('space', _index([evidence], 'INTEREST_TOPIC'))
        self.assertEqual(feed('eli'), [])
        source, = evidence['source_refs']
        self.family.note(dict(record_id=source['source_id'], revision=source['revision'], text='We drew a forest.'))
        self.assertNotIn('space', _index(feed('maya'), 'INTEREST_TOPIC'))
        revised, = feed('maya')
        self.family.erase(dict(record_id=source['source_id'], revision=revised['source_refs'][0]['revision']))
        self.assertEqual(feed('maya'), [])

    def test_child_workbench_routes_scope_deduplicate_and_stop(self):
        maya = self.grant('maya')
        eli = self.grant('eli')
        self.assertEqual(self.post('/family/library', {}, grant=maya)[0], 403)
        self.assertEqual(self.post('/workbench/open', {'child_id': 'eli'}, grant=maya)[0], 403)
        message = {'request_id': str(uuid4()), 'text': '  Make rain\n  with keys.  '}
        self.assertEqual(self.post('/workbench/send', message, grant=maya, origin='http://elsewhere')[0], 403)
        for _ in range(2):
            self.assertEqual(self.post('/workbench/send', message, grant=maya)[0], 200)
        self.assertTrue(self.runner.started.wait(3))
        self.assertEqual(self.runner.calls[0][1], message['text'])
        self.assertEqual(self.post('/workbench/view', {}, grant=eli)[1]['turns'], [])
        self.assertEqual(self.post('/workbench/stop', {'turn_id': message['request_id']}, grant=eli)[0], 400)
        change = {'request_id': str(uuid4()), 'turn_id': message['request_id'], 'text': 'Use the space bar.'}
        for _ in range(2):
            self.assertEqual(self.post('/workbench/steer', change, grant=maya)[0], 200)
        self.assertEqual(list(self.runner.actions.drain()), [change['text']])
        maya_again = self.grant('maya')
        self.assertEqual(self.post('/workbench/view', {}, grant=maya)[0], 403)
        self.assertEqual(len(self.post('/workbench/view', {}, grant=maya_again)[1]['turns']), 1)
        self.assertEqual(self.post('/workbench/stop', {'turn_id': message['request_id']}, grant=maya_again)[0], 200)
        self.assertTrue(self.runner.actions.cancelled)
        self.runner.release.set()
        self.workbench.executor.shutdown(wait=True)
        row, = self.post('/workbench/view', {}, grant=maya_again)[1]['turns']
        self.assertEqual((row['status'], row['usage']), ('STOPPED', {'totalTokens': 8}))
        self.assertEqual(len(self.runner.calls), 1)

    def test_new_host_reads_originals_and_consent_withdrawal_erases_them(self):
        maya = self.grant('maya')
        self.runner.release.set()
        message = {'request_id': str(uuid4()), 'text': '키보드로 빗소리\n만들래.'}
        self.assertEqual(self.post('/workbench/send', message, grant=maya)[0], 200)
        self.workbench.executor.shutdown(wait=True)
        self.server.shutdown()

        self.open_server()
        self.assertEqual(self.post('/workbench/view', {}, grant=maya)[0], 403)
        maya = self.grant('maya')
        row, = self.post('/workbench/view', {}, grant=maya)[1]['turns']
        self.assertEqual(row['inputs'][0]['text'], message['text'])
        self.assertEqual(row['answers'], ['Which key should make thunder?'])
        self.assertEqual(self.post('/workbench/send', message, grant=maya)[0], 200)
        self.assertEqual(self.runner.calls, [])
        withdrawn, _ = self.post('/family/setup', {'context_consent_active': False}, parent=True)
        self.assertEqual(withdrawn, 200)
        self.assertEqual(self.post('/workbench/view', {}, grant=maya)[0], 403)
        self.repo.configure('household', True)
        self.repo.add_person('household', 'CHILD', 'Maya', 'maya')
        self.assertEqual(self.post('/workbench/view', {}, grant=self.grant('maya'))[1]['turns'], [])

    def test_restart_distinguishes_a_queued_turn_from_an_unconfirmed_dispatch(self):
        chat_id = stable('workbench', 'household', 'maya')
        with self.repo.transaction(write=True) as connection:
            for sent in (False, True):
                identifier = str(uuid4())
                connection.execute(workbench_turns.insert().values(
                    id=identifier, family_id='household', child_id='maya', chat_id=chat_id, created_at=now(),
                    inputs=[{'id': identifier, 'text': str(sent)}], answers=[], dispatched=sent,
                    status='RUNNING' if sent else 'QUEUED'))
        self.server.shutdown()
        self.open_server()
        view = self.post('/workbench/view', {}, grant=self.grant('maya'))[1]
        self.assertEqual({row['inputs'][0]['text']: row['status'] for row in view['turns']},
                         {'False': 'STOPPED', 'True': 'UNKNOWN'})
        self.assertEqual(view['remaining'], 1)
        self.assertEqual(self.runner.calls, [])

    def _affinity_workbench(self, pauses=None):
        runner = AffinityRunner(pauses=pauses)
        workbench = Workbench(self.family, runner, max_turns=12)
        self.addCleanup(workbench.close)
        return workbench, runner.calls

    def _await_workbench_turn(self, workbench, grant, chat, request_id, status='COMPLETE'):
        deadline = monotonic() + 4
        gap = Event()
        while monotonic() < deadline:
            view = workbench.request(grant, 'view', {'chat_id': chat})
            turn = next(turn for turn in view['turns'] if turn['id'] == request_id)
            if turn['status'] == status:
                return turn
            if turn['status'] not in ('QUEUED', 'RUNNING', 'STOPPING'):
                break
            gap.wait(0.01)
        self.assertEqual(turn['status'], status)

    @staticmethod
    def _send_workbench_turn(workbench, grant, text, chat=None):
        request_id = str(uuid4())
        workbench.request(grant, 'send', dict(request_id=request_id, text=text, chat_id=chat))
        return request_id

    def test_affinity_keeps_native_continuity_until_an_old_message_is_erased(self):
        workbench, calls = self._affinity_workbench()
        maya = workbench.open('maya')['grant']
        first = self._send_workbench_turn(workbench, maya, 'Make a model bus')
        self._await_workbench_turn(workbench, maya, None, first)
        opened = workbench.request(maya, 'preview/open', {'preview_id': first})
        workbench.request(maya, 'preview/event', {'ticket': opened['ticket'], 'event': 'ready'})
        for n in range(6):
            sent = self._send_workbench_turn(workbench, maya, f'Bus edit {n}')
            self._await_workbench_turn(workbench, maya, None, sent)
        self.assertEqual([(worker, resumed) for worker, _, _, resumed, _, _ in calls],
                         [(1, False)] + [(1, True)] * 6)

        self.repo.erase_source('household', message_id('household', first, first), 1)
        sent = self._send_workbench_turn(workbench, maya, 'Add a route')
        self._await_workbench_turn(workbench, maya, None, sent)
        worker, _, _, resumed, history, erased = calls[-1]
        self.assertEqual((worker, resumed, erased), (2, False, (first,)))
        self.assertEqual([entry['child'] for entry in history], [[f'Bus edit {n}'] for n in range(6)])

    def test_erasure_during_a_workbench_turn_discards_its_reply(self):
        started, release = Event(), Event()
        workbench, calls = self._affinity_workbench({'Paint the bus': (started, release)})
        maya = workbench.open('maya')['grant']
        first = self._send_workbench_turn(workbench, maya, 'Make a model bus')
        self._await_workbench_turn(workbench, maya, None, first)
        active = self._send_workbench_turn(workbench, maya, 'Paint the bus')
        self.assertTrue(started.wait(3))
        self.assertTrue(calls[-1][3])
        self.repo.erase_source('household', message_id('household', first, first), 1)
        release.set()
        turn = self._await_workbench_turn(workbench, maya, None, active, 'STOPPED')
        self.assertEqual(turn['answers'], [])

    def test_project_erasure_preserves_only_late_usage_from_its_dispatched_turn(self):
        workbench, _ = self._affinity_workbench()
        maya = workbench.open('maya')['grant']
        first = self._send_workbench_turn(workbench, maya, 'Make a model bus')
        self._await_workbench_turn(workbench, maya, None, first)
        project = workbench.request(maya, 'view', {})['project_id']
        started, release = Event(), Event()
        self.addCleanup(release.set)
        usage = dict(inputTokens=30, outputTokens=5, totalTokens=35, accounting='TURN_DELTA', coverage='PARTIAL')

        def disconnect_after_erasure(chat, text, history, actions, dispatch):
            dispatch()
            actions.usage = usage
            started.set()
            if not release.wait(5):
                raise RuntimeError('Test never released its runner')
            raise CodexUnavailable('CODEX_DISCONNECTED')

        workbench.runner.run = disconnect_after_erasure
        active = self._send_workbench_turn(workbench, maya, 'Paint the bus')
        self.assertTrue(started.wait(3))
        parent = workbench.open_gallery()['grant']
        workbench.request(parent, 'history/delete', {'project_id': project})
        release.set()
        workbench.executor.shutdown(wait=True)
        with self.repo.transaction() as c:
            receipt = c.execute(workbench_turns.select().where(workbench_turns.c.id == active)).mappings().one()
        self.assertEqual((receipt['status'], receipt['inputs'], receipt['answers'], receipt['usage']),
                         ('ERASED', [], [], usage))

    def test_busy_preferred_worker_does_not_block_another_chat(self):
        sibling_ready, sibling_release = Event(), Event()
        other_ready, other_release = Event(), Event()
        workbench, calls = self._affinity_workbench({
            'Make a kite': (sibling_ready, sibling_release),
            'Make a drum': (other_ready, other_release),
        })
        maya = workbench.open('maya')['grant']
        eli = workbench.open('eli')['grant']
        first = self._send_workbench_turn(workbench, maya, 'Draw a map')
        self._await_workbench_turn(workbench, maya, None, first)
        sibling = self._send_workbench_turn(workbench, eli, 'Make a kite')
        self.assertTrue(sibling_ready.wait(3))
        other_chat = workbench.request(maya, 'chat/new', {})['chat_id']
        other = self._send_workbench_turn(workbench, maya, 'Make a drum', other_chat)
        self.assertTrue(other_ready.wait(3))
        sibling_release.set()
        self._await_workbench_turn(workbench, eli, None, sibling)

        continued = self._send_workbench_turn(workbench, maya, 'Draw the river next')
        self._await_workbench_turn(workbench, maya, None, continued)
        self.assertEqual([(worker, text, resumed) for worker, _, text, resumed, _, _ in calls],
                         [(1, 'Draw a map', False), (2, 'Make a kite', False),
                          (1, 'Make a drum', False), (2, 'Draw the river next', False)])
        self.assertEqual([entry['child'] for entry in calls[-1][-2]], [['Draw a map']])
        other_release.set()
        self._await_workbench_turn(workbench, maya, other_chat, other)
        sent = self._send_workbench_turn(workbench, maya, 'Add a bridge')
        self._await_workbench_turn(workbench, maya, None, sent)
        self.assertEqual((calls[-1][0], calls[-1][3]), (2, True))

    def test_edit_of_a_base_that_fails_render_is_not_saved_and_next_request_can_rebuild(self):
        runner = Runner()
        workbench = Workbench(self.family, runner, max_turns=4)
        self.addCleanup(workbench.close)
        maya = workbench.open('maya')['grant']
        old = '<html><body><button>Tap</button></body></html>'
        new = old.replace('</body>', '<button>Reset</button></body>')
        modes = []

        def generate(chat, text, history, actions, dispatch):
            dispatch()
            modes.append((actions.base_preview_id, actions.full_preview_only))
            actions.preview = prepare_preview(dict(title='Counter', html=old if text == 'Build' else new))
            if text == 'Add Reset':
                actions.used_preview_edit = True
                runner.started.set()
                if not runner.release.wait(5):
                    raise RuntimeError('The test did not release the edit')
            return 'COMPLETE', ['Try it'], None

        runner.run = generate
        first = self._send_workbench_turn(workbench, maya, 'Build')
        self._await_workbench_turn(workbench, maya, None, first)
        opened = workbench.request(maya, 'preview/open', {'preview_id': first})
        workbench.request(maya, 'preview/event', {'ticket': opened['ticket'], 'event': 'ready'})
        edit = self._send_workbench_turn(workbench, maya, 'Add Reset')
        self.assertTrue(runner.started.wait(3))
        workbench.request(maya, 'preview/event', {'ticket': opened['ticket'], 'event': 'failed'})
        runner.release.set()
        rejected = self._await_workbench_turn(workbench, maya, None, edit, status='PREVIEW_FAILED')
        self.assertNotIn('preview', rejected)
        self.assertIn(old, workbench.preview_document(opened['ticket']))
        self.assertEqual(modes, [(None, False), (first, False)])
        workbench.request(maya, 'preview/event', {'ticket': opened['ticket'], 'event': 'ready'})
        rebuilt = self._send_workbench_turn(workbench, maya, 'Try adding Reset again')
        self.assertEqual(self._await_workbench_turn(workbench, maya, None, rebuilt)['preview']['id'], rebuilt)
        self.assertEqual(modes[-1], (first, True))

    def test_preview_receipt_is_pinned_and_child_scoped(self):
        original_run = self.runner.run

        def make(chat, text, history, actions, dispatch):
            result = original_run(chat, text, history, actions, dispatch)
            actions.preview = prepare_preview({'title': 'Rain keys',
                'html': '<!doctype html><html><body><button>'+text+'</button></body></html>'})
            return result

        self.runner.run = make
        self.runner.release.set()
        maya, eli = self.grant('maya'), self.grant('eli')
        identifier = str(uuid4())
        self.assertEqual(self.post('/workbench/send', {'text': 'Play rain', 'request_id': identifier}, grant=maya)[0], 200)
        self.workbench.executor.shutdown(wait=True)
        first, = self.post('/workbench/view', {}, grant=maya)[1]['turns']
        preview = first['preview']
        self.assertEqual(preview['id'], identifier)
        self.assertIsNone(preview['ready_at'])
        self.assertNotIn('html', preview)
        denied = self.post('/workbench/preview/open', {'preview_id': identifier}, grant=eli)[0]
        self.assertEqual(denied, 400)
        status, opened = self.post('/workbench/preview/open', {'preview_id': identifier}, grant=maya)
        self.assertEqual(status, 200)
        request = Request(self.site + opened['url'], headers={'Sec-Fetch-Dest': 'iframe'})
        with urlopen(request, timeout=4) as response:
            self.assertIn('Play rain', response.read().decode())
            self.assertIn('sandbox allow-scripts', response.headers['Content-Security-Policy'])
        for event in ('ready', 'interaction'):
            packet = {'ticket': opened['ticket'], 'event': event}
            self.assertEqual(self.post('/workbench/preview/event', packet, grant=eli)[0], 400)
            self.assertEqual(self.post('/workbench/preview/event', packet, grant=maya)[0], 200)
        self.assertTrue(self.post('/workbench/view', {}, grant=maya)[1]['turns'][0]['preview']['interacted_at'])
        self.grant('maya')
        with self.assertRaises(HTTPError) as error:
            urlopen(request, timeout=4)
        self.assertEqual(error.exception.code, 404)
        error.exception.close()

    def test_gallery_keeps_the_selected_version_across_edits_and_restart(self):
        self.runner.release.set()
        self.workbench.max_turns = 3
        make = self.runner.run

        def make_preview(chat, text, history, actions, dispatch):
            result = make(chat, text, history, actions, dispatch)
            actions.preview = prepare_preview({'title': 'Rain keys',
                'html': '<!doctype html><html><body><button>'+text+'</button></body></html>'})
            return result

        self.runner.run = make_preview
        maya, eli = self.grant('maya'), self.grant('eli')
        status, admission = self.post('/workbench/gallery/open', {}, parent=True)
        self.assertEqual(status, 200)
        parent = admission['grant']

        def get_view(chat_id=None):
            return self.post('/workbench/view', {'chat_id': chat_id}, grant=maya)[1]

        def ready(identifier):
            status, opened = self.post('/workbench/preview/open', {'preview_id': identifier}, grant=maya)
            self.assertEqual(status, 200)
            return self.post('/workbench/preview/event', {'ticket': opened['ticket'], 'event': 'ready'}, grant=maya)[0]

        def complete(chat_id, text, base=None):
            identifier = str(uuid4())
            self.assertEqual(self.post('/workbench/send', {'chat_id': chat_id, 'request_id': identifier,
                                                         'text': text, 'base_preview_id': base}, grant=maya)[0], 200)
            self.workbench.executor.submit(lambda: None).result(timeout=4)
            self.assertEqual(ready(identifier), 200)
            return identifier

        first = complete(None, 'First sound')
        main = get_view()
        self.assertEqual(self.post('/workbench/gallery/pin', {'preview_id': first, 'title': 'My rain machine',
                              'note': 'I kept the high sound.'}, grant=maya)[0], 200)
        self.assertEqual(self.post('/workbench/view', {'chat_id': main['chat_id']}, grant=eli)[0], 400)
        self.assertEqual(self.post('/workbench/chat/new', {'project_id': main['project_id']}, grant=eli)[0], 400)
        self.assertEqual(self.post('/workbench/gallery/pin', {'preview_id': first}, grant=parent)[0], 403)
        status, followup = self.post('/workbench/chat/new', {'project_id': main['project_id']}, grant=maya)
        self.assertEqual(status, 200)
        self.assertEqual(followup['working']['id'], first)
        second = complete(followup['chat_id'], 'Second sound')
        self.assertEqual(get_view()['working']['id'], second)
        self.assertEqual(self.post('/workbench/preview/open', {'preview_id': second}, grant=parent)[0], 400)
        self.assertEqual(self.post('/workbench/gallery/view', {}, grant=parent)[1]['gallery'][0]['preview_id'], first)
        history_status, history = self.post('/workbench/history/view', {'project_id': main['project_id']}, grant=parent)
        self.assertEqual(history_status, 200)
        self.assertEqual([turn['preview']['id'] for turn in history['turns']], [first, second])
        self.assertEqual([turn['inputs'][0]['text'] for turn in history['turns']], ['First sound', 'Second sound'])
        self.assertEqual(self.post('/workbench/history/view', {'project_id': main['project_id']}, grant=eli)[0], 400)
        self.assertEqual(self.post('/workbench/history/preview', {'project_id': 'other',
                                                                  'preview_id': second}, grant=parent)[0], 400)
        status, proof = self.post('/workbench/history/preview', {'project_id': main['project_id'],
                                                                 'preview_id': second}, grant=parent)
        self.assertEqual(status, 200)
        page = Request(self.site + proof['url'], headers={'Sec-Fetch-Dest': 'iframe'})
        with urlopen(page, timeout=4) as response:
            self.assertIn('Second sound', response.read().decode())
        third = complete(followup['chat_id'], 'Branch from the first sound', base=first)
        self.assertIn('First sound', self.runner.actions.previous_preview)
        self.assertNotIn('Second sound', self.runner.actions.previous_preview)

        self.server.shutdown()
        self.open_server()
        maya = self.grant('maya')
        parent = self.post('/workbench/gallery/open', {}, parent=True)[1]['grant']
        resumed = get_view(followup['chat_id'])
        self.assertEqual([version['id'] for version in resumed['versions']], [first, second, third])
        self.assertEqual(resumed['gallery'][0]['note'], 'I kept the high sound.')
        self.assertEqual(resumed['turns'][0]['inputs'][0]['text'], 'Second sound')
        self.assertEqual(self.post('/workbench/gallery/pin', {'preview_id': second}, grant=maya)[0], 400)
        status, changed = self.post('/workbench/gallery/pin', {'preview_id': second,
                                    'expected_preview_id': first}, grant=maya)
        self.assertEqual(status, 200, changed)
        self.assertEqual(changed['gallery'][0]['preview_id'], second)
        self.assertEqual(self.post('/workbench/gallery/remove', {'expected_preview_id': second}, grant=maya)[0], 200)
        self.assertEqual(self.post('/workbench/gallery/view', {}, grant=parent)[1]['gallery'], [])
        self.assertEqual(ready(first), 200)
        self.assertEqual(self.runner.calls, [])

    def test_native_result_arriving_after_stop_cannot_create_a_version(self):
        def late_completion(chat, text, history, actions, dispatch):
            dispatch()
            self.runner.started.set()
            if not self.runner.release.wait(4):
                raise RuntimeError('Test never sent Stop')
            actions.preview = prepare_preview({'title': 'Late version',
                'html': '<!doctype html><html><body>Late</body></html>'})
            return 'COMPLETE', ['A late reply'], {'totalTokens': 12}

        self.runner.run = late_completion
        maya = self.grant('maya')
        identifier = str(uuid4())
        self.assertEqual(self.post('/workbench/send', {'text': 'Make rain', 'request_id': identifier}, grant=maya)[0], 200)
        self.assertTrue(self.runner.started.wait(3))
        self.assertEqual(self.post('/workbench/stop', {'turn_id': identifier}, grant=maya)[0], 200)
        self.runner.release.set()
        self.workbench.executor.submit(lambda: None).result(timeout=4)
        view = self.post('/workbench/view', {}, grant=maya)[1]
        self.assertEqual(view['turns'][0]['status'], 'STOPPED')
        self.assertEqual(view['turns'][0]['answers'], [])
        self.assertEqual(view['versions'], [])
