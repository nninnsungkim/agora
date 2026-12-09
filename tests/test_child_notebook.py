"""Source-backed notebook behavior and a bilingual retrieval fixture. No external services."""
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4
from zipfile import ZipFile

from src.family.child_memory import memory_items, notebook_files
from src.family.compiler import CompilerWorker
from src.family.context_evidence import relevance, specific_terms
from src.family.repository import ContextError, Repository, ref
from src.family.service import FamilyService
from src.family.starter_context import starter_context


# A literal, a synonym and a Korean query for each record. Each record competes
# with the other nine, including two space topics and two earth-science topics.
PAIRS = [
    ('Fossil footprints', 'Trackways', '공룡 발자국'),
    ('Bridge loads', 'Spans', '교량 하중'),
    ('Lunar shadows', 'Moonlight', '달 그림자'),
    ('Rocket launches', 'Spacecraft', '우주 발사체'),
    ('Plant seeds', 'Germination', '씨앗 발아'),
    ('Butterfly wings', 'Lepidoptera', '나비 날개'),
    ('Museum collections', 'Exhibits', '박물관 전시'),
    ('Window droplets', 'Condensation', '창문 물방울'),
    ('Magma chambers', 'Volcanoes', '화산 분출'),
    ('River deposits', 'Sediment', '강 퇴적물'),
]


class TaggedCompiler:
    mode='AUTHORED_TAG_FIXTURE'
    def compile(self, packet):
        rows=[]
        for source in packet['sources']:
            topic,alias,translation=next(row for row in PAIRS if row[0] in source['text'])
            rows.append(dict(subject_id=source['subject_id'],entity_id=None,kind='INTEREST_TOPIC',
                text=source['text'],basis='EXPLICIT',source_refs=[ref(source)],valid_from=None,valid_to=None,
                topics=[topic,translation],aliases=[alias]))
        return dict(entities=[],claims=rows,links=[],supersedes=[])


class NotebookTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.url='sqlite:///'+str(Path(self.tmp.name)/'notebook.db')
        self.repo=Repository(self.url,initialize=True)
        self.addCleanup(self.repo.close)
        self.service=FamilyService(self.repo,'f')
        self.addCleanup(self.service.close)
        people=self.service.onboard(dict(context_consent_active=True,parent_name='Casey',child_name='Maya'))['people']
        self.child=next(p['id'] for p in people if p['kind']=='CHILD')
        self.save=self.service.notebook.save

    def files(self):
        return {f['section']:f for f in self.service.notebook.read(dict(child_id=self.child))['files']}

    def write(self,**values):
        return self.save(dict(child_id=self.child,event_id=str(uuid4()),**values))

    def test_edit_restart_conflict_and_export(self):
        self.write(kind='OPEN_QUESTION',text='Can frost grow inside?')
        original=self.files()['questions']
        edit=dict(mode='edit',entry=0,section='questions',version=original['version'])
        self.write(**edit,text='Could frost grow inside a closed jar?')
        with self.assertRaisesRegex(ContextError,'VERSION_CHANGED'):
            self.write(**edit,text='Stale edit')
        reopened=Repository(self.url)
        self.addCleanup(reopened.close)
        service=FamilyService(reopened,'f')
        self.addCleanup(service.close)
        files=service.notebook.read(dict(child_id=self.child))['files']
        questions=next(f for f in files if f['section']=='questions')
        self.assertEqual([r['text'] for r in questions['entries']],['Could frost grow inside a closed jar?'])
        with ZipFile(BytesIO(service.export())) as z:
            self.assertEqual(z.read(questions['path']).decode(),questions['markdown'])
            self.assertTrue(all('Sources/'+r['source_id']+'.md' in z.namelist() for r in questions['entries'][0]['source_refs']))
        seeded=starter_context(self.repo,'f',self.child)
        self.assertTrue(any(r['record_kind']=='OPEN_QUESTION' and r['text']==questions['entries'][0]['text'] for r in seeded))
        self.write(mode='dismiss',entry=0,section='questions',version=questions['version'])
        self.assertFalse(self.files()['questions']['entries'])
        self.assertFalse(any(r['record_kind']=='OPEN_QUESTION' for r in starter_context(self.repo,'f',self.child)))
        with self.assertRaises(ContextError):
            service.notebook.read(dict(child_id='someone-else'))

    def test_confirmation_depends_on_revision_and_edit_chain(self):
        s=self.service.note(dict(kind='PARENT_NOTE',subject_id=self.child,text='Fossil footprints'))
        worker=CompilerWorker(self.repo,TaggedCompiler(),'f')
        while worker.run_once():
            pass
        original=self.files()['profile']
        self.write(mode='edit',entry=0,section='profile',version=original['version'],text='Museum field trips')
        current=self.files()['profile']
        self.write(mode='edit',entry=0,section='profile',version=current['version'],text='Looking for tracks')
        self.assertEqual([r['text'] for r in self.files()['profile']['entries']],['Looking for tracks'])
        self.service.note(dict(record_id=s['id'],revision=s['revision'],text='A corrected source'))
        self.assertFalse(self.files()['profile']['entries'])

    def test_cross_language_retrieval_30_pairs_and_three_unrelated_queries(self):
        expected={}
        for literal,_,_ in PAIRS:
            s=self.service.note(dict(kind='PARENT_NOTE',subject_id=self.child,text=literal))
            expected[literal]=s['id']
        worker=CompilerWorker(self.repo,TaggedCompiler(),'f')
        while worker.run_once():
            pass
        literal_hits=tag_hits=0
        for literal,*queries in PAIRS:
            for query in [literal,*queries]:
                baseline=[word for word in expected if relevance(specific_terms(query),specific_terms(word))]
                literal_hits+=baseline==[literal]
                results=starter_context(self.repo,'f',self.child,query)
                tag_hits+=bool(results) and results[0]['source_refs']==[dict(source_id=expected[literal],revision=1)]
        self.assertEqual((literal_hits,tag_hits),(10,30))
        for query in ('Volleyball','컴퓨터 비밀번호','Satellite navigation'):
            self.assertEqual(starter_context(self.repo,'f',self.child,query),[])
        self.assertIn(expected[PAIRS[0][0]],[s['id'] for s in self.service.ask(
            dict(question=PAIRS[0][2],subject_id=self.child))['sources']])

    def test_observations_require_independent_sessions_and_do_not_multiply(self):
        listing={'people':[dict(id='maya',kind='CHILD')],'sources':[],'claims':[],'jobs':[]}
        for i in range(10):
            sid='session-'+str(i)
            src=dict(id='t'+str(i),session_id=sid,subject_id='maya',kind='PARENT_NOTE',text='Original account.',
                     occurred_at='2026-01-01T12:00:00+00:00',revision=1,data={})
            listing['sources'].append(src)
            listing['jobs'].append(dict(id='j'+str(i),scope='session:'+sid))
            claim=dict(id='c'+str(i),origin_job='j'+str(i),kind='INTEREST_TOPIC',subject_id='maya',basis='INFERRED',
                       text='Looks for shapes in stones.',source_refs=[ref(src)])
            listing['claims'].append(claim)
        first=deepcopy(listing)
        first['claims']=first['claims'][:1]
        first['claims'][0]['source_refs'].append(ref(first['sources'][1]))
        self.assertFalse(memory_items(first,'maya')[0]['promotable'])
        self.assertFalse(notebook_files(first,'maya')[0]['entries'])
        profile=notebook_files(listing,'maya')[0]
        self.assertEqual(len(profile['entries']),1)
        self.assertEqual(profile['entries'][0]['session_count'],10)
        self.assertEqual(len(profile['entries'][0]['source_refs']),10)
        self.assertLessEqual(len(profile['body'].split()),150)
        listing['entities']=[dict(id='stones',subject_id='maya',kind='TOPIC')]
        for i,record in enumerate(listing['claims']):
            record.update(entity_id='stones',text=f'Interested in stone shapes on walk {i+1}.')
        self.assertEqual([r['session_count'] for r in notebook_files(listing,'maya')[0]['entries']],[10])
