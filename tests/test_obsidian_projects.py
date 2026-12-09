"""Local file, persistence, and coaching-context integration with authored outputs."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, SkipTest
from unittest.mock import Mock, patch
import importlib.util
import json
import os
from uuid import uuid4

if importlib.util.find_spec('sqlalchemy') is None:
    raise SkipTest('Optional Family Context dependencies are required.')

from src.ede.context import coaching_context
from src.family.repository import ContextError, Repository, ref
from src.family.service import FamilyService
from src.family.starter_context import starter_context
from src.family.inquiry import live_context
from tests.test_family_context import authored_event
from tests.test_session_starters import Provider


class TabletopFixtureCompiler:
    mode = 'AUTHORED_FIXTURE_NOT_AI'

    def compile(self, value):
        claims = []
        for source in value['sources']:
            if source['kind'] == 'PARENT_NOTE':
                for kind, text in [('INTEREST_TOPIC',source['text']),('INTEREST_ACTIVITY','Enjoys comparing evidence.')]:
                    claims.append(self.claim(source,kind,text,'EXPLICIT'))
            if source['data'].get('speaker') == 'CHILD':
                claims.append(self.claim(source,'SESSION_SUMMARY',source['text'],'OBSERVED'))
                if any(phrase in source['text'] for phrase in ('same direction','paper bridge','The tape stopped','The fold held')):
                    prompt = ('Could two dinosaurs walking on different days leave the same tracks?'
                              if 'same direction' in source['text'] else 'Can Maya build a paper bridge the toy bus can use?')
                    kind = 'CHILD_LED_INQUIRY' if 'I want to make a paper bridge' in source['text'] else 'NEXT_INQUIRY'
                    proposal = self.claim(source,kind,
                        prompt,'INFERRED')
                    supporting = next((row for row in value['reference_sources'] if
                        row['data'].get('origin')=='OBSIDIAN_MARKDOWN' and row['subject_id']==source['subject_id']),None)
                    if supporting:
                        proposal['source_refs'].append(ref(supporting))
                    claims.append(proposal)
        return dict(entities=[],claims=claims,links=[],supersedes=[])

    @staticmethod
    def claim(source,kind,text,basis):
        return dict(subject_id=source['subject_id'],entity_id=None,kind=kind,text=text,basis=basis,
                    source_refs=[ref(source)],valid_from=source['occurred_at'],valid_to=None)


class ObsidianProjectsTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'Vault'
        self.root.mkdir()
        self.output = self.root / 'Little Agora'
        self.url = os.environ.get('AGORA_OBSIDIAN_TEST_DATABASE_URL') or 'sqlite:///'+(Path(self.temp.name) / 'pilot.db').as_posix()
        self.family = 'synthetic-vault-'+uuid4().hex
        self.child = 'fictional-child'
        self.open_service()
        self.service.onboard(dict(context_consent_active=True,parent_name='Casey',child_name='Maya'))

    def open_service(self):
        self.repo = Repository(self.url,initialize=self.url.startswith('sqlite:'))
        self.service = FamilyService(self.repo,self.family,compiler=TabletopFixtureCompiler(),
                                     vault_path=self.root,vault_child_id=self.child)
        self.addCleanup(self.repo.close)
        self.addCleanup(self.service.close)
        if not self.url.startswith('sqlite:'):
            self.addCleanup(self.service.onboard,dict(context_consent_active=False))

    def sync(self):
        self.service.vault.sync_once()
        self.assertEqual(self.service.vault.status,'SYNCED')

    def compile(self):
        while self.service.worker.run_once():
            pass
        self.assertFalse(any(job['status'] in ('FAILED','RETRY') for job in self.service.library()['jobs']))

    def test_inbox_evidence_reaches_planning_and_live_inquiry_without_followup_churn(self):
        incoming = self.root / 'Inbox' / 'moon.md'
        incoming.write_text('등불과 달모형으로 달모형의 그림자를 비교했다.',encoding='utf-8')
        philosophy = self.root / 'Inbox' / 'help.md'
        philosophy.write_text('---\nkind: parenting-philosophy\n---\nGive Maya time to finish her idea.',encoding='utf-8')
        self.sync()
        sources_by_kind = {row['kind']:row for row in self.service.library()['sources']}
        note, preference = sources_by_kind['PARENT_NOTE'], sources_by_kind['PHILOSOPHY']
        self.assertNotEqual(note['subject_id'],preference['subject_id'])
        topic = '등불로 달모형 그림자는 어떻게 생겨?'
        records = starter_context(self.repo,self.family,self.child,topic)
        self.assertEqual([(r['text'],r['basis'],r['source_refs']) for r in records],
                         [('등불과 달모형으로 달모형의 그림자를 비교했다.','PARENT_REPORTED',[ref(note)])])
        self.assertEqual(starter_context(self.repo,self.family,self.child,'종이 비행기'),[])
        sibling = self.repo.add_person(self.family,'CHILD','Sibling')['id']
        self.assertEqual(starter_context(self.repo,self.family,sibling,topic),[])
        voice = self.service.pack(self.child,topic)
        self.assertIn(note['id'],[e['id'] for e in voice['evidence']])
        self.assertIsNone(next(e['occurred_at'] for e in voice['evidence'] if e['id']==note['id']))
        self.assertIn('PARENT_PHILOSOPHY',[r['record_kind'] for r in voice['records']])
        sid = self.session(['그림자가 생겼네.'],topic=topic,end=False)
        engine = self.service.rehearsal.engine
        before = coaching_context(engine.state.snapshot(3000))
        self.assertIn(note['id'],[e['id'] for e in before['historical_evidence']])
        self.service.rehearsal.ingest(sid,authored_event(sid,'follow','응, 나도 봤어.'))
        again = coaching_context(engine.state.snapshot(4500))
        self.assertEqual(before['family_context_version'],again['family_context_version'])
        session_row = self.repo.session(self.family,sid)
        changed = live_context(self.repo,self.family,session_row,None,inquiry_topic='종이 비행기')
        self.assertEqual([e['id'] for e in changed['evidence']],[preference['id']])
        incoming.write_text('물감을 섞어서 색을 만들어 봤다.',encoding='utf-8')
        self.service.vault.sync_once()
        self.assertEqual(self.service.vault.status,'WAITING_FOR_SESSION_END')
        self.service.rehearsal.refresh_context()
        self.assertEqual(before['historical_evidence'],coaching_context(engine.state.snapshot(4500))['historical_evidence'])
        self.service.rehearsal.control(sid,'end')
        self.sync()
        self.assertEqual([e['id'] for e in live_context(self.repo,self.family,session_row,None)['evidence']],[preference['id']])

    def test_vault_lineage_is_saved_with_a_real_plan_and_retracted_after_later_edit(self):
        incoming = self.root / 'Inbox' / 'bridge.md'
        previous = 'Maya tried a paper bridge and saw the middle bend at six pennies.'
        incoming.write_text(previous,encoding='utf-8')
        self.sync()
        source, = self.service.library()['sources']
        provider = self.service.rehearsal.session_starters.provider = Provider()
        choices = self.service.generate_starters(dict(child_id=self.child,
            prompt='A paper bridge and pennies',request_id='bridge-vault-plan'))['candidates']
        self.assertEqual(provider.calls[0][0]['child_context'],
            [dict(text=previous,record_kind='PARENT_NOTE',basis='PARENT_REPORTED')])
        selected = self.service.plans.save(dict(child_id=self.child,starter={'id':choices[1]['item']['id']}))['plan']
        self.service.close()
        self.repo.close()
        self.open_service()
        self.sync()
        sid = self.service.rehearsal.begin_context(dict(adult_script_consent=True,child_id=self.child,
            starter={'id':selected['id']}))['session_id']
        self.assertEqual(self.repo.session(self.family,sid)['starting_source_refs'],[ref(source)])
        engine = self.service.rehearsal.engine
        self.assertEqual([r['id'] for r in engine.state.historical_evidence],[source['id']])
        incoming.write_text('Maya looked through a telescope.',encoding='utf-8')
        self.service.vault.sync_once()
        self.assertEqual(self.service.vault.status,'WAITING_FOR_SESSION_END')
        self.assertEqual([r['id'] for r in engine.state.historical_evidence],[source['id']])
        self.service.rehearsal.control(sid,'end')
        self.sync()
        with self.assertRaises(ContextError):
            self.service.plans.open(dict(child_id=self.child,plan_id=selected['id'],version=selected['version']))

    def test_compiled_vault_evidence_ranks_projects_and_stale_options_cannot_be_used(self):
        incoming = self.root / 'Inbox' / 'mystery.md'
        incoming.write_text('---\ndate: 2026-10-01\n---\nMaya chooses to write mystery stories. The reader missed the ending clue.',encoding='utf-8')
        self.sync()
        source, = self.service.library()['sources']
        self.service.worker.compiler = Mock()
        self.service.worker.compiler.mode = 'AUTHORED_FIXTURE_NOT_AI'
        claim = self.service.worker.compiler.compile
        claim.return_value = dict(entities=[],links=[],supersedes=[],claims=[
            TabletopFixtureCompiler.claim(source,'INTEREST_ACTIVITY','She chooses to write mystery stories.','EXPLICIT'),
            TabletopFixtureCompiler.claim(source,'REASONING_OBSERVATION','The reader missed the ending clue.','OBSERVED')])
        self.compile()
        seeded = starter_context(self.repo,self.family,self.child,'The reader missed the ending clue')
        self.assertEqual(seeded[0]['record_kind'],'REASONING_OBSERVATION')
        projects = self.service.projects
        offer = projects.invitation(dict(child_id=self.child))['offer']
        self.assertEqual((offer['kind'],offer['source_refs']),('STORY',[ref(source)]))
        another_child = self.repo.add_person(self.family,'CHILD','Sibling')['id']
        self.assertEqual(projects.invitation(dict(child_id=another_child))['offer']['kind'],'MAKE')
        project = projects.start(dict(child_id=self.child,offer_id=offer['id']))
        self.assertEqual(project['origin_documents'],[ref(source)])
        self.sync()
        exported = self.output / 'Projects' / f'{project["id"]}.md'
        self.assertIn('[[Inbox/mystery.md|Parent document]]',exported.read_text(encoding='utf-8'))
        projects.add_note(dict(project_id=project['id'],kind='ATTEMPT',request_id='first-draft',
            text='The reader missed the ending clue in the first draft.'))
        def respond(packet, **_):
            refs = [packet['attempts'][-1]['id'],packet['family_context'][0]['id']]
            return dict(options=[dict(title='Move the clue',action='Place the clue before the first guess.',
                question='When does the reader need the clue?',evidence_ids=refs),
                dict(title='Try a second reader',action='Ask one more person to mark their first guess.',
                question='What do they notice on their own?',evidence_ids=refs[:1])])
        payload = dict(project_id=project['id'])
        with self.repo.transaction() as connection:
            _, packet = projects._direction_packet(connection,project['id'],'en')
        self.assertNotIn('family_context',packet)
        projects.share_artifact_text = True
        projects.provider = Mock()
        projects.provider.request.side_effect = respond
        first = projects.directions(payload)['options'][0]
        self.assertEqual(projects.provider.request.call_args.args[0]['family_context'][0]['source_refs'],[ref(source)])
        saved = projects.choose_direction(dict(payload,option_id=first['id']))
        self.assertEqual(saved['next_step'],first['action'])
        pending = projects.directions(payload)['options'][0]
        incoming.unlink()
        self.sync()
        self.sync()
        self.assertNotIn('Parent document',exported.read_text(encoding='utf-8'))
        with self.assertRaisesRegex(ContextError,'PROJECT_DIRECTION_CHANGED'):
            projects.choose_direction(dict(payload,option_id=pending['id']))
        self.assertIsNone(projects.overview(self.child)['projects'][0]['next_step'])
        self.assertIsNone(projects.invitation(dict(child_id=self.child))['offer'])

    def test_erasing_unaccepted_vault_offer_cannot_restore_its_stale_id(self):
        incoming = self.root / 'Inbox' / 'interest.md'
        incoming.write_text('Maya chooses to write short mystery stories.',encoding='utf-8')
        self.sync()
        row, = self.service.library()['sources']
        self.service.worker.compiler = Mock()
        self.service.worker.compiler.mode = 'AUTHORED_FIXTURE_NOT_AI'
        self.service.worker.compiler.compile.return_value = dict(entities=[],links=[],supersedes=[],claims=[
            TabletopFixtureCompiler.claim(row,'INTEREST_ACTIVITY','She chooses to write short mystery stories.','EXPLICIT')])
        self.compile()
        projects = self.service.projects
        payload = dict(child_id=self.child)
        offer = projects.invitation(payload)['offer']
        self.assertEqual(offer['kind'],'STORY')
        incoming.unlink()
        self.sync()
        self.sync()
        with self.assertRaisesRegex(ContextError,'PROJECT_OFFER_EXPIRED'):
            projects.start(dict(payload,offer_id=offer['id']))
        fallback = projects.invitation(payload)['offer']
        self.assertEqual(fallback['kind'],'MAKE')
        self.assertNotEqual(fallback['id'],offer['id'])
        self.assertNotIn('source_refs',fallback)

    def test_project_runs_from_a_parent_recorded_attempt_to_an_explicit_result(self):
        projects = self.service.projects
        start = dict(child_id=self.child, request_id='garden-plan', goal='Grow a bean on the windowsill',
                     finish_when='Show a new leaf and explain what helped it grow')
        pid = projects.start(start)['id']
        self.assertEqual(projects.start(start)['id'], pid)
        def add(kind, rid, text, **values):
            return projects.add_note(dict(project_id=pid, kind=kind, request_id=rid, text=text, **values))
        with self.assertRaisesRegex(ContextError, 'INVALID_PROJECT_DATE'):
            add('MILESTONE', 'first-leaf', 'Watch for a new leaf', due_date='2026-02-30')
        planned = add('MILESTONE', 'first-leaf', 'Watch for a new leaf', due_date='2026-12-03',
                      focus='CRITICAL_THINKING')
        mid = planned['milestones'][0]['id']
        first = dict(milestone_id=mid, next_step='Compare a seed in the shade')
        attempt = add('ATTEMPT', 'v1', 'The roots came out, but there is no leaf yet.', **first)
        self.assertEqual(add('ATTEMPT', 'v1', 'The roots came out, but there is no leaf yet.', **first), attempt)
        self.assertFalse(attempt['milestones'][0]['met'])
        sid = attempt['steps'][0]['id']
        feedback = add('FEEDBACK', 'advice', 'Try keeping the amount of water the same.', reviewed_step_id=sid)
        self.assertEqual(feedback['steps'][0]['feedback'][0]['text'], 'Try keeping the amount of water the same.')
        self.assertEqual(feedback['steps'][0]['evidence']['basis'], 'PARENT_RECORD')
        with self.assertRaisesRegex(ContextError, 'INVALID_PROJECT_STEP'):
            add('FEEDBACK', 'wrong-version', 'Do not attach this.', reviewed_step_id=mid)
        with self.assertRaisesRegex(ContextError, 'CONFIRM_PROJECT_RESULT'):
            add('RESULT', 'finish', 'One seed has a green leaf.', milestone_id=mid, milestone_met=True)
        result = add('RESULT', 'finish', 'One seed has a green leaf.', milestone_id=mid, milestone_met=True, confirmed=True)
        self.assertEqual(result['status'], 'COMPLETED')
        self.assertTrue(result['milestones'][0]['met'])
        self.assertEqual(result['session_ids'], [])
        self.service.close()
        self.repo.close()
        self.open_service()
        self.assertEqual(self.service.projects.overview(self.child)['projects'][0], dict(result, recordable=[]))
        self.sync()
        markdown = (self.output/'Projects'/f'{pid}.md').read_text(encoding='utf-8')
        self.assertIn('[x] Watch for a new leaf (2026-12-03)', markdown)
        self.assertIn('Try keeping the amount of water the same.', markdown)
        self.assertIn('Parent record', markdown)
        from io import BytesIO
        from zipfile import ZipFile
        with ZipFile(BytesIO(self.service.export())) as export:
            self.assertIn('Version 2', export.read(f'Projects/{pid}.md').decode())
        other = 'other-' + uuid4().hex
        self.repo.configure(other, True)
        from src.family.inquiry import InquiryProjects
        with self.assertRaisesRegex(ContextError, 'PROJECT_NOT_FOUND'):
            InquiryProjects(self.repo, other).add_note(
                dict(project_id=pid, kind='FEEDBACK', request_id='cross-family', text='No.', reviewed_step_id=sid))
        reopened = self.service.projects.remove_step({'project_id':pid, 'step_id':result['steps'][-1]['id']})
        self.assertEqual(reopened['status'], 'ACTIVE')
        self.assertFalse(reopened['milestones'][0]['met'])
        self.assertEqual(reopened['next_step'], first['next_step'])
        self.service.onboard({'context_consent_active':False})
        from sqlalchemy import select
        from src.family.models import project_notes, project_steps
        with self.repo.transaction() as connection:
            for table in (project_notes, project_steps):
                self.assertIsNone(connection.execute(select(table.c.id).where(
                    table.c.family_id==self.family, table.c.project_id==pid)).first())

    def session(self, words, *, project=None, day='2026-11-10', end=True, topic='What can dinosaur tracks tell us?'):
        rehearsal = self.service.rehearsal
        with patch('src.family.repository.now',return_value=day+'T10:00:00+00:00'):
            sid = rehearsal.begin_context(dict(adult_script_consent=True,child_id=self.child,
                topic=topic,project_id=project))['session_id']
        for i,turn in enumerate(words):
            speaker,text = ('CHILD',turn) if isinstance(turn,str) else turn
            event = authored_event(sid,tid=f't{i}',text=text,speaker=speaker)
            event.update(start_ms=2140+i*100,end_ms=2200+i*100)
            rehearsal.ingest(sid,event)
        if end:
            rehearsal.control(sid,'end')
        return sid

    def test_markdown_round_trip_redaction_and_recovery(self):
        source = self.root / 'Inbox' / 'child-context.md'
        source.write_text('---\ndate: 2025-05-01\n---\nMaya used to draw dinosaur maps.',encoding='utf-8')
        self.sync()
        self.compile()
        self.sync()
        old = self.service.library()['sources'][0]
        self.assertEqual(old['occurred_at'][:10],'2025-05-01')
        profile = self.output / 'Children' / f'{self.child}.md'
        self.assertIn('Activities they enjoy',profile.read_text(encoding='utf-8'))
        self.assertIn('[[Inbox/child-context.md|Parent document]]',profile.read_text(encoding='utf-8'))
        self.sync()
        self.assertEqual(self.service.library()['sources'][0]['revision'],1)
        source.write_text('Maya now wants to draw constellations.',encoding='utf-8')
        self.sync()
        self.assertNotIn('dinosaur maps',profile.read_text(encoding='utf-8'))
        revised = self.service.library()['sources'][0]
        self.assertEqual((revised['id'],revised['revision']),(old['id'],2))
        self.assertTrue(revised['data']['date_unknown'])
        self.assertEqual(self.service.ask(dict(question='constellations',subject_id=self.child,
            since='2020-01-01'))['status'],'NO_EVIDENCE')
        self.compile()
        self.sync()
        self.assertIn('constellations',profile.read_text(encoding='utf-8'))

        inbox = self.root / 'Inbox'
        unavailable = self.root / 'Inbox-offline'
        inbox.rename(unavailable)
        self.service.vault.sync_once()
        self.assertEqual(self.service.vault.status,'VAULT_UNAVAILABLE_OR_UNREADABLE')
        self.assertTrue(self.service.library()['sources'])
        unavailable.rename(inbox)
        source.unlink()
        self.sync()
        self.assertTrue(self.service.library()['sources'])
        self.sync()
        self.assertFalse(self.service.library()['sources'])
        self.assertNotIn('constellations',profile.read_text(encoding='utf-8'))
        self.assertEqual(self.service.ask(dict(question='constellations',subject_id=self.child))['status'],'NO_EVIDENCE')

        sid = self.session(['The tracks both face the same direction.'])
        self.compile()
        self.sync()
        note = self.output / 'Sessions' / f'{sid}.md'
        self.assertIn('00:02.140',note.read_text(encoding='utf-8'))
        self.assertIn('## Summary',note.read_text(encoding='utf-8'))
        stored = next(row for row in self.service.library()['sources'] if row['session_id']==sid)
        self.service.note(dict(record_id=stored['id'],revision=stored['revision'],text='The tracks are at different angles.'))
        self.sync()
        self.assertNotIn('same direction',note.read_text(encoding='utf-8'))
        self.assertIsNone(self.service.projects.overview(self.child)['suggestion'])
        self.compile()
        self.sync()
        content = note.read_bytes()
        self.service.close()
        self.repo.close()
        self.open_service()
        self.sync()
        self.assertEqual(note.read_bytes(),content)
        self.assertEqual(list(note.parent.glob('*.md')),[note])
        own = inbox / 'keep.md'
        own.write_text('Parent owns this original.',encoding='utf-8')
        self.service.onboard(dict(context_consent_active=False))
        self.assertFalse(note.exists())
        self.assertTrue(own.exists())
        self.service.onboard(dict(context_consent_active=True,child_name='Maya'))
        self.service.vault.sync_once()
        self.assertEqual(self.service.vault.status,'DISABLED')
        self.assertFalse(self.service.library()['sources'])

    def test_child_project_reopens_on_later_day_and_uses_only_relevant_evidence(self):
        incoming = self.root / 'Inbox' / 'family-observation.md'
        incoming.write_text('Maya chooses to compare dinosaur tracks for clues.',encoding='utf-8')
        self.sync()
        self.compile()
        original = self.session(['The tracks point the same direction, so they walked together.'],day='2026-10-01')
        self.compile()
        overview = self.service.projects.overview(self.child)
        candidate = overview['suggestion']
        self.assertEqual(candidate['origin_session_id'],original)
        self.assertEqual(candidate['evidence'][1]['text'],'Maya chooses to compare dinosaur tracks for clues.')
        self.assertFalse(overview['projects'])
        sibling = self.repo.add_person(self.service.family_id,'CHILD','Sibling')['id']
        self.assertIsNone(self.service.projects.overview(sibling)['suggestion'])
        payload = dict(child_id=self.child,candidate_id=candidate['id'],goal='Make a two-track mystery kit',
                       finish_when='A family member solves it and explains which clue they used.')
        project = self.service.projects.start(payload)
        self.assertEqual(self.service.projects.start(payload)['id'],project['id'])
        project_id = project['id']
        first = self.session(['I changed the depth of one footprint. Dad spotted the deeper one even after I switched the order.'],
                             project=project_id,day='2026-10-03')
        evidence = next(row for row in self.service.library()['sources'] if row['session_id']==first)
        attempt = dict(project_id=project_id,**ref(evidence),kind='ATTEMPT',next_step='Change one footprint depth.')
        self.service.projects.record(attempt)
        self.service.projects.record(attempt)
        self.assertEqual(len(self.service.projects.overview(self.child)['projects'][0]['steps']),1)
        # An unrelated newer record and even an identical term alone must not substitute for the actual attempt.
        self.service.note(dict(subject_id=self.child,text='I saw dinosaur footprints at the museum yesterday.'))
        sid = self.session(['The footprints still look alike. Should I change the depth again?'],project=project_id,end=False)
        rehearsal = self.service.rehearsal
        context = coaching_context(rehearsal.engine.state.snapshot(3000))
        self.assertEqual([row['id'] for row in context['historical_evidence'] if row['kind']=='TRANSCRIPT'],[evidence['id']])
        self.assertIn('interests',context['child_brief'])
        event = authored_event(sid,tid='unrelated',text='The Moon has footprints too. Why is the Moon a crescent?')
        event.update(start_ms=3300,end_ms=3400)
        rehearsal.ingest(sid,event)
        moved=coaching_context(rehearsal.engine.state.snapshot(3500))
        self.assertEqual([r for r in moved['historical_evidence'] if r['kind']=='TRANSCRIPT'],[])
        rehearsal.control(sid,'end')
        last = self.session(['I pressed one track deeper. Dad solved the kit and pointed to the deep footprint.'],
                            project=project_id,day='2026-11-11')
        result = next(row for row in self.service.library()['sources'] if row['session_id']==last)
        with self.assertRaisesRegex(ContextError,'CONFIRM_PROJECT_RESULT'):
            self.service.projects.record(dict(project_id=project_id,**ref(result),kind='RESULT'))
        self.service.projects.record(dict(project_id=project_id,**ref(result),kind='REVISION',next_step='Test the clue.'))
        finished = self.service.projects.record(dict(project_id=project_id,**ref(result),kind='RESULT',confirmed=True))
        self.assertEqual(finished['status'],'COMPLETED')
        self.sync()
        project_note = self.output / 'Projects' / f'{project_id}.md'
        self.assertIn('deep footprint',project_note.read_text(encoding='utf-8'))
        self.assertIn(f'Sessions/{original}.md',project_note.read_text(encoding='utf-8'))
        self.service.note(dict(record_id=result['id'],revision=result['revision'],text='We have not tested it yet.'))
        self.sync()
        self.assertNotIn('deep footprint',project_note.read_text(encoding='utf-8'))
        self.assertEqual(self.service.projects.overview(self.child)['projects'][0]['status'],'ACTIVE')

    def test_five_day_replay_uses_two_earlier_attempts_and_one_project(self):
        fixture = Path(__file__).resolve().parents[1] / 'evaluations/family_context/five_day_bridge.json'
        replay = json.loads(fixture.read_text(encoding='utf-8'))
        opening, attempt, gap, revision, last = replay['days']
        self.service.note(dict(kind='PHILOSOPHY',text=replay['philosophy'],occurred_at=opening['date']+'T09:00:00+00:00'))
        origin = self.session(opening['turns'],day=opening['date'],topic=replay['topic'])
        self.compile()
        suggestion = self.service.projects.overview(self.child)['suggestion']
        self.assertEqual(suggestion['origin_session_id'],origin)
        project_id = self.service.projects.start(dict(child_id=self.child,candidate_id=suggestion['id'],
            goal=replay['goal'],finish_when=replay['finish_when']))['id']

        def record(day, sid, **extra):
            original = day['turns'][day['evidence_index']][1]
            source = next(row for row in self.service.library()['sources'] if row['session_id']==sid and row['text']==original)
            self.service.projects.record(dict(project_id=project_id,**ref(source),kind=day['step_kind'],
                next_step=day.get('next_step'),**extra))
            return source

        first = record(attempt,self.session(attempt['turns'],project=project_id,day=attempt['date'],topic=replay['topic']))
        planning_text=attempt['turns'][-1][1]
        planning_turn=next(row for row in self.service.library()['sources'] if row['text']==planning_text)
        wrong_step=dict(project_id=project_id,**ref(planning_turn),kind='ATTEMPT',next_step=attempt['next_step'])
        wrong_id=self.service.projects.record(wrong_step)['steps'][-1]['id']
        removal=dict(project_id=project_id,step_id=wrong_id)
        self.assertEqual(len(self.service.projects.remove_step(removal)['steps']),1)
        restored_id=self.service.projects.record(wrong_step)['steps'][-1]['id']
        self.assertNotEqual(wrong_id,restored_id)
        self.assertEqual(len(self.service.projects.remove_step(removal)['steps']),2)
        self.service.projects.remove_step(dict(project_id=project_id,step_id=restored_id))
        self.assertEqual(self.repo.source(self.family,planning_turn['id'])['text'],planning_text)
        note = self.service.note(dict(kind='GROWTH_OBSERVATION',subject_id=self.child,text=gap['parent_note'],
            occurred_at=gap['date']+'T18:00:00+00:00'))
        self.session(gap['turns'],day=gap['date'],topic='What needs to go to school?')
        self.assertEqual(note['data']['basis'],'PARENT_REPORTED')
        self.assertIn(note['id'],[row['id'] for row in self.service.ask(dict(question='Grandma'))['sources']])
        self.assertEqual(len(self.service.projects.overview(self.child)['projects'][0]['steps']),1)
        second = record(revision,self.session(revision['turns'],project=project_id,day=revision['date'],topic=replay['topic']))
        self.compile()
        self.assertIsNone(self.service.projects.overview(self.child)['suggestion'])

        current = last['turns'][:last['decision_index']+1]
        rehearsal = self.service.rehearsal
        fresh = self.session(current,day=last['date'],topic=replay['topic'],end=False)
        context = coaching_context(rehearsal.engine.state.snapshot(3500))
        self.assertEqual([row['kind'] for row in context['historical_evidence']],['PHILOSOPHY'])
        rehearsal.control(fresh,'end')
        linked = self.session(current,project=project_id,day=last['date'],topic=replay['topic'],end=False)
        context = coaching_context(rehearsal.engine.state.snapshot(3500))
        self.assertEqual([row['id'] for row in context['historical_evidence'] if row['kind']=='TRANSCRIPT'],[first['id'],second['id']])
        steps = [row['project_step'] for row in context['family_context'] if 'project_step' in row]
        self.assertEqual(steps,[dict(kind='ATTEMPT',next_step=attempt['next_step']),
                                dict(kind='REVISION',next_step=revision['next_step'])])
        self.assertNotIn(note['id'],[row['id'] for row in context['historical_evidence']])
        self.assertEqual([row['occurred_at'][:10] for row in context['historical_evidence'][:2]],[attempt['date'],revision['date']])
        for index,(speaker,text) in enumerate(last['turns'][len(current):],start=len(current)):
            event = authored_event(linked,tid=f't{index}',text=text,speaker=speaker)
            event.update(start_ms=2140+index*100,end_ms=2200+index*100)
            rehearsal.ingest(linked,event)
        rehearsal.control(linked,'end')
        result = record(last,linked,confirmed=True)
        self.sync()
        project = self.service.projects.overview(self.child)['projects'][0]
        self.assertEqual([step['kind'] for step in project['steps']],['ATTEMPT','REVISION','RESULT'])
        self.assertEqual(project['status'],'COMPLETED')
        self.assertEqual(len(list((self.output / 'Projects').glob('*.md'))),1)
        self.service.note(dict(record_id=result['id'],revision=result['revision'],text='We counted to ten after one penny had already fallen.'))
        self.assertEqual(self.service.projects.overview(self.child)['projects'][0]['status'],'ACTIVE')
        self.service.note(dict(record_id=first['id'],revision=first['revision'],text='We never taped that version.'))
        sid = self.session(['Are the cups at the same distance? Should I add tape?'],project=project_id,
                           day=last['date'],topic=replay['topic'],end=False)
        context = coaching_context(rehearsal.engine.state.snapshot(3500))
        self.assertEqual([row['id'] for row in context['historical_evidence'] if row['kind']=='TRANSCRIPT'],[second['id']])
        rehearsal.control(sid,'end')
