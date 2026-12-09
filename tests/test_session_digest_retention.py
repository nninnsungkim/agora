import importlib.util
import unittest
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

if importlib.util.find_spec('sqlalchemy') is None:
    raise unittest.SkipTest('Family Context dependencies required.')

from sqlalchemy import select
from src.family.compiler import CompilerWorker
from src.family.models import claims, claim_topics, links, revisions, session_digests, sessions, sources
from src.family.repository import ContextError, Repository, ref, stable
from src.family.retention import sweep
from src.family.service import FamilyService
from src.family.starter_context import past_session_context, starter_context
from src.family.vault import LocalVault


class SummaryFixture:
    mode='AUTHORED_FIXTURE_NOT_AI'

    def compile(self, packet):
        turns=packet['sources']
        result=[]
        for s in turns[:2]:
            result.append(dict(kind='INTEREST_TOPIC',subject_id='child',entity_id=None,
                text='Dinosaur fossils.' if s['text'].startswith('Dinosaurs') else 'Moon rocks.',
                source_refs=[ref(s)],basis='EXPLICIT',valid_from=None,valid_to=None))
        result.append(dict(kind='SESSION_SUMMARY',subject_id=None,entity_id=None,text='The child contrasted fossils and moon rocks.',
            source_refs=[ref(s) for s in turns[:2]],basis='OBSERVED',valid_from=None,valid_to=None))
        question=next((s for s in turns if 'crater edge' in s['text']),None)
        if question:
            result.append(dict(kind='OPEN_QUESTION',subject_id='child',entity_id=None,
                text='Which information can the rim of a crater provide?',source_refs=[ref(question)],
                basis='EXPLICIT',valid_from=None,valid_to=None))
        return dict(entities=[],claims=result,links=[],supersedes=[])


class SessionDigestRetention(unittest.TestCase):
    def setUp(self):
        self.db=Repository('sqlite:///:memory:',initialize=True)
        self.addCleanup(self.db.close)
        self.family='home'
        self.db.configure('home',True)
        for kind,id in [('PARENT','parent'),('CHILD','child'),('CHILD','other')]:
            self.db.add_person('home',kind,id,id)
        self.db.begin('home','session','parent','child','Dinosaur fossils and moon rocks')
        self.start=datetime.now(timezone.utc)
        self.turns=[]
        for i,text in enumerate(('Dinosaurs leave fossils and footprints.', 'Moon rocks show impacts.',
                              'What does the crater edge tell us?', 'Do not retain this fourth raw line.')):
            self.turns.append(self.db.put_source('home',external_key='turn:'+str(i),kind='TRANSCRIPT',
                text_value=text,subject_id='child',session_id='session',occurred_at=(self.start+timedelta(seconds=i)).isoformat(),
                data=dict(speaker='CHILD',transcript_status='FINAL',input_kind='SYNTHETIC_TEXT',turn_id=f't{i}',
                          asr_confidence=.99,text=text),queue=False))
        self.db.checkpoint('home','session',{'private':self.turns[-1]['text']},status='ENDED')
        self.db.enqueue('home','session:session')
        self.assertTrue(CompilerWorker(self.db,SummaryFixture(),'home').run_once())
        self.did=stable('home','session-digest','session')

    def expire(self):
        self.assertEqual(sweep(self.db,'home',at=self.start+timedelta(days=31)),('CHECKED',4))

    def test_expiry_preserves_grounded_summary_and_interest_without_revealing_transcript(self):
        with self.db.transaction() as c:
            self.assertTrue(c.scalar(select(session_digests.c.sections)))
        self.assertEqual(sweep(self.db,'home',at=self.start+timedelta(days=29)),('CHECKED',0))
        self.expire()
        self.assertEqual(sweep(self.db,'home',at=self.start+timedelta(days=31)),('ALREADY_CHECKED',0))
        data=self.db.listing('home')
        self.assertEqual([s['kind'] for s in data['sources']],['SESSION_DIGEST'])
        digest=data['sources'][0]
        self.assertEqual(len(digest['data']['quotes']),3)
        self.assertNotIn(self.turns[-1]['text'],str(data))
        self.assertEqual({r['to_id'] for r in data['links'] if r['relation']=='REBASED_FROM'},
                         {s['id'] for s in self.turns[:3]})
        self.assertIn('Dinosaur fossils.',[r['text'] for r in starter_context(self.db,'home','child','dinosaur fossils')])
        self.assertEqual(past_session_context(self.db,'home','child')[0]['evidence'][0]['id'],self.did)
        self.assertTrue(any(
            r['record_kind']=='OPEN_QUESTION' and r['source_refs']==[ref(digest)] for r in
            starter_context(self.db,'home','child','crater rim information')))
        self.assertFalse(past_session_context(self.db,'home','other'))
        service=FamilyService(self.db,'home')
        self.addCleanup(service.close)
        packet=service.pack('child','dinosaur fossils',parent_id='parent')
        self.assertTrue(any(c['text']=='Dinosaur fossils.' and c['source_refs']==[ref(digest)] for c in packet['records']))
        crater=service.pack('child','information about the rim of a crater',parent_id='parent')
        self.assertTrue(any(c['text']=='Which information can the rim of a crater provide?'
                            and c['source_refs']==[ref(digest)] for c in crater['records']))
        with self.db.transaction() as c:
            self.assertFalse(c.scalar(select(revisions.c.source_id)))
            self.assertEqual(c.scalar(select(sessions.c.checkpoint)),{})
        with self.assertRaisesRegex(ContextError,'SOURCE_NOT_FOUND'):
            self.db.source('home',self.turns[0]['id'])

    def test_expiry_keeps_only_allowlisted_beta_numbers_without_text(self):
        self.db.checkpoint('home','session',{'beta_metrics':{
            'rendered_valid':2,'child_audio_to_paint_median_ms':None,'parent words':'a quote',
            'text_requests':'a quote'},'private':self.turns[-1]['text']},status='ENDED')
        self.expire()
        self.assertEqual(self.db.session('home','session')['checkpoint'], {'beta_metrics':{
            'rendered_valid':2,'child_audio_to_paint_median_ms':None}})

    def test_erasing_a_retained_quote_after_expiry_removes_dependent_claims_and_keeps_other_evidence(self):
        self.expire()
        self.db.erase_source('home',self.turns[0]['id'],1)
        digest=self.db.source('home',self.did)
        self.assertEqual(digest['revision'],2)
        data=self.db.listing('home')
        self.assertNotIn('Dinosaurs leave',str(data))
        self.assertNotIn('contrasted fossils',str(data))
        self.assertEqual({c['text'] for c in data['claims']},{'Moon rocks.','Which information can the rim of a crater provide?'})
        self.assertTrue(all(c['source_refs']==[ref(digest)] for c in data['claims']))
        self.assertTrue(starter_context(self.db,'home','child','moon rocks'))
        self.db.erase_source('home',self.did,2)
        self.assertFalse(self.db.listing('home')['claims'])
        with self.db.transaction() as c:
            self.assertFalse(c.scalar(select(session_digests.c.session_id)))

    def test_live_family_is_deferred_and_withdrawal_erases_staged_digest(self):
        self.db.begin('home','next','parent','child','Choose a question')
        self.assertEqual(sweep(self.db,'home',at=self.start+timedelta(days=32)),('LIVE',0))
        self.assertEqual(self.db.source('home',self.turns[0]['id'])['revision'],1)
        self.db.configure('home',False)
        with self.db.transaction() as c:
            for table in (session_digests,sources,claims,links,revisions,sessions):
                self.assertIsNone(c.execute(select(table)).first())

    def test_retention_defers_an_active_service_then_skips_over_abandoned_live_session(self):
        self.db.begin('home','abandoned','parent','child','A different day')
        own_turn={'text':'We should count tadpoles.'}
        self.db.checkpoint('home','abandoned',dict(turns={'today':own_turn},controls={'coaching':True}))
        service=FamilyService(self.db,'home')
        self.addCleanup(service.close)
        due=self.start+timedelta(days=31)
        service.rehearsal.phase='live'
        self.assertEqual(sweep(self.db,'home',at=due,live_session=service.worker.live_session),('LIVE',0))
        service.rehearsal.phase='idle'
        self.assertEqual(sweep(self.db,'home',at=due,live_session=service.worker.live_session),('CHECKED',4))
        self.assertEqual(self.db.session('home','abandoned')['status'],'LIVE')
        self.assertEqual(self.db.session('home','abandoned')['checkpoint']['turns'],{'today':own_turn})

    def test_selective_ended_checkpoint_purge_keeps_an_unrelated_session_recovers_linkless_copies(self):
        clean=dict(turns={'f':{'text':'A plum floats.'}},review={'question':'Do smaller plums float too?'})
        checkpoints={'unrelated':clean,'linked':{'review':{'context_source_id':'source:'+self.turns[0]['id']}},
            'verbatim':{'review':'Earlier you said “Dinosaurs leave fossils and footprints” so what changed?'},
            'legacy':{'historical_evidence':[{'some_unkeyed_text':'Previously extracted content'}]}}
        for sid,data in checkpoints.items():
            self.db.begin('home',sid,'parent','child','About a plum')
            self.db.checkpoint('home',sid,data,status='ENDED')
        self.expire()
        self.assertEqual(self.db.session('home','unrelated')['checkpoint'],clean)
        for sid in ('session','linked','verbatim','legacy'):
            self.assertEqual(self.db.session('home',sid)['checkpoint'],{},sid)

    def test_correction_rebuilds_staged_summary_without_old_quote_and_other_household_cannot_read_or_erase(self):
        original=self.turns[0]
        fixed=self.db.put_source('home',external_key=original['external_key'],text_value='Moon rocks have small pits.',
            kind='TRANSCRIPT',subject_id='child',session_id='session',expected_revision=1,
            occurred_at=original['occurred_at'],data=dict(original['data'],text='Moon rocks have small pits.'))
        with self.db.transaction() as c:
            self.assertNotIn(original['text'],str(c.scalar(select(session_digests.c.sections))))
        self.assertTrue(CompilerWorker(self.db,SummaryFixture(),'home').run_once())
        self.expire()
        digest=self.db.source('home',self.did)
        self.assertIn(fixed['text'],digest['text'])
        self.assertNotIn(original['text'],str(digest))
        self.db.configure('unrelated',True)
        with self.assertRaisesRegex(ContextError,'SOURCE_NOT_FOUND'):
            self.db.source('unrelated',self.did)
        with self.assertRaisesRegex(ContextError,'SOURCE_REVISION_CONFLICT'):
            self.db.erase_source('unrelated',self.did,1)
        self.assertEqual(self.db.source('home',self.did),digest)

    def test_bookmark_prioritizes_one_of_three_quotes_and_scrubs_full_text_copy(self):
        turn=self.turns[-1]
        note=self.db.put_source('home',external_key='highlight:1',text_value=turn['text'],kind='PARENT_NOTE',
            subject_id='child',data=dict(origin='FAMILY_NOTEBOOK',memory_kind='HIGHLIGHT',source_refs=[ref(turn)]),
            queue=False)
        self.expire()
        digest=self.db.source('home',self.did)
        self.assertEqual(len(digest['data']['quotes']),3)
        self.assertEqual(digest['data']['quotes'][0]['source_id'],turn['id'])
        self.assertEqual(self.db.source('home',note['id'])['data']['source_refs'],[ref(digest)])
        self.db.erase_source('home',turn['id'],1)
        self.assertNotIn(turn['text'],str(self.db.listing('home')))

    def test_a_different_quote_removal_preserves_confirmed_line_and_topic_alias(self):
        first,second=self.turns[:2]
        mark=self.db.put_source('home',external_key='mark-second',text_value=second['text'],kind='PARENT_NOTE',
            subject_id='child',data=dict(origin='FAMILY_NOTEBOOK',memory_kind='HIGHLIGHT',source_refs=[ref(second)]),
            queue=False)
        with self.db.transaction() as c:
            id=c.scalar(select(claims.c.id).where(claims.c.text=='Moon rocks.'))
            c.execute(claim_topics.insert().values(claim_id=id,family_id='home',topics=['geology'],aliases=['지질학']))
        self.expire()
        self.db.erase_source('home',first['id'],1)
        digest=self.db.source('home',self.did)
        self.assertEqual(self.db.source('home',mark['id'])['data']['source_refs'],[ref(digest)])
        self.assertEqual(self.db.source('home',mark['id'])['text'],second['text'])
        self.assertEqual(next(r for r in self.db.listing('home')['claims'] if r['id']==id)['aliases'],['지질학'])

    def test_compiler_cannot_retain_a_fourth_full_turn_in_a_claim(self):
        raw=self.turns[-1]
        with self.db.transaction() as c:
            other=dict(c.execute(select(claims).limit(1)).mappings().one())
            c.execute(claims.insert().values(**dict(other,id='verbatim',text='The child said: '+raw['text'],
                                                     source_refs=[ref(raw)])))
        for item in self.turns[:3]:
            self.db.put_source('home',external_key='starred:'+item['id'],text_value=item['text'],
                subject_id='child',kind='PARENT_NOTE',data=dict(origin='FAMILY_NOTEBOOK',memory_kind='HIGHLIGHT',
                source_refs=[ref(item)]),queue=False)
        self.expire()
        self.assertNotIn(raw['text'],str(self.db.listing('home')))

    def test_parent_correction_survives_as_parent_account_and_dismissed_claim_does_not_reappear(self):
        from src.family.child_memory import normalized
        first,second=self.turns[:2]
        base=dict(origin='FAMILY_NOTEBOOK',basis='PARENT_REPORTED',memory_kind='INTEREST_TOPIC')
        self.db.put_source('home',external_key='dismissed',subject_id='child',text_value='Dismissed',
            kind='PARENT_NOTE',data=dict(base,replaces=['INTEREST_TOPIC',normalized('Moon rocks.')],
            decision='DISMISS',source_refs=[ref(second)]),queue=False)
        edit=self.db.put_source('home',external_key='revised',subject_id='child',text_value='She likes prehistoric tracks.',
            kind='PARENT_NOTE',data=dict(base,replaces=['INTEREST_TOPIC',normalized('Dinosaur fossils.')],
                                         source_refs=[ref(first)]),queue=False)
        self.expire()
        data=self.db.listing('home')
        self.assertFalse(any(c['kind']=='INTEREST_TOPIC' for c in data['claims']))
        surviving=self.db.source('home',edit['id'])
        self.assertEqual(surviving['data']['basis'],'PARENT_REPORTED')
        self.assertNotIn('replaces',surviving['data'])
        self.assertEqual(surviving['data']['retained_originals'],[ref(first)])
        self.db.erase_source('home',first['id'],1)
        self.assertNotIn(edit['text'],str(self.db.listing('home')))

    def test_parent_reported_closing_line_counts_against_quote_cap_and_retracts(self):
        reflection=self.db.put_source('home',external_key='closing',text_value='I could check the shape of the edge.',
            subject_id='child',kind='PARENT_NOTE',data=dict(origin='FAMILY_NOTEBOOK',memory_kind='CHILD_REFLECTION',
            from_session='session',basis='PARENT_REPORTED'),queue=False)
        with self.db.transaction() as c:
            self.assertIn('PARENT_REPORTED_REFLECTION',str(c.scalar(select(session_digests.c.sections))))
        self.expire()
        digest=self.db.source('home',self.did)
        self.assertEqual(digest['data']['parent_reflection'],reflection['text'])
        self.assertEqual(len(digest['data']['quotes']),2)
        self.db.erase_source('home',reflection['id'],1)
        self.assertNotIn(reflection['text'],str(self.db.listing('home')))
        self.assertIsNone(self.db.enqueue('home','session:session'))

    def test_vault_and_zip_replace_full_transcript_with_digest_at_same_session(self):
        with TemporaryDirectory() as temp:
            vault=LocalVault(self.db,'home',Path(temp),'child')
            vault.sync_once()
            session_file=next((Path(temp)/'Little Agora'/'Sessions').glob('*.md'))
            self.assertIn(self.turns[-1]['text'],session_file.read_text(encoding='utf-8'))
            self.expire()
            vault.sync_once()
            retained=session_file.read_text(encoding='utf-8')
            self.assertIn(self.turns[0]['text'],retained)
            self.assertNotIn(self.turns[-1]['text'],retained)
            service=FamilyService(self.db,'home')
            self.addCleanup(service.close)
            with ZipFile(BytesIO(service.export())) as files:
                exported=''.join(files.read(name).decode() for name in files.namelist())
            self.assertIn(self.turns[0]['text'],exported)
            self.assertNotIn(self.turns[-1]['text'],exported)
            self.assertNotIn('[[../Entities/'+self.turns[0]['id']+']]',exported)

    def test_public_gateway_expires_unvisited_database_by_original_date_without_loading_providers(self):
        from src.beta_gateway import create_beta_server
        with TemporaryDirectory() as temp:
            family='a'*32
            directory=Path(temp)/family
            directory.mkdir()
            url='sqlite:///'+(directory/'family.sqlite3').as_posix()
            db=Repository(url,initialize=True)
            old=(datetime.now(timezone.utc)-timedelta(days=31)).isoformat()
            metadata=dict(speaker='CHILD',transcript_status='FINAL',input_kind='SYNTHETIC_TEXT',turn_id='t',
                          asr_confidence=.99)
            with patch('src.family.repository.now',return_value=old):
                db.configure(family,True)
                db.add_person(family,'PARENT','Parent','parent')
                db.add_person(family,'CHILD','Child','child')
                db.begin(family,'closed','parent','child','A question')
                original=db.put_source(family,external_key='turn',text_value='A question with an error.',
                    kind='TRANSCRIPT',subject_id='child',session_id='closed',data=metadata,queue=False)
                db.checkpoint(family,'closed',{},status='ENDED')
            fixed=db.put_source(family,external_key='turn',expected_revision=1,text_value='Which shape will fit?',
                kind='TRANSCRIPT',subject_id='child',session_id='closed',data=metadata,occurred_at=old,queue=False)
            db.begin(family,'abandoned','parent','child','Counting shapes')
            db.checkpoint(family,'abandoned',{'turns':{'x':{'text':'Count the circles'}}})
            db.close()
            server=create_beta_server('127.0.0.1',0,temp,open_household=lambda *args:self.fail('provider opened'))
            try:
                server.sweep_closed_stores_once()
                self.assertFalse(server.households)
            finally:
                server.server_close()
            db=Repository(url)
            try:
                visible=db.listing(family)['sources']
                self.assertEqual([s['kind'] for s in visible],['SESSION_DIGEST'])
                self.assertNotIn(original['text'],str(visible))
                self.assertIn(fixed['text'],visible[0]['text'])
                self.assertEqual(db.session(family,'abandoned')['status'],'LIVE')
                self.assertEqual(db.session(family,'abandoned')['checkpoint']['turns']['x']['text'],'Count the circles')
            finally:
                db.close()
