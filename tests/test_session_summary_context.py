"""Session history remains distinct from a child's interests or philosophy.

Authored storage fixtures; no model/provider calls or educational scoring.
"""
from datetime import datetime, timedelta, timezone
import unittest

from sqlalchemy import update

from src.family.compiler import prepare_output
from src.family.models import claims, jobs, sources
from src.family.repository import ContextError, Repository, ref
from src.family.service import FamilyService
from src.family.starter_context import starter_context


class SessionSummaryContextTests(unittest.TestCase):
    def setUp(self):
        self.repo=Repository('sqlite:///:memory:',initialize=True)
        self.addCleanup(self.repo.close)
        self.family=FamilyService(self.repo,'summary-family')
        self.addCleanup(self.family.close)
        people=self.family.onboard(dict(context_consent_active=True,parent_name='Avery',
            child_name='Robin',child_id='robin'))['people']
        self.parent=next(p['id'] for p in people if p['kind']=='PARENT')
        self.repo.add_person('summary-family','CHILD','Sam','sam')

    def session(self,sid='past',*,child='robin',ended=True):
        self.repo.begin('summary-family',sid,self.parent,child,'An argument about Florida')
        source=self.repo.put_source('summary-family',external_key='utterance-'+sid,
            kind='TRANSCRIPT',session_id=sid,subject_id=self.parent,
            text_value='Who can make a case for living in Florida?',
            data=dict(text='Who can make a case for living in Florida?',speaker='PARENT',
                transcript_status='FINAL',input_kind='SYNTHETIC_TEXT',asr_confidence=.99))
        # The child participated but this acknowledgment cannot support a
        # claim. The summary below cites only the reliable facilitator turn.
        self.repo.put_source('summary-family',external_key='unclear-'+sid,
            kind='TRANSCRIPT',session_id=sid,subject_id=child,text_value='Mm-hmm.',
            data=dict(text='Mm-hmm.',speaker='CHILD',transcript_status='FINAL',
                      input_kind='SYNTHETIC_TEXT',asr_confidence=.1))
        if ended:self.repo.checkpoint('summary-family',sid,{},status='ENDED')
        return source

    def publish(self,source,*,kind='SESSION_SUMMARY',text=None,entity=None):
        job=self.repo.claim_job('summary-family')
        self.assertEqual(job['scope'],'session:'+source['session_id'])
        inputs=self.repo.job_input(job)
        row=dict(subject_id=None,entity_id=entity or source['session_id'],kind=kind,
            text=text or 'The facilitator introduced a structured argument about living in Florida.',
            basis='OBSERVED',source_refs=[ref(source)],valid_from=None,valid_to=None)
        output=prepare_output(dict(entities=[],claims=[row],links=[],supersedes=[]),inputs,
                              'summary-family:'+job['scope'])
        self.repo.publish(job,output,'AUTHORED_SUMMARY_FIXTURE_NOT_AI')
        return next(c for c in self.family.library()['claims'] if c['origin_job']==job['id'])

    def coaching(self,child='robin',**options):
        return [r for r in self.family.pack(child,**options)['records'] if r['record_kind']=='PAST_SESSION_CONTEXT']

    def creation(self,child='robin'):
        return [r for r in starter_context(self.repo,'summary-family',child) if r['record_kind']=='PAST_SESSION_CONTEXT']

    def test_parent_only_evidence_is_allowed_as_session_history_not_child_preference(self):
        source=self.session();claim=self.publish(source)
        coach=self.coaching();creator=self.creation()
        self.assertEqual(len(coach),1);self.assertEqual(len(creator),1)
        self.assertEqual(coach[0]['text'],claim['text'])
        self.assertEqual(creator[0]['text'],claim['text'])
        self.assertIsNone(coach[0]['subject_id'])
        self.assertEqual(coach[0]['origin_session_id'],'past')
        self.assertEqual(coach[0]['source_refs'],[ref(source)])
        self.assertEqual(creator[0]['source_refs'],[ref(source)])
        kinds={r['record_kind'] for r in starter_context(self.repo,'summary-family','robin')}
        self.assertFalse(kinds&{'INTEREST_TOPIC','INTEREST_ACTIVITY','PARENT_PHILOSOPHY','NEXT_INQUIRY'})
        pack=self.family.pack('robin')
        self.assertEqual(pack['evidence'][0]['text'],source['text'])
        self.assertEqual(pack['evidence'][0]['subject_id'],self.parent)

    def test_other_child_live_session_and_wrong_entity_are_excluded(self):
        for sid,child,ended,entity in [('sibling','sam',True,None),('live','robin',False,None),
                                       ('wrong-entity','robin',True,'sam')]:
            with self.subTest(sid=sid):
                source=self.session(sid,child=child,ended=ended)
                if not ended:
                    # Inject a premature compile as a historical/abnormal state.
                    # A live turn no longer queues this work in normal operation.
                    self.assertIsNone(self.repo.claim_job('summary-family'))
                    self.repo.enqueue('summary-family','session:'+sid)
                if entity:
                    with self.assertRaisesRegex(ContextError,'UNKNOWN_CLAIM_ENTITY'):
                        self.publish(source,entity=entity)
                else:
                    self.publish(source,entity=entity)
        self.assertEqual(self.coaching(),[]);self.assertEqual(self.creation(),[])

    def test_missing_evidence_and_wrong_owner_cannot_become_session_context(self):
        source=self.session();claim=self.publish(source)
        with self.repo.transaction() as connection:
            connection.execute(update(claims).where(claims.c.id==claim['id']).values(source_refs=[]))
        self.assertEqual(self.coaching(),[]);self.assertEqual(self.creation(),[])
        with self.repo.transaction() as connection:
            connection.execute(update(claims).where(claims.c.id==claim['id']).values(source_refs=[ref(source)]))
            connection.execute(update(sources).where(sources.c.id==source['id']).values(subject_id='sam'))
        self.assertEqual(self.coaching(),[]);self.assertEqual(self.creation(),[])

    def test_correction_and_deletion_remove_old_summary_before_rebuild(self):
        source=self.session();old=self.publish(source)
        self.assertEqual(len(self.coaching()),1)
        changed=self.repo.put_source('summary-family',external_key=source['external_key'],kind='TRANSCRIPT',
            text_value='We will compare housing in Wisconsin instead.',session_id='past',subject_id=self.parent,
            data=dict(source['data'],text='We will compare housing in Wisconsin instead.'),expected_revision=1)
        self.assertEqual(self.coaching(),[]);self.assertEqual(self.creation(),[])
        # Even an incorrectly reactivated derivative must fail revision checks.
        with self.repo.transaction() as connection:
            connection.execute(update(claims).where(claims.c.id==old['id']).values(active=True))
        self.assertEqual(self.coaching(),[]);self.assertEqual(self.creation(),[])
        new=self.publish(changed,text='The session moved to comparing housing in Wisconsin.')
        self.assertEqual(self.coaching()[0]['text'],new['text'])
        self.assertEqual(self.creation()[0]['source_refs'],[ref(changed)])
        self.repo.erase_source('summary-family',changed['id'],changed['revision'])
        self.assertEqual(self.coaching(),[]);self.assertEqual(self.creation(),[])

    def test_long_summary_survives_rebuild_without_truncating_its_text_or_sources(self):
        source=self.session()
        remaining=self.repo.put_source('summary-family',external_key='remaining-public-turn',
            kind='TRANSCRIPT',session_id='past',subject_id=self.parent,
            text_value='We will compare the reasons different people might live in Florida.',
            data=dict(speaker='PARENT',transcript_status='FINAL',input_kind='SYNTHETIC_TEXT',
                      asr_confidence=.99))
        summary=('The facilitator asked participants to make a structured case for living in Florida, '
                 'described uses for such arguments, and introduced a group role-play using cards '
                 'with information about different places. The excerpt does not show the role-play '
                 'being carried out.')
        self.assertEqual(len(summary),263)

        def check(expected_source):
            for records in (self.coaching(),self.creation()):
                self.assertEqual(len(records),1)
                self.assertEqual(records[0]['text'],summary)
                self.assertEqual(records[0]['source_refs'],[ref(expected_source)])

        self.publish(source,text=summary)
        check(source)
        changed=self.family.note(dict(record_id=source['id'],revision=source['revision'],
                                     text=source['text']))
        self.assertEqual(self.coaching(),[]);self.assertEqual(self.creation(),[])
        self.publish(changed,text=summary)
        check(changed)
        self.repo.erase_source('summary-family',changed['id'],changed['revision'])
        self.assertEqual(self.coaching(),[]);self.assertEqual(self.creation(),[])
        self.publish(remaining,text=summary)
        check(remaining)

    def test_summary_bound_keeps_three_records_and_does_not_expand_other_kinds(self):
        for index in range(4):
            source=self.session('bounded-'+str(index))
            self.publish(source,text=('Florida '+ 'evidence ' * 199)[:1599]+str(index))
        interest_text='Florida '+ 'reasoning ' * 26
        source=self.repo.put_source('summary-family',external_key='long-child-interest',
            kind='TRANSCRIPT',session_id='bounded-3',subject_id='robin',text_value=interest_text,
            data=dict(speaker='CHILD',transcript_status='FINAL',input_kind='SYNTHETIC_TEXT',
                      asr_confidence=.99))
        job=self.repo.claim_job('summary-family')
        inputs=self.repo.job_input(job)
        output=prepare_output(dict(entities=[],links=[],supersedes=[],claims=[dict(
            subject_id='robin',entity_id=None,kind='INTEREST_TOPIC',text=interest_text,
            basis='OBSERVED',source_refs=[ref(source)],valid_from=None,valid_to=None)]),
            inputs,'summary-family:'+job['scope'])
        self.repo.publish(job,output,'AUTHORED_BOUNDARY_FIXTURE_NOT_AI')
        records=starter_context(self.repo,'summary-family','robin')
        self.assertEqual(len(records),3)
        self.assertTrue(all(row['record_kind']=='PAST_SESSION_CONTEXT' and len(row['text'])==1600
                            for row in records))
        # The larger allowance belongs only to session summaries. Existing
        # interest/turn limits stay at 260 characters, without implicit trimming.
        self.assertGreater(len(interest_text),260)
        self.assertTrue(any(row['record_kind']=='INTEREST_TOPIC'
                            for row in self.family.pack('robin')['records']))

    def test_unreliable_transcript_and_invalid_job_scope_are_excluded(self):
        source=self.session();claim=self.publish(source)
        with self.repo.transaction() as connection:
            connection.execute(update(sources).where(sources.c.id==source['id'])
                               .values(data=dict(source['data'],asr_confidence=.1)))
        self.assertEqual(self.coaching(),[]);self.assertEqual(self.creation(),[])
        with self.repo.transaction() as connection:
            connection.execute(update(sources).where(sources.c.id==source['id']).values(data=source['data']))
            connection.execute(update(jobs).where(jobs.c.id==claim['origin_job']).values(scope='source:'+source['id']))
        self.assertEqual(self.coaching(),[]);self.assertEqual(self.creation(),[])

    def test_session_topic_remains_navigation_not_coaching_evidence(self):
        source=self.session();self.publish(source,kind='SESSION_TOPIC',text='florida-arguments')
        self.assertEqual(self.family.pack('robin')['records'],[])
        self.assertEqual(starter_context(self.repo,'summary-family','robin'),[])

    def test_validity_time_and_current_session_exclusion_are_preserved(self):
        source=self.session();claim=self.publish(source)
        self.assertEqual(self.coaching(exclude_session='past'),[])
        future=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
        past=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
        for values in [dict(valid_from=future,valid_to=None),dict(valid_from=None,valid_to=past)]:
            with self.subTest(values=values):
                with self.repo.transaction() as connection:
                    connection.execute(update(claims).where(claims.c.id==claim['id']).values(**values))
                self.assertEqual(self.coaching(),[]);self.assertEqual(self.creation(),[])

    def test_foreign_family_claim_cannot_be_loaded_by_shared_parent_subject(self):
        source=self.session();claim=self.publish(source)
        self.repo.configure('another-family',True)
        with self.repo.transaction() as connection:
            connection.execute(update(claims).where(claims.c.id==claim['id']).values(family_id='another-family'))
        self.assertEqual(self.coaching(),[]);self.assertEqual(self.creation(),[])


if __name__=='__main__':unittest.main()
