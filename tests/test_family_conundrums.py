"""Local HTTP/persistence checks with fictional text and no models/audio."""
import importlib.util
import json
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request,urlopen
import unittest
from unittest.mock import patch
if importlib.util.find_spec('sqlalchemy') is None:raise unittest.SkipTest('Optional family dependencies absent.')
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server


class FamilyConundrumTests(unittest.TestCase):
    def setUp(self):
        self.repo=Repository('sqlite:///:memory:',initialize=True)
        self.service=FamilyService(self.repo,'conundrum-test')
        self.server=create_server('127.0.0.1',0,'conundrum-test',self.service.rehearsal)
        self.thread=Thread(target=self.server.serve_forever,kwargs={'poll_interval':.01},daemon=True);self.thread.start()
        self.base=f'http://127.0.0.1:{self.server.server_port}'
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join(2);self.service.close();self.repo.close()
    def post(self,path,payload):
        with urlopen(Request(self.base+path,data=json.dumps(payload).encode(),headers={
            'Content-Type':'application/json','X-Agora-Key':'conundrum-test'}),timeout=3) as response:return json.load(response)
    def test_public_catalog_private_free_selection_and_persisted_brief(self):
        with urlopen(self.base+'/conundrums/catalog') as response:self.assertEqual(json.load(response)['total'],100)
        self.assertEqual(self.post('/conundrums/select',{'interest':'space'})['items'][0]['interest'],'space')
        self.post('/family/setup',dict(context_consent_active=True,parent_name='Fictional parent',child_name='Fictional child'))
        result=self.post('/start',dict(adult_script_consent=True,input_kind='SYNTHETIC_TEXT',conundrum={'id':'LA031','approach':'draw'}))
        sid=result['session_id']
        self.assertEqual(self.repo.session('conundrum-test',sid)['topic'],result['topic'])
        saved=self.repo.session('conundrum-test',sid)['checkpoint']['session_brief']
        self.assertEqual(saved,result['session_brief'])
        self.service.rehearsal.forget();self.post('/family/resume',{'session_id':sid})
        self.assertEqual(self.service.rehearsal.engine.state.session_brief,saved)
        self.assertEqual(self.service.rehearsal.engine.state.turns,{})
        self.post('/family/setup',{'context_consent_active':False})
        self.assertIsNone(self.service.rehearsal.engine)
        self.assertFalse(self.post('/family/library',{})['sources'])
    def test_invalid_selection_is_rejected_before_session_creation(self):
        self.post('/family/setup',dict(context_consent_active=True,parent_name='A',child_name='B'))
        with self.assertRaises(HTTPError) as error:
            self.post('/start',dict(adult_script_consent=True,input_kind='SYNTHETIC_TEXT',conundrum={'id':'LA999'}))
        error.exception.close();self.assertIsNone(self.service.rehearsal.engine)

    def test_selected_guide_reaches_the_coach_as_optional_setup(self):
        from src.ede.guided_reasoner import GuidedReasoner
        from evaluations.coaching_loop.investigation_comparison import TransferFixtureProvider

        self.post('/family/setup', dict(context_consent_active=True, parent_name='A', child_name='B'))
        recommendations = self.post('/session-ideas/recommend', {})
        guides = {item['id']: item for item in recommendations['guides']}
        creative_ids = [f'LG{index}' for index in range(201, 207)]
        self.assertTrue(set(creative_ids).issubset(guides))
        with patch('src.ede.guided_reasoner.OpenAIReasoner', TransferFixtureProvider):
            reasoner = GuidedReasoner(enable_search=False)
        for guide_id in ['LG103', *creative_ids]:
            with self.subTest(guide_id=guide_id):
                selection = {'id': guide_id}
                brief = self.post('/session-ideas/prepare', selection)
                self.assertEqual(brief['opening'], guides[guide_id]['opening'])
                adapted = guide_id in {'LG103', 'LG202'}
                self.assertEqual(brief['origin'], 'SOURCE_ADAPTED_GUIDE' if adapted else 'SOURCE_INSPIRED_GUIDE')
                self.assertTrue(brief['source']['url'].startswith('https://'))
                self.assertTrue(brief['session_guide']['wrap_up'])
                result = self.post('/start', dict(adult_script_consent=True,
                    input_kind='SYNTHETIC_TEXT', starter=selection))
                self.assertEqual(result['session_brief'], brief)
                saved = self.repo.session('conundrum-test', result['session_id'])['checkpoint']
                self.assertEqual(saved['session_brief'], brief)

                snapshot = self.service.rehearsal.engine.state.snapshot(100)
                snapshot['delivery_policy'] = {'fresh_contribution_required': True}
                packet = reasoner.build_context(snapshot)
                self.assertEqual(packet['session_brief']['session_guide'], brief['session_guide'])
                self.assertEqual(packet['session_evidence'], [])
                self.assertNotIn('source', packet['session_brief'])
                self.assertEqual(packet['prepared_investigations']['available'], brief['prepared_investigations'])
                self.post('/control', dict(session_id=result['session_id'], action='end'))
        self.assertFalse(self.post('/family/library', {})['sources'])

    def test_generated_brief_persists_without_becoming_family_evidence(self):
        from tests.test_session_starters import Provider
        from src.session_starters import SessionWorkshop
        provider=Provider();self.service.rehearsal.session_starters=SessionWorkshop(provider)
        self.post('/family/setup',dict(context_consent_active=True,parent_name='A',child_name='B'))
        payload=dict(prompt='Space, robots',request_id='fictional-create-1')
        created=self.post('/session-ideas/generate',payload)
        self.assertEqual(self.post('/session-ideas/generate',payload),created)
        self.assertEqual(len(provider.calls),1)
        created=created['candidates'][1]
        self.assertFalse(self.post('/family/library',{})['sources'])
        opened=self.post('/start',dict(adult_script_consent=True,input_kind='SYNTHETIC_TEXT',starter={'id':created['item']['id']}))
        saved=self.repo.session('conundrum-test',opened['session_id'])['checkpoint']['session_brief']
        self.assertEqual(saved,created['brief'])
        with self.assertRaises(HTTPError) as error:
            self.post('/session-ideas/generate',dict(payload,request_id='another-request'))
        error.exception.close();self.assertEqual(len(provider.calls),1)
        self.service.rehearsal.forget();self.post('/family/resume',{'session_id':opened['session_id']})
        self.assertEqual(self.service.rehearsal.engine.state.session_brief,saved)
        self.post('/family/setup',{'context_consent_active':False})
        self.assertEqual(self.service.rehearsal.session_starters.rows,{})

    def test_five_day_history_informs_openings_without_becoming_current_speech(self):
        from src.ede.context import coaching_context
        from src.session_starters import SessionWorkshop
        from tests.test_family_context import authored_event
        from tests.test_obsidian_projects import TabletopFixtureCompiler
        from tests.test_session_starters import Provider

        scene = json.loads((Path(__file__).resolve().parents[1]
            / 'evaluations' / 'family_context' / 'five_day_bridge.json').read_text(encoding='utf-8'))
        child = 'fictional-maya'
        scope = {'child_id': child}
        self.post('/family/setup', dict(context_consent_active=True, parent_name=scene['parent'],
                                        child_name=scene['child'], **scope))
        provider = Provider()
        workshop = SessionWorkshop(provider)
        self.service.rehearsal.session_starters = workshop
        self.service.worker.compiler = TabletopFixtureCompiler()

        before = self.post('/session-ideas/recommend', scope)
        self.assertEqual(len(before['items']), 3)
        self.assertEqual({row['id'] for row in before['everyday']}, {f'EA{i:03d}' for i in range(1, 14)})
        self.assertEqual(len({item['kind'] for item in before['items']}), 3)
        for index, day in enumerate(scene['days']):
            with patch('src.family.repository.now', return_value=day['date']+'T10:00:00+00:00'):
                session_id = self.post('/start', dict(adult_script_consent=True,
                    input_kind='SYNTHETIC_TEXT', topic=scene['topic'], **scope))['session_id']
            for turn_index, (speaker, words) in enumerate(day['turns']):
                turn = authored_event(session_id, f't{turn_index}', words, speaker)
                turn.update(start_ms=turn_index*100, end_ms=turn_index*100+60)
                self.post('/events', turn)
            if day.get('parent_note'):
                self.post('/family/note', dict(subject_id=child, text=day['parent_note'],
                                               occurred_at=day['date']+'T10:00:00+00:00'))
            self.post('/control', dict(session_id=session_id, action='end'))
            for _ in range(12):
                if not self.service.worker.run_once():
                    break
            else:
                self.fail('Fictional compile queue did not settle.')
            if index == 0:
                options = self.post('/session-ideas/recommend', scope)
                # Maya wants to build a bridge in this conversation. Neither
                # "all the way across" nor her ten-penny criterion asks to return.
                self.assertNotIn('continue', [row['id'] for row in options['rows']])
                self.assertNotIn('continuation', [item['kind'] for item in options['items']])
                history = self.service._starter_context(child)
                self.assertTrue(any('paper bridge' in r['text'] and r['source_refs'] for r in history))

        self.assertFalse(provider.calls)
        # An unrelated parent idea stays separate from this child's bridge history.
        unrelated = self.post('/session-ideas/generate',
            dict(prompt='Why do eclipses happen?', request_id='unrelated-seed', **scope))
        self.assertNotIn('child_context', provider.calls[-1][0])
        self.assertEqual(len(unrelated['candidates']), 3)

        result = self.post('/session-ideas/generate', dict(prompt='Paper bridge and pennies',
            request_id='connected-seed', **scope))
        records = provider.calls[-1][0]['child_context']
        self.assertLessEqual(len(records), 3)
        self.assertTrue(all(set(row) == {'record_kind', 'text', 'basis'} for row in records))
        self.assertIn(scene['days'][-1]['turns'][-1][-1], [row['text'] for row in records])
        self.assertNotIn('poster', json.dumps(records))

        candidate = result['candidates'][0]
        choice = candidate['item']
        self.post('/family/person', dict(kind='CHILD', name='Fictional sibling', person_id='sibling'))
        with self.assertRaises(HTTPError) as error:
            self.post('/session-ideas/prepare', dict(id=choice['id'], child_id='sibling'))
        error.exception.close()
        self.post('/start', dict(adult_script_consent=True, input_kind='SYNTHETIC_TEXT',
                                 starter={'id':choice['id']}, **scope))
        state = self.service.rehearsal.engine.state
        self.assertEqual(state.turns, {})
        self.assertEqual(coaching_context(state.snapshot(0))['session_brief'], candidate['brief'])

        evidence = workshop.dependencies[choice['id']]['source_refs'][0]
        self.post('/family/note', dict(record_id=evidence['source_id'], revision=evidence['revision'],
                                       text='Correction to the original account.'))
        with self.assertRaises(HTTPError) as error:
            self.post('/session-ideas/prepare', dict(id=choice['id'], **scope))
        self.assertEqual(error.exception.code, 400)
        error.exception.close()

    def test_isolated_recording_path_gets_brief_without_persisting_or_opening_microphone(self):
        self.service.recording_test=True
        class Speech:
            mode='SONIOX_STT_LIVE_SERVICE'
            def readiness(self):return {'enabled':True,'provider':self.mode}
        self.service.rehearsal.transcribe=Speech()
        result=self.post('/start',dict(adult_script_consent=True,input_kind='ADULT_AUDIO',conundrum={'id':'LA043'},share_recording_transcript=False))
        self.assertEqual(result['session_brief']['conundrum_id'],'LA043')
        self.assertIsNone(self.service.rehearsal.context_session)
        self.assertIsNone(self.service.rehearsal.live)
        self.assertEqual(self.service.rehearsal.engine.state.turns,{})
