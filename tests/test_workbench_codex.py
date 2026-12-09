from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from src.family.workbench_codex import CodexUnavailable, WorkbenchCodex
from src.family.workbench_preview import PROJECT_EDIT_REPLY_SCHEMA, PROJECT_REPLY_SCHEMA, prepare_preview_edit


class WorkbenchCodexTests(TestCase):
    @staticmethod
    def live_runner():
        runner = WorkbenchCodex('codex', model='example-model')
        runner.process = MagicMock()
        runner.process.poll.return_value = None
        runner.cwd = 'isolated-workspace'
        return runner

    @staticmethod
    def actions(turn_id, previous_turn_id=None, erased_inputs=(), **options):
        return SimpleNamespace(turn_id=turn_id, previous_turn_id=previous_turn_id, erased_inputs=erased_inputs,
                               usage=None, first_reply_at=None, cancelled=False, drain=lambda: (), **{
                                   **dict(previous_preview=None, previous_title=None, full_preview_only=False),
                                   **options})

    @staticmethod
    def usage_event(thread_id, turn_id, input_tokens, output_tokens, cached=0, cache_write=0):
        total = dict(totalTokens=input_tokens + output_tokens, inputTokens=input_tokens, outputTokens=output_tokens,
                     cachedInputTokens=cached, cacheWriteInputTokens=cache_write, reasoningOutputTokens=0)
        return dict(method='thread/tokenUsage/updated',
                    params=dict(threadId=thread_id, turnId=turn_id, tokenUsage=dict(total=total, last={'totalTokens': 7})))

    @staticmethod
    def finish_turn(receive, thread_id, turn_id, preview=None):
        turn = dict(id=turn_id, status='completed')
        item = dict(id='answer', type='agentMessage', text=json.dumps(dict(reply='Try it.', preview=preview)))
        receive(dict(method='item/completed', params=dict(threadId=thread_id, turnId=turn_id, item=item)))
        receive(dict(method='turn/completed', params=dict(threadId=thread_id, turn=turn)))
        return {'turn': turn}

    def test_relative_edit_saves_a_complete_document_and_next_turn_sees_the_new_basis(self):
        runner = self.live_runner()
        before = '<html><body><button>Tap</button></body></html>'
        after = before.replace('Tap</button>', 'Tap</button><button>Reset</button>')
        edit = dict(base_sha256=sha256(before.encode()).hexdigest(), replacements=[
            dict(before='Tap</button>', after='Tap</button><button>Reset</button>')])
        first, second, third = (self.actions('first'),
                               self.actions('second', 'first', previous_preview=before, previous_title='Counter'),
                               self.actions('third', 'second', previous_preview=after, previous_title='Counter'))
        turns = iter((('first', dict(title='Counter', html=before)), ('second', edit), ('third', None)))

        def respond(method, params, receive=None):
            if method == 'thread/start':
                return {'thread': {'id': 'warm'}}
            turn_id, result = next(turns)
            return self.finish_turn(receive, 'warm', turn_id, result)

        with patch.object(runner, '_call', side_effect=respond) as rpc:
            for actions in (first, second, third):
                self.assertEqual(runner.run('child', 'Try', [], actions, lambda: None)[0], 'COMPLETE')
        self.assertTrue(second.used_preview_edit)
        self.assertEqual(second.preview, dict(title='Counter', html=after))
        _, first_turn, second_turn, third_turn = [call.args[1] for call in rpc.call_args_list]
        self.assertEqual(first_turn['outputSchema'], PROJECT_REPLY_SCHEMA)
        self.assertEqual(second_turn['outputSchema'], PROJECT_EDIT_REPLY_SCHEMA)
        self.assertIn(edit['base_sha256'], second_turn['input'][0]['text'])
        self.assertNotIn('Saved working project source', second_turn['input'][0]['text'])
        self.assertIn(json.dumps(after), third_turn['input'][0]['text'])
        self.assertIn(sha256(after.encode()).hexdigest(), third_turn['input'][0]['text'])

    def test_rejects_wrong_or_ambiguous_basis_overlaps_and_invalid_final_markup(self):
        source = '<html><body>banana<span>first</span><span>second</span></body></html>'
        digest = sha256(source.encode()).hexdigest()
        for replacements, expected in [
            ([dict(before='banana', after='orange')], 'different working version'),
            ([dict(before='ana', after='er')], 'exactly once'),
            ([dict(before='bananas', after='orange')], 'exactly once'),
            ([dict(before='banana<span>', after='orange'), dict(before='<span>first', after='one')], 'overlap'),
            ([dict(before='banana', after='<iframe src="https://example.com"></iframe>')], 'no external links'),
            ([dict(before='banana', after='banana')], 'must change'),
        ]:
            with self.subTest(replacements=replacements):
                with self.assertRaisesRegex(ValueError, expected):
                    prepare_preview_edit(dict(base_sha256='' if 'version' in expected else digest,
                                              replacements=replacements), source=source, title='Test', digest=digest)

    def test_usage_sums_native_calls_once_and_matches_the_accepted_turn(self):
        runner = self.live_runner()
        first = self.actions('one')
        second = self.actions('two', 'one')
        ids_seen = []

        def respond(method, params, receive=None):
            if method == 'thread/start':
                return {'thread': {'id': 'warm'}}
            ids_seen.append(method)
            if len(ids_seen) == 1:
                receive(self.usage_event('warm', 'one', 100, 30, 20, 50))
                return self.finish_turn(receive, 'warm', 'one')
            self.finish_turn(receive, 'warm', 'one')
            receive(self.usage_event('warm', 'one', 400, 20))
            receive(self.usage_event('other', 'two', 900, 50))
            receive(self.usage_event('warm', 'two', 170, 50, 35, 90))
            receive(self.usage_event('warm', 'two', 190, 70, 45, 93))
            return self.finish_turn(receive, 'warm', 'two')

        with patch.object(runner, '_call', side_effect=respond) as rpc:
            self.assertEqual(runner.run('child', 'One', [], first, lambda: None)[2]['totalTokens'], 130)
            state, _, usage = runner.run('child', 'Two', [], second, lambda: None)
        self.assertEqual(state, 'COMPLETE')
        self.assertEqual([call.args[0] for call in rpc.call_args_list], ['thread/start', 'turn/start', 'turn/start'])
        self.assertEqual(usage, dict(totalTokens=130, inputTokens=90, outputTokens=40, cachedInputTokens=25,
                                     cacheWriteInputTokens=43, reasoningOutputTokens=0, accounting='TURN_DELTA',
                                     coverage='COMPLETE', requestedModel='example-model'))

    def test_missing_receipt_is_unknown_until_the_next_baseline_and_reset_is_independent(self):
        runner = self.live_runner()
        snapshots = iter([('one', 'first', 100), ('two', 'first', None), ('three', 'first', 300),
                          ('four', 'first', 320), ('five', 'rebuilt', 25)])
        thread_ids = iter(['first', 'rebuilt'])

        def respond(method, params, receive=None):
            if method == 'thread/start':
                return {'thread': {'id': next(thread_ids)}}
            turn_id, thread_id, input_tokens = next(snapshots)
            self.assertEqual(params['threadId'], thread_id)
            if input_tokens is not None:
                receive(self.usage_event(thread_id, turn_id, input_tokens, 0))
            return self.finish_turn(receive, thread_id, turn_id)

        with patch.object(runner, '_call', side_effect=respond):
            previous = None
            for turn_id, tokens in [('one', 100), ('two', None), ('three', None), ('four', 20), ('five', 25)]:
                with self.subTest(turn=turn_id):
                    actions = self.actions(turn_id, previous, ('erased',) if turn_id == 'five' else ())
                    state, _, usage = runner.run('child', 'Try', ['History'], actions, lambda: None)
                    self.assertEqual(state, 'COMPLETE')
                    self.assertEqual(None if usage is None else usage['totalTokens'], tokens)
                    previous = turn_id

    def test_usage_observed_before_a_disconnect_remains_partial(self):
        runner = self.live_runner()
        actions = self.actions('one')

        def respond(method, params, receive=None):
            if method == 'thread/start':
                return {'thread': {'id': 'first'}}
            return {'turn': {'id': 'one'}}

        with patch.object(runner, '_call', side_effect=respond), patch.object(runner, '_next', side_effect=[
                self.usage_event('first', 'one', 20, 5), CodexUnavailable('CODEX_DISCONNECTED')]):
            with self.assertRaisesRegex(CodexUnavailable, 'CODEX_DISCONNECTED'):
                runner.run('child', 'Try', [], actions, lambda: None)
        self.assertEqual(actions.usage['coverage'], 'PARTIAL')
        self.assertEqual(actions.usage['totalTokens'], 25)

    def test_private_profile_and_text_only_thread_use_current_protocol(self):
        runner = WorkbenchCodex('codex')
        self.addCleanup(runner.close)
        process = MagicMock()
        process.poll.return_value = 0
        process.stdout = StringIO()
        with patch.dict(os.environ, {'CODEX_HOME': 'parent-profile'}), \
                patch('src.family.workbench_codex.subprocess.Popen', return_value=process) as spawn, \
                patch.object(runner, '_call') as rpc, patch.object(runner, '_write'):
            actions = MagicMock()
            actions.cancelled = False
            actions.previous_preview = None
            actions.first_reply_at = None
            disabled_skills = []

            def respond(method, params, receive=None):
                if method == 'initialize':
                    self.assertTrue(params['capabilities']['experimentalApi'])
                if method == 'config/read':
                    return {'config': {'model_provider': 'agora-openai', 'default_permissions': 'agora-workbench'}}
                if method == 'skills/list':
                    self.assertEqual(params, {'cwds':[runner.cwd], 'forceReload':True})
                    return {'data':[{'cwd':runner.cwd, 'errors':[],
                                     'skills':[{'path':'operator/SKILL.md', 'enabled':not disabled_skills}]}]}
                if method == 'skills/config/write':
                    self.assertEqual(params, {'path':'operator/SKILL.md', 'enabled':False})
                    disabled_skills.append(params['path'])
                if method == 'thread/start':
                    self.assertEqual(disabled_skills, ['operator/SKILL.md'])
                    self.assertEqual(params['environments'], [])
                    self.assertTrue(params['ephemeral'])
                    return {'thread': {'id': 'thread-1'}}
                if method == 'turn/start':
                    self.assertNotIn('sandboxPolicy', params)
                    self.assertIn('preview', params['outputSchema']['required'])
                    turn = {'id': 'turn-1', 'status': 'completed'}
                    item = {'id': 'answer', 'type': 'agentMessage', 'text': '{"reply":"Try it.","preview":null}'}
                    receive({'method': 'item/completed', 'params': {'threadId': 'thread-1', 'turnId': 'turn-1',
                                                                     'item': item}})
                    receive({'method': 'turn/completed', 'params': {'threadId': 'thread-1', 'turn': turn}})
                    return {'turn': turn}

            rpc.side_effect = respond
            self.assertEqual(runner.run('child', 'How could this work?', [], actions, lambda: None)[0], 'COMPLETE')
            profile = Path(spawn.call_args.kwargs['env']['CODEX_HOME'])
            workspace = Path(spawn.call_args.kwargs['cwd'])
            self.assertEqual(profile.parent, workspace.parent)
            self.assertNotEqual(profile, workspace)
            self.assertTrue(profile.is_dir())
            self.assertTrue(workspace.is_dir())
            self.assertEqual(os.environ['CODEX_HOME'], 'parent-profile')
            self.assertIn('features.shell_tool=false', spawn.call_args.args[0])
        runner.close()
        self.assertFalse(profile.exists())

    def test_skills_that_remain_enabled_block_the_thread(self):
        runner = WorkbenchCodex('codex')
        process = MagicMock()
        process.poll.return_value = 0
        process.stdout = StringIO()
        with patch('src.family.workbench_codex.subprocess.Popen', return_value=process), \
                patch.object(runner, '_write'), patch.object(runner, '_call') as rpc:
            rpc.side_effect = [None, {'config':{'model_provider':'agora-openai',
                                                'default_permissions':'agora-workbench'}}, None]
            with patch.object(runner, '_enabled_skills', return_value=['operator/SKILL.md']):
                with self.assertRaisesRegex(CodexUnavailable, 'CODEX_PROFILE_UNSUPPORTED'):
                    runner.connect()
            self.assertIsNone(runner.process)
            self.assertIsNone(runner.directory)
            self.assertEqual([call.args[0] for call in rpc.call_args_list],
                             ['initialize', 'config/read', 'skills/config/write'])
