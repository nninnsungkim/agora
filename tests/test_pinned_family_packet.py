"""Consent, provenance and session pinning on the live service; no provider traffic."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4
from tempfile import TemporaryDirectory

from src.ede.context import coaching_request_context
from src.ede.contracts import validate_reasoning
from src.ede.fast_card import generate
from src.family.repository import Repository,ref
from src.family.service import FamilyService
from tests.test_family_context import authored_event


class PinnedFamilyPacket(TestCase):
    def setUp(self):
        self.repo=Repository('sqlite:///:memory:',initialize=True)
        self.addCleanup(self.repo.close)
        self.service=FamilyService(self.repo,'family')
        self.addCleanup(self.service.close)
        self.service.onboard(dict(context_consent_active=True,parent_name='Casey',child_name='Maya',child_id='maya'))
        self.repo.add_person('family','CHILD','Sibling','sibling')
        self.app=self.service.rehearsal

    def memory(self, kind, words,child='maya',**extra):
        return self.repo.put_source('family',external_key=str(uuid4()),text_value=words,subject_id=child,
            kind='PARENT_NOTE',data=dict(origin='FAMILY_NOTEBOOK',memory_kind=kind,**extra),queue=False)

    def start(self):
        return self.app.begin_context(dict(adult_script_consent=True,child_id='maya',topic='Fossil tracks'))['session_id']

    def test_both_paths_keep_attributed_evidence_and_respect_parent_exclusion(self):
        idea=self.memory('CHILD_IDEA','Make fossil tracks in clay and compare the spacing.')
        self.memory('OPEN_QUESTION','Would two fossil tracks look alike after rain?')
        self.memory('GRADE','Third grade')
        self.memory('THINKING_HABIT','Always checks the measurements')
        self.memory('INTEREST_ACTIVITY','Sailing','sibling')
        self.memory('DO_NOT_RAISE','car racing')
        self.service.note(dict(text='Fossil tracks next to the car racing poster.',subject_id='maya'))
        sid=self.start()
        self.app.ingest(sid,authored_event(sid,'c1','I can press two feet into the clay.'))
        snapshot=self.app.engine.state.snapshot(2000)
        slow=coaching_request_context(snapshot)
        self.assertIn('Third grade',str(slow['child_brief']))
        self.assertNotIn('measurements',str(slow['child_brief']))
        self.assertNotIn('Sailing',str(slow))
        self.assertNotIn('racing poster',str(slow))
        self.assertLessEqual(len(json.dumps(slow['child_brief'],ensure_ascii=False)),1200)
        entry,=slow['topic_links']['ideas']
        self.assertEqual(entry['text'],idea['text'])
        self.assertIn('after rain',str(slow['topic_links']['open_questions']))
        provider=Mock()
        reasoner=SimpleNamespace(provider=provider,fast_model=None)
        provider.request.return_value={'card':dict(kind='ELICIT',message='How could you compare the spacing?',
            evidence_turn_ids=['c1'],context_source_ids=[entry['source_id']])}
        result,_=generate(reasoner,snapshot)
        packet=provider.request.call_args.args[0]
        self.assertEqual(packet['topic_links'],slow['topic_links'])
        self.assertEqual(packet['child_brief'],slow['child_brief'])
        self.assertNotIn('historical_evidence',packet)
        validate_reasoning(result,snapshot)
        refs=next(r['source_refs'] for r in snapshot['context_source_manifest'] if r['context_source_id']==entry['source_id'])
        self.assertEqual(refs,[ref(idea)])
        result['guidance']['message']='What about car racing?'
        with self.assertRaisesRegex(ValueError,'FAMILY_EXCLUDED_TOPIC'):
            validate_reasoning(result,snapshot)
        provider.request.return_value['card']['context_source_ids']=['foreign']
        with self.assertRaisesRegex(ValueError,'INVALID_HISTORICAL_SOURCE'):
            generate(reasoner,snapshot)

    def test_updates_pend_while_explicit_erasure_retires_only_linked_cards(self):
        earlier=self.memory('IDEA','Compare fossil tracks left in wet clay.')
        another=self.memory('OPEN_QUESTION','Why do fossil tracks face north?')
        with patch.object(self.service,'pack',wraps=self.service.pack) as pack:
            sid=self.start()
            state=self.app.engine.state
            initial=deepcopy(state.topic_links)
            version=self.repo.status('family')['version']
            self.app.ingest(sid,authored_event(sid))
            self.assertEqual(version,self.repo.status('family')['version'])
            added=self.memory('OPEN_QUESTION','Can we measure fossil tracks in dry clay?')
            self.app.view(sid,include_diagnostics=False)
            self.assertEqual(initial,state.topic_links)
            self.assertEqual(self.app.pending_context_version,self.repo.status('family')['version'])
            for index,s in enumerate([earlier,another]):
                state.display_history.append(dict(display_id=f'd{index}',rendered_at_ms=100,invalidated=False,
                    guidance=dict(message=s['text'],evidence_turn_ids=['c1']),context_sources=[ref(s)]))
            self.service.erase(dict(record_id=earlier['id'],revision=1))
            self.assertTrue(state.display_history[0]['invalidated'])
            self.assertNotIn('guidance',state.display_history[0])
            self.assertFalse(state.display_history[1]['invalidated'])
            self.assertNotIn(earlier['text'],str(state.snapshot(2000)))
            self.assertEqual(pack.call_count,1)
            self.app.control(sid,'end')
            self.start()
            self.assertEqual(pack.call_count,2)
            self.assertIn(added['text'],str(self.app.engine.state.topic_links))
            self.service.onboard(dict(context_consent_active=False))
            self.assertIsNone(self.app.engine)

    def test_restoring_an_open_session_preserves_its_selection_and_end_discards_the_packet(self):
        original=self.memory('IDEA','Use clay to make fossil tracks.')
        sid=self.start()
        self.app.ingest(sid,authored_event(sid))
        version=self.app.engine.state.family_context_version
        added=self.memory('IDEA','Use paint to make fossil tracks.')
        self.app.forget()
        with patch.object(self.service,'pack',side_effect=AssertionError('unexpected repack')):
            self.app.restore(sid)
            self.assertEqual(version,self.app.engine.state.family_context_version)
            self.assertIn(original['text'],str(self.app.engine.state.topic_links))
            self.assertNotIn(added['text'],str(self.app.engine.state.topic_links))
            self.app.control(sid,'end')
        closed=self.repo.session('family',sid)
        self.assertNotIn('pinned_pack',closed['checkpoint'])
        self.repo.checkpoint('family',sid,{'pinned_pack':{'old':True}})
        self.assertEqual(self.repo.session('family',sid)['status'],'ENDED')

    def test_expired_history_is_removed_from_an_idle_checkpoint_but_its_own_conversation_resumes(self):
        from src.family.session_pack import prune_idle_checkpoints
        expired=self.memory('IDEA','Use brown paint to trace the fossil tracks.')
        kept=self.memory('IDEA','Use gray clay to copy the fossil tracks.')
        sid=self.start()
        words='I can try tracing one toe first.'
        self.app.ingest(sid,authored_event(sid,'own',words))
        old=self.repo.session('family',sid)['checkpoint']
        old['display_history']=[dict(display_id='shown',guidance={'message':expired['text']},
                                     issued_at_ms=100,automatic=True,rendered_at_ms=105,context_sources=[])]
        self.repo.checkpoint('family',sid,old)
        self.app.forget()
        with self.repo.transaction() as c:
            prune_idle_checkpoints(c,'family',[expired['id']])
        row=self.repo.session('family',sid)
        self.assertNotIn(expired['text'],str(row['checkpoint']))
        self.assertIn(kept['text'],str(row['checkpoint']['pinned_pack']))
        self.assertEqual(row['checkpoint']['display_history'][0]['rendered_at_ms'],105)
        self.app.restore(sid)
        self.assertEqual(self.app.engine.state.turns['own']['text'],words)
        self.assertNotIn(expired['text'],str(self.app.engine.state.snapshot(2000)))

    def test_vault_worker_skips_all_disk_access_while_35_turns_are_stored(self):
        with TemporaryDirectory() as directory:
            svc=FamilyService(self.repo,'vault-fixture',vault_path=directory,vault_child_id='local-child')
            try:
                svc.onboard(dict(context_consent_active=True,parent_name='Casey',child_name='Maya'))
                app=svc.rehearsal
                with patch.object(svc,'pack',wraps=svc.pack) as pack:
                    sid=app.begin_context(dict(adult_script_consent=True,child_id='local-child',topic='Clay tracks'))['session_id']
                    start_version=app.engine.state.family_context_version
                    with patch.object(svc.vault,'_render',wraps=svc.vault._render) as render, patch.object(
                            svc.vault,'_check_marker',side_effect=AssertionError('live disk access')):
                        for i in range(35):
                            e=authored_event(sid,str(i),f'There are {i} marks in the clay.')
                            e.update(start_ms=i*1000,end_ms=i*1000+500)
                            app.ingest(sid,e,include_diagnostics=False)
                            app.view(sid,include_diagnostics=False)
                            svc.vault.sync_once()
                        self.assertEqual(pack.call_count,1)
                        self.assertEqual(render.call_count,0)
                        self.assertEqual(start_version,app.engine.state.family_context_version)
                    app.control(sid,'end')
                    svc.vault.sync_once()
                    self.assertEqual(svc.vault.status,'SYNCED')
            finally:
                svc.close()
