"""Authored family histories and mock model outputs. Not educational performance."""
from copy import deepcopy
from contextlib import closing
from io import BytesIO
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

if importlib.util.find_spec('sqlalchemy') is None:
    raise unittest.SkipTest('Install requirements-family.txt for optional application storage tests.')

from sqlalchemy import select, update
from src.family.repository import Repository, ContextError, ref, claims, jobs, revisions, sources
from src.family.compiler import CompilerWorker, prepare_output, LLMCompiler
from src.family.service import FamilyService
from src.ede.contracts import empty_context_guidance, validate_guidance
from src.ede.state import ConversationState
from src.ede.engine import Engine
from src.guided_events import event_from_turn


class AuthoredCompiler:
    mode='AUTHORED_FIXTURE_NOT_AI'
    def compile(self,value):
        result=dict(entities=[],claims=[],links=[],supersedes=[])
        for i,s in enumerate(value['sources']):
            refs=[ref(s)];local='topic'+str(i)
            result['entities'].append(dict(local_id=local,kind='INQUIRY',name='Authored inquiry',subject_id=s['subject_id'],source_refs=refs))
            result['claims'].append(dict(subject_id=s['subject_id'],entity_id=local,
                kind='PARENT_PHILOSOPHY' if s['kind']=='PHILOSOPHY' else 'CHILD_CONTEXT',
                text=s['text'],basis='EXPLICIT',source_refs=refs,valid_from=s['occurred_at'],valid_to=None))
            result['links'].append(dict(from_id=s['id'],to_id=local,relation='SUPPORTS',basis='EXPLICIT',source_refs=refs))
        return result


def authored_event(sid,tid='c1',text='Maybe fairness means giving new players a chance.',speaker='CHILD',revision=1,kind='TRANSCRIPT_FINAL'):
    return dict(schema_version='guided.turn.v1',session_id=sid,event_id=uuid4().hex,event_type=kind,
        turn_id=tid,transcript_version=revision,speaker=speaker,speaker_id=speaker.lower(),role_source='MANUAL_INPUT',
        text=text,start_ms=0,end_ms=1,source='AUTHORED_TEST',input_kind='SYNTHETIC_TEXT',timing_source='SYNTHETIC',
        asr_confidence=.99,speaker_confidence=None,overlap_ms=None,word_timings=[])


class FamilyContextTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.url='sqlite:///'+str(Path(self.temp.name)/'family.db').replace('\\','/')
        self.repo=Repository(self.url,initialize=True);self.family='family-a'
        self.service=FamilyService(self.repo,self.family,compiler=AuthoredCompiler())
        data=self.service.onboard(dict(context_consent_active=True,parent_name='Alex',child_name='Sam'))
        self.parent=next(p['id'] for p in data['people'] if p['kind']=='PARENT')
        self.child=next(p['id'] for p in data['people'] if p['kind']=='CHILD')
    def tearDown(self):
        self.service.close();self.repo.close();self.temp.cleanup()
    def note(self,text='I value independent exploration.',**kwargs):
        return self.service.note(dict(text=text,kind='PHILOSOPHY',**kwargs))
    def compile_all(self):
        for _ in range(40):
            if not self.service.worker.run_once(): return
        self.fail('Compilation queue did not settle.')

    def test_ongoing_consent_automatically_stores_notes_without_item_approval(self):
        source=self.note(event_id='same-request')
        again=self.note(event_id='same-request')
        self.assertEqual(source['id'],again['id']);self.assertEqual(again['revision'],1)
        self.assertEqual(len(self.repo.listing(self.family)['sources']),1)
        self.assertEqual(len(self.service.pack()['records']),1)
        with self.assertRaises(ContextError): self.note('A changed request.',event_id='same-request')

    def test_compiler_publishes_evidence_and_relationships_atomically(self):
        source=self.note();self.compile_all();data=self.service.library()
        self.assertEqual(len(data['claims']),1);self.assertEqual(len(data['links']),1)
        self.assertEqual(data['claims'][0]['source_refs'],[ref(source)])
        self.assertEqual(data['jobs'][0]['mode'],'AUTHORED_FIXTURE_NOT_AI')
        pack=self.service.pack();self.assertEqual(pack['evidence'][0]['text'],source['text'])
        self.assertEqual(len(pack['source_manifest']),1)

    def test_revision_invalidates_compilation_before_background_rebuild(self):
        source=self.note();self.compile_all()
        new=self.service.note(dict(record_id=source['id'],revision=1,text='I now want to offer explanations before questions.'))
        self.assertEqual(new['revision'],2);self.assertEqual(self.service.library()['claims'],[])
        pack=self.service.pack();self.assertNotIn('I value independent exploration.',json.dumps(pack))
        with self.assertRaises(ContextError): self.service.note(dict(record_id=source['id'],revision=1,text='Stale edit'))
        self.compile_all();self.assertEqual(self.service.library()['claims'][0]['text'],new['text'])

    def test_delete_removes_revisions_claims_links_export_and_live_dependencies(self):
        source=self.note('Private original words.');self.compile_all()
        app=self.service.rehearsal;sid=app.begin_context(dict(adult_script_consent=True,topic='Fairness'))['session_id']
        pending=app.engine.prepare(0)
        self.service.erase(dict(record_id=source['id'],revision=source['revision']))
        self.assertGreater(app.engine.state.version,pending['snapshot_version'])
        result=app.engine.commit(pending,0);self.assertFalse(result['displayed'])
        self.assertNotIn('Private original words.',json.dumps(self.service.library()))
        with ZipFile(BytesIO(self.service.export())) as export:
            self.assertNotIn('Private original words.',''.join(export.read(n).decode() for n in export.namelist()))
        with self.repo.transaction() as c:
            self.assertFalse(c.execute(select(revisions).where(revisions.c.source_id==source['id'])).first())

    def test_continuation_links_and_erased_turn_cannot_be_resurrected_by_retry(self):
        source=self.note('What made the paper bridge stable?')
        app=self.service.rehearsal;sid=app.begin_context(dict(adult_script_consent=True,from_source_id=source['id']))['session_id']
        self.assertTrue(any(l['relation']=='CONTINUES' and l['to_id']==source['id'] for l in self.service.library()['links']))
        event=authored_event(sid);app.ingest(sid,event)
        turn=next(s for s in self.service.library()['sources'] if s['kind']=='TRANSCRIPT')
        self.service.erase(dict(record_id=turn['id'],revision=turn['revision']))
        with self.assertRaisesRegex(ContextError,'SOURCE_DELETED'):app.ingest(sid,event)
        self.service.erase(dict(record_id=source['id'],revision=source['revision']))
        self.assertEqual(app.engine.state.topic,'Conversation')
        self.assertFalse(any(l['relation']=='CONTINUES' for l in self.service.library()['links']))

    def test_revoke_erases_owned_history_and_cancels_current_session(self):
        self.note();self.compile_all();self.service.rehearsal.begin_context(dict(adult_script_consent=True,topic='Seeds'))
        self.service.onboard(dict(context_consent_active=False))
        self.assertFalse(self.service.library()['consent']);self.assertIsNone(self.service.rehearsal.engine)
        with self.assertRaises(ContextError): self.note()
        self.service.onboard(dict(context_consent_active=True,parent_name='Alex'))
        self.assertEqual(self.service.library()['sources'],[])

    def test_families_cannot_read_edit_search_link_or_cite_each_other(self):
        a=self.note('Secret saffron project.');self.compile_all()
        other=FamilyService(self.repo,'family-b');other.onboard(dict(context_consent_active=True,parent_name='Robin',child_name='Lee'))
        try:
            self.assertEqual(other.ask(dict(question='saffron'))['sources'],[])
            with self.assertRaises(ContextError): other.note(dict(record_id=a['id'],revision=1,text='poison'))
            with self.assertRaises(ContextError): self.repo.source('family-b',a['id'])
            with self.assertRaises(ContextError): other.note(dict(kind='GROWTH_OBSERVATION',subject_id=self.child,text='Wrong child.'))
        finally: other.close()

    def test_ambiguous_or_unmeasured_audio_never_creates_durable_claim(self):
        source=self.repo.put_source(self.family,external_key='audio',kind='TRANSCRIPT',subject_id=self.child,
            text_value='A guessed statement.',data=dict(speaker='OTHER',input_kind='ADULT_AUDIO',asr_confidence=None))
        self.service.worker.run_once();data=self.service.library()
        self.assertEqual(data['claims'],[]);self.assertEqual(data['jobs'][0]['error'],'UNRELIABLE_COMPILE_SOURCE')

    def test_child_identity_is_not_merged_by_similar_names(self):
        second=self.repo.add_person(self.family,'CHILD','Sam')
        source=self.repo.put_source(self.family,external_key='one-child',kind='GROWTH_OBSERVATION',
            subject_id=self.child,text_value='Built a bridge.')
        job=self.repo.claim_job();inputs=self.repo.job_input(job);output=AuthoredCompiler().compile(inputs)
        output['claims'][0]['subject_id']=second['id']
        with self.assertRaisesRegex(ContextError,'INVALID_COMPILE_SUBJECT'): prepare_output(output,inputs,job['scope'])

    def test_profile_slots_fill_from_current_visible_child_claims(self):
        support = self.repo.put_source(self.family, external_key='today', kind='GROWTH_OBSERVATION',
            subject_id=self.child, text_value='Taking turns inventing board games.')
        self.repo.put_source(self.family, external_key='hidden', kind='PARENT_NOTE', subject_id=self.child,
            text_value='Dismissed', data={'origin':'FAMILY_NOTEBOOK', 'decision':'DISMISS',
                'replaces':['CHILD_CONTEXT','hidden point']}, queue=False)
        sibling = self.repo.add_person(self.family, 'CHILD', 'Taylor')['id']
        original = self.repo.put_source(self.family, external_key='older', kind='GROWTH_OBSERVATION',
            subject_id=self.child, text_value='Chose to make a game.', queue=False)
        shape = dict(family_id=self.family, subject_id=self.child, kind='CHILD_CONTEXT', basis='EXPLICIT',
            source_refs=[ref(original)], origin_job='fixture', active=True, recorded_at='2001-01-01',
            valid_from=None, valid_to=None)
        visible = [dict(shape, id=f'old-{i:02}', text=f'Current observation {i}') for i in range(38)]
        latest = dict(shape, recorded_at='2025-01-01')
        hidden = [dict(latest, id=f'hidden-{i:02}', text='Hidden point') for i in range(36)]
        special = [dict(latest, id='bounded', text='Valid for a period', valid_from='2000-01-01', valid_to='2200-01-01'),
            dict(latest, id='future', text='Not yet', valid_from='2200-01-01'),
            dict(latest, id='expired', text='No longer', valid_to='2000-01-01'),
            dict(latest, id='stale', text='Earlier revision', source_refs=[dict(ref(original), revision=99)]),
            dict(latest, id='absent', text='Source removed', source_refs=[dict(source_id='absent', revision=1)]),
            dict(latest, id='sibling', text='Other child', subject_id=sibling)]
        with self.repo.transaction() as c:
            c.execute(claims.insert(), [*hidden, *special, *visible])
        packet = self.repo.job_input(dict(family_id=self.family, scope='source:'+support['id']))
        ids = [row['id'] for row in packet['existing_claims']]
        self.assertEqual(ids, ['bounded'] + [f'old-{i:02}' for i in range(35)])
        self.assertIn(original['id'], {row['id'] for row in packet['reference_sources']})

    def test_supersession_has_source_lineage_and_is_reversible_on_delete(self):
        old=self.note('I prefer questions first.',occurred_at='2026-09-01T00:00:00+00:00');self.compile_all()
        prior=self.service.library()['claims'][0]
        new=self.note('Now I prefer a short explanation first.',occurred_at='2026-10-01T00:00:00+00:00')
        job=self.repo.claim_job();inputs=self.repo.job_input(job);output=AuthoredCompiler().compile(inputs);output['supersedes']=[prior['id']]
        output['supersedes'].insert(0,'unavailable-prior-claim')
        earlier = dict(output['claims'][0], text='An earlier approach', valid_from='2026-08-01')
        output['claims'].insert(0, earlier)
        with self.assertLogs('src.family.compiler',level='WARNING'):
            prepared=prepare_output(output,inputs,job['scope'])
        self.assertEqual(prepared['supersedes'],[prior['id']])
        self.assertEqual(output['supersedes'],['unavailable-prior-claim',prior['id']])
        self.repo.publish(job,prepared,'AUTHORED_FIXTURE_NOT_AI')
        self.assertNotIn(old['text'],[r['text'] for r in self.service.pack()['records'] if r['record_id'].startswith('ctx:')])
        self.assertEqual(next(c for c in self.service.library()['claims'] if c['id']==prior['id'])['valid_to'],new['occurred_at'])
        self.service.erase(dict(record_id=new['id'],revision=1))
        self.assertIn(old['text'],[r['text'] for r in self.service.pack()['records']])

    def test_unknown_only_recompile_preserves_last_result_without_retry(self):
        source = self.note()
        self.compile_all()
        previous = self.service.library()['claims']
        self.assertTrue(previous)
        empty = dict(entities=[], claims=[], links=[], supersedes=[])
        self.repo.enqueue(self.family, 'source:' + source['id'])
        with patch.object(self.service.worker.compiler, 'compile', return_value=dict(empty, supersedes=['missing'])), \
                self.assertLogs('src.family.compiler', level='WARNING'):
            self.assertTrue(self.service.worker.run_once())
        data = self.service.library()
        self.assertEqual(data['claims'], previous)
        no_change = next(row for row in data['jobs'] if row['error'] == 'UNKNOWN_SUPERSESSION_ONLY')
        self.assertEqual((no_change['status'], no_change['attempts']), ('NO_CHANGE', 1))
        self.assertFalse(self.service.worker.run_once())
        self.repo.enqueue(self.family, 'source:' + source['id'])
        with patch.object(self.service.worker.compiler, 'compile', return_value=empty):
            self.assertTrue(self.service.worker.run_once())
        self.assertEqual(self.service.library()['claims'], [])

    def test_inferred_parent_practice_cannot_replace_stated_philosophy(self):
        self.note();job=self.repo.claim_job();inputs=self.repo.job_input(job);output=AuthoredCompiler().compile(inputs)
        output['claims'][0]['basis']='INFERRED'
        with self.assertRaisesRegex(ContextError,'INFERRED_PHILOSOPHY'): prepare_output(output,inputs,job['scope'])

    def test_context_pack_does_not_blend_different_adults_philosophies(self):
        self.note('I prefer exploratory questions.')
        other=self.repo.add_person(self.family,'PARENT','Another parent')
        self.note('I prefer early explanations.',subject_id=other['id']);self.compile_all()
        self.assertNotIn('early explanations',json.dumps(self.service.pack(self.child,parent_id=self.parent)))
        self.assertNotIn('exploratory questions',json.dumps(self.service.pack(self.child,parent_id=other['id'])))

    def test_foreign_or_stale_evidence_rejects_entire_publication(self):
        self.note();job=self.repo.claim_job();inputs=self.repo.job_input(job);output=AuthoredCompiler().compile(inputs)
        output['claims'][0]['source_refs'][0]['revision']=100
        with self.assertRaisesRegex(ContextError,'INVALID_COMPILE_SOURCE'): prepare_output(output,inputs,job['scope'])
        self.assertEqual(self.service.library()['claims'],[])

    def test_inflight_compile_cannot_publish_after_source_correction(self):
        old=self.note();job=self.repo.claim_job();inputs=self.repo.job_input(job)
        output=prepare_output(AuthoredCompiler().compile(inputs),inputs,job['scope'])
        self.service.note(dict(record_id=old['id'],revision=1,text='Changed philosophy.'))
        with self.assertRaisesRegex(ContextError,'INPUT_CHANGED'): self.repo.publish(job,output,'AUTHORED_FIXTURE_NOT_AI')
        self.assertEqual(self.service.library()['claims'],[])

    def test_unrelated_family_change_and_duplicate_request_keep_inflight_result(self):
        source = self.note()
        scope = 'source:' + source['id']
        compiler = self.service.worker.compiler
        authored = compiler.compile

        def compile_and_queue(packet):
            self.repo.add_person(self.family, 'CHILD', 'Another child')
            self.repo.enqueue(self.family, scope)
            # A second worker may take another scope, but cannot dispatch this one.
            other = Repository(self.url)
            try:
                self.assertIsNone(other.claim_job(self.family))
            finally:
                other.close()
            return authored(packet)

        with patch.object(compiler, 'compile', side_effect=compile_and_queue) as run, \
                self.assertLogs('src.family.compiler', level='INFO') as log:
            self.assertTrue(self.service.worker.run_once())
            self.assertFalse(self.service.worker.run_once())
        self.assertEqual(run.call_count, 1)
        self.assertIn('outcome=PUBLISHED_AFTER_REVALIDATION', log.output[0])
        data = self.service.library()
        self.assertEqual({j['status'] for j in data['jobs']}, {'DONE', 'MERGED'})
        self.assertEqual(data['claims'][0]['source_refs'], [ref(source)])

    def test_correction_during_compile_keeps_only_one_replacement_job(self):
        source = self.note('Old words for the compiler.')
        compiler = self.service.worker.compiler
        authored = compiler.compile

        def compile_then_correct(packet):
            self.service.note(dict(record_id=source['id'], revision=1, text='Corrected words.'))
            return authored(packet)

        with patch.object(compiler, 'compile', side_effect=compile_then_correct):
            self.assertTrue(self.service.worker.run_once())
        self.assertEqual(self.service.library()['claims'], [])
        with patch.object(compiler, 'compile', wraps=authored) as run:
            self.compile_all()
        self.assertEqual(run.call_count, 1)
        data = self.service.library()
        self.assertEqual([c['text'] for c in data['claims']], ['Corrected words.'])
        self.assertEqual(sum(j['status'] == 'MERGED' for j in data['jobs']), 1)

    def test_reference_deleted_during_compile_cannot_reenter_recommendation_context(self):
        support = self.repo.put_source(self.family, external_key='extra',
            text_value='A private context detail.', kind='GROWTH_OBSERVATION', subject_id=self.child, queue=False)
        self.repo.put_source(self.family, external_key='current', text_value='A separate observation.',
            kind='GROWTH_OBSERVATION', subject_id=self.child)
        compiler = self.service.worker.compiler
        authored = compiler.compile

        def compile_then_erase(packet):
            self.assertIn(support['id'], [s['id'] for s in packet['reference_sources']])
            result = authored(packet)
            result['claims'][0]['source_refs'] = [*result['claims'][0]['source_refs'], ref(support)]
            result['claims'][0]['text'] = support['text']
            self.service.erase(dict(record_id=support['id'],revision=1))
            return result

        with patch.object(compiler, 'compile', side_effect=compile_then_erase):
            self.assertTrue(self.service.worker.run_once())
        self.assertEqual(self.service.library()['claims'], [])
        self.compile_all()
        self.assertNotIn(support['text'], json.dumps(self.service.pack(self.child)))

    def test_policy_change_during_compile_requires_a_fresh_input(self):
        self.note()
        state = self.repo.status(self.family)
        compiler = self.service.worker.compiler
        authored = compiler.compile

        def compile_then_change_consent(packet):
            self.repo.configure(self.family, True, policy_version=state['consent_version'] + 1)
            return authored(packet)

        with patch.object(compiler, 'compile', side_effect=compile_then_change_consent):
            self.assertTrue(self.service.worker.run_once())
        self.assertEqual(self.service.library()['claims'], [])
        with patch.object(compiler, 'compile', wraps=authored) as run:
            self.compile_all()
        self.assertEqual(run.call_count, 1)
        self.assertEqual(len(self.service.library()['claims']), 1)

    def test_crashed_worker_lease_is_recovered(self):
        self.note();old=self.repo.claim_job()
        with self.repo.transaction() as c: c.execute(update(jobs).where(jobs.c.id==old['id']).values(lease_until='2000-01-01T00:00:00+00:00'))
        new=self.repo.claim_job();self.assertEqual(old['id'],new['id']);self.assertNotEqual(old['lease_token'],new['lease_token'])
        with self.assertRaisesRegex(ContextError,'LEASE_CHANGED'): self.repo.publish(old,dict(entities=[],claims=[],links=[]),'fixture')

    def test_compiler_configuration_failure_is_visible_without_fake_fallback(self):
        self.note();CompilerWorker(self.repo).run_once();data=self.service.library()
        self.assertEqual(data['jobs'][0]['status'],'NOT_CONFIGURED');self.assertEqual(data['claims'],[])
        self.assertEqual(len(data['sources']),1)

    def test_session_transcript_is_automatic_idempotent_and_survives_restart(self):
        app=self.service.rehearsal;sid=app.begin_context(dict(adult_script_consent=True,topic='Fairness'))['session_id']
        event=authored_event(sid);app.ingest(sid,event);app.ingest(sid,event)
        self.assertEqual(len(self.service.library()['sources']),1)
        app.persist();app.forget()
        restored=app.restore(sid);self.assertTrue(restored['restored']);self.assertEqual(app.engine.state.turns['c1']['text'],event['text'])
        self.assertEqual(restored['microphone'],'OFF')

    def test_session_end_schedules_compilation_without_mandatory_reflection(self):
        app=self.service.rehearsal;sid=app.begin_context(dict(adult_script_consent=True,topic='Fairness'))['session_id']
        app.ingest(sid,authored_event(sid));result=app.control(sid,'end')
        self.assertTrue(result['ended']);self.assertEqual(self.service.library()['jobs'][0]['scope'],'session:'+sid)
        self.compile_all();self.assertTrue(self.service.library()['claims'])

    def test_input_and_history_citation_contracts_preserve_version_safeguards(self):
        source=self.note();self.compile_all();state=ConversationState('live',topic='Fairness')
        state.set_controls(consent_active=True,context_consent_active=True)
        state.append(dict(turn_id='p',speaker='PARENT',text='What should I notice?',start_ms=0,end_ms=1))
        class Fixture:
            mode='FIXTURE';contract='guidance.v1.3'
            def reason(self,s): return empty_context_guidance(s)
        engine=Engine(state,Fixture());self.addCleanup(engine.close)
        pack=self.service.pack();engine.set_family_context(pack);snap=state.snapshot(2)
        value=empty_context_guidance(snap);value['guidance']=dict(message='An authored suggestion.',evidence_turn_ids=['p'],confidence='MEDIUM')
        value['safeguards']['context_source_ids']=[pack['source_manifest'][0]['context_source_id']]
        validate_guidance(value,snap)
        bad=deepcopy(value);bad['safeguards']['context_source_ids']=['foreign']
        with self.assertRaisesRegex(ValueError,'INVALID_HISTORICAL'):validate_guidance(bad,snap)
        pending=engine.prepare(2);source=self.service.note(dict(record_id=source['id'],revision=1,text='Updated viewpoint.'))
        engine.set_family_context(self.service.pack());self.assertFalse(engine.commit(pending,2)['displayed'])

    def test_old_dates_are_not_replaced_by_import_time_and_export_is_linked_text(self):
        source=self.repo.put_source(self.family,external_key='old',kind='GROWTH_OBSERVATION',subject_id=self.child,
            text_value='Seed experiment in August.',occurred_at='2026-08-09T12:00:00+00:00')
        self.compile_all()
        self.assertEqual(len(self.repo.search(self.family,'seed',since='2026-08-01',until='2026-08-31')),2)
        self.assertEqual(self.repo.search(self.family,'seed',since='2026-10-01'),[])
        with ZipFile(BytesIO(self.service.export())) as archive:
            self.assertTrue(all(n.endswith('.md') for n in archive.namelist()))
            self.assertIn('[[../Sources/'+source['id'],archive.read('Context/'+self.service.library()['claims'][0]['id']+'.md').decode())

    def test_export_record_ids_cannot_escape_their_archive_directory(self):
        with self.assertRaisesRegex(ContextError,'INVALID_PERSON_ID'):
            self.repo.add_person(self.family,'CHILD','A name','../../outside')

    def test_legacy_import_is_owner_scoped_idempotent_and_preserves_source_ids(self):
        path=Path(self.temp.name)/'legacy.db'
        with closing(sqlite3.connect(path)) as c, c:
            c.execute('CREATE TABLE saved_inquiries(id TEXT,parent_account_id TEXT,question_text TEXT,created_at TEXT,source_session_id TEXT,source_turn_ids TEXT)')
            c.executemany('INSERT INTO saved_inquiries VALUES(?,?,?,?,?,?)',[
                ('kept','owner','Why does ice float?','2026-08-09T00:00:00+00:00','old-session','["t1"]'),
                ('other','someone-else','Private question','2026-08-09T00:00:00+00:00','other-session','[]')])
        one=self.service.import_saved(path,'owner');two=self.service.import_saved(path,'owner')
        self.assertEqual(one[0]['id'],two[0]['id']);self.assertEqual(one[0]['data']['legacy_id'],'kept')
        self.assertEqual(len(self.service.library()['sources']),1)

    def test_three_families_twelve_sessions_six_notes_and_twenty_four_queries(self):
        topics=['fairness marble rewards','seed sunlight garden','bridge weight design','moon shadow orbit']
        for family_index in range(3):
            family='replay-'+str(family_index);service=FamilyService(self.repo,family,compiler=AuthoredCompiler())
            service.onboard(dict(context_consent_active=True,parent_name='Parent',child_name='Child'))
            try:
                for topic in topics:
                    sid=service.rehearsal.begin_context(dict(adult_script_consent=True,topic=topic))['session_id']
                    service.rehearsal.ingest(sid,authored_event(sid,text='We explored '+topic+'.'))
                    service.rehearsal.control(sid,'end')
                service.note(dict(kind='PHILOSOPHY',text='I want explanations grounded in evidence.'))
                service.note(dict(kind='PARENT_NOTE',text='We planned a museum visit.'))
                for _ in range(15):
                    if not service.worker.run_once(): break
                for topic in topics:
                    for question in (topic.split()[0],topic.split()[1]):
                        result=service.ask(dict(question=question));self.assertTrue(result['sources'])
                        self.assertTrue(all(s['family_id']==family for s in result['sources']))
                self.assertEqual(len(service.library()['sources']),6)
            finally: service.close()

    def test_real_adapter_receives_state_version_without_performing_a_request(self):
        class Provider:
            def reason(self,value):
                self.value=value;return dict(entities=[],claims=[],links=[],supersedes=[])
        provider=Provider();LLMCompiler(provider=provider).compile(dict(family_version=8,sources=[self.note()]))
        self.assertEqual(provider.value['state_version'],8)


@unittest.skipUnless(os.environ.get('AGORA_TEST_DATABASE_URL'),'Explicit PostgreSQL test database not configured.')
class PostgreSQLTests(unittest.TestCase):
    def test_postgres_full_text_search_scoping_and_compile(self):
        repo=Repository(os.environ['AGORA_TEST_DATABASE_URL']);family='pg-test-'+uuid4().hex
        service=FamilyService(repo,family,compiler=AuthoredCompiler())
        other=FamilyService(repo,family+'-other')
        try:
            service.onboard(dict(context_consent_active=True,parent_name='Parent',child_name='Child'))
            service.note(dict(kind='PHILOSOPHY',text='I encourage independent explanations and reasoning.'))
            self.assertTrue(service.worker.run_once())
            self.assertTrue(repo.search(family,'explanation'))
            other.onboard(dict(context_consent_active=True,parent_name='Other'))
            self.assertFalse(repo.search(other.family_id,'explanation'))
            self.assertEqual(service.library()['jobs'][0]['status'],'DONE')
        finally:
            service.onboard(dict(context_consent_active=False));other.onboard(dict(context_consent_active=False));service.close();other.close();repo.close()
