"""Use saved workbench editions through the standard family session lifecycle."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from uuid import uuid4

from src.ede.context import coaching_context
from src.ede.fast_card import generate
from src.family.companion import CompanionPilot
from src.family.repository import ContextError, Repository
from src.family.service import FamilyService
from src.family.workbench import Workbench
from src.family.workbench_preview import prepare_preview
from tests.test_coaching_preparation import event
from tests.test_session_starters import Provider, draft


class SourceRunner:
    def run(self, chat, text, history, actions, on_dispatched):
        on_dispatched()
        if text.startswith('Build') or text.startswith('Change'):
            value = 'Higher rain note' if text.startswith('Build') else 'Lower rain note'
            actions.preview = prepare_preview(dict(title='Rain keys', html=
                '<!doctype html><html><body><button>'+value+'</button></body></html>'))
        return 'COMPLETE', ['This is Codex’s suggestion, not the child’s.'], None

    def close(self):
        pass


class WorkbenchSessionTests(TestCase):
    def setUp(self):
        self.stack = self.enterContext(ExitStack())
        box = Path(self.stack.enter_context(TemporaryDirectory()))
        self.url = 'sqlite:///' + (box/'family.sqlite').as_posix()
        self.service, self.workbench = self.runtime()
        self.service.onboard(dict(context_consent_active=True, parent_name='Casey', child_name='Maya', child_id='maya'))
        self.service.repo.add_person('family', 'CHILD', 'Eli', 'eli')

    def runtime(self, family='family'):
        repo = Repository(self.url, initialize=True)
        self.stack.callback(repo.close)
        service = FamilyService(repo, family)
        self.stack.callback(service.close)
        workbench = Workbench(service, SourceRunner(), max_turns=10)
        self.stack.callback(workbench.close)
        return service, workbench

    def send(self, grant, text, base=None):
        identifier = str(uuid4())
        self.workbench.request(grant, 'send', dict(text=text, request_id=identifier, base_preview_id=base))
        self.workbench.executor.submit(lambda: None).result(4)
        view = self.workbench.request(grant, 'view', {})
        self.assertEqual(view['turns'][-1]['status'], 'COMPLETE')
        if view['turns'][-1].get('preview'):
            opened = self.workbench.request(grant, 'preview/open', {'preview_id':identifier})
            self.workbench.request(grant, 'preview/event', dict(ticket=opened['ticket'],event='ready'))
        return identifier

    def picks(self, child='maya'):
        return [(row['id'], item) for row in self.service.recommend_starters(child)['rows'] for item in row['items']
                if item.get('catalog_id', '').startswith(('work_', 'return_'))]

    def save(self, starter, **fields):
        return self.service.plans.save(dict(child_id='maya',starter={'id':starter}, **fields))['plan']

    @staticmethod
    def start(service, plan):
        return service.rehearsal.begin_context(dict(child_id='maya',adult_script_consent=True,
            input_kind='SYNTHETIC_TEXT',starter={'id':plan['id']}))

    def verify_saved_path(self, *, typed):
        grant = self.workbench.open('maya')['grant']
        quote = 'Build rain keys that click when the window is shut.'
        first = self.send(grant, quote)
        (_, idea), = self.picks()
        companion = CompanionPilot(self.service, 'maya')
        self.service.companion = companion
        self.assertIn(idea['id'], [item['id'] for row in companion.inbox({})['feed_rows'] for item in row['items']])
        initial = self.save(idea['id'])
        original = initial['brief']['workbench_ref']
        self.assertEqual(original['preview_id'], first)
        if typed:
            replies = self.service.rehearsal.session_starters.provider = Provider()
            copy = draft()['candidates'][2]
            replies.result = dict(candidates=[dict(copy, workbench_scope='KEEP')])
            edit = self.service.plans.revise(dict(child_id='maya', starter={'id':initial['id']},
                text='Compare the lid being open and closed.', request_id='workbench-edit-ai'))['choices'][0]
            self.assertEqual(replies.calls[0][0]['child_context'][0]['text'], quote)
        else:
            edit = self.service.plans.revise(dict(child_id='maya', starter={'id':initial['id']}, text='',
                opening='When does the rain key sound most like our window?', planning=dict(minutes=6),
                request_id='workbench-edit-direct'))['choices'][0]
        updated = self.save(edit['id'],plan_id=initial['plan_id'],expected_version=1)
        self.assertEqual(updated['brief']['workbench_ref'], original)
        new_version = self.send(grant, 'Change it to use a lower sound.', base=first)
        self.assertNotEqual(new_version, first)
        self.workbench.close()
        fresh, restarted = self.runtime()
        result = self.start(fresh, updated)
        app = fresh.rehearsal
        self.assertEqual(result['session_brief']['saved_plan']['version'], 2)
        self.assertEqual(result['session_brief']['opening'], updated['opening'])
        self.assertEqual(result['session_brief']['workbench_ref'], original)
        evidence = restarted.open_evidence(dict(child_id='maya',record_id=original['source_id'],revision=1))
        self.assertEqual(evidence['text'], quote)
        self.assertIn('Higher rain note', restarted.preview_document(evidence['url'].split('=')[1]))
        with self.assertRaises(ContextError):
            restarted.open_evidence(dict(child_id='eli',record_id=original['source_id'],revision=1))

        engine = app.engine
        engine.push(event('live', 'It sounds better if the rain starts softly.', role='CHILD', start=100))
        snapshot = engine.state.snapshot(300)
        recorded = []
        def response(packet, **options):
            recorded.append(packet)
            return dict.fromkeys(options['output_schema']['properties'])
        generate(SimpleNamespace(provider=SimpleNamespace(request=response), fast_model=None), snapshot)
        packet, = recorded
        self.assertEqual(packet['plan']['workbench_message']['reference'], original)
        self.assertEqual(packet['plan']['workbench_message']['excerpt'], quote)
        self.assertEqual(packet['plan']['saved_plan']['version'], 2)
        self.assertEqual([row['turn_id'] for row in packet['session_evidence']], ['live'])
        self.assertNotIn('Codex’s suggestion', str(packet))
        historical = coaching_context(snapshot)['historical_evidence']
        self.assertIn(quote, [row['text'] for row in historical])
        with fresh.repo.transaction() as c:
            from src.family.models import workbench_outputs
            from sqlalchemy import select
            works = c.execute(select(workbench_outputs)).all()
        app.control(result['session_id'], 'end')
        with fresh.repo.transaction() as c:
            self.assertEqual(c.execute(select(workbench_outputs)).all(), works)

    def test_direct_edit_restores_exact_edition_and_coach_input(self):
        self.verify_saved_path(typed=False)

    def test_model_edit_restores_exact_edition_and_coach_input(self):
        self.verify_saved_path(typed=True)

    def test_scope_return_signal_correction_erasure_and_detach(self):
        grant = self.workbench.open('maya')['grant']
        original = self.send(grant, 'Build a rain keyboard with a long echo.')
        # Showing a project in the gallery is not a request to discuss it again.
        self.workbench.request(grant, 'gallery/pin', {'preview_id':original})
        self.assertEqual(self.picks()[0][0], 'topic')

        self.assertEqual(self.picks('eli'), [])
        self.send(grant, 'Can we test the rain keyboard again tomorrow?', base=original)
        [(lane, choice)] = self.picks()
        self.assertEqual(lane, 'continue')
        plan = self.save(choice['id'])
        reference = plan['brief']['workbench_ref']
        child = dict(record_id=reference['source_id'], revision=1, child_id='maya')
        ticket = self.workbench.open_evidence(child)['url'].split('=')[1]
        other, another = self.runtime('different-family')
        other.onboard(dict(context_consent_active=True,child_name='Other child',child_id='other'))
        with self.assertRaises(ContextError):
            another.open_evidence(dict(child, child_id='other'))

        replies = self.service.rehearsal.session_starters.provider = Provider()
        replies.result = dict(candidates=[dict(draft()['candidates'][2],workbench_scope='DROP',
            opening='Can we test the rain keyboard again tomorrow?')])
        with self.assertRaises(ValueError) as rejected:
            self.service.plans.revise(dict(child_id='maya',starter={'id':plan['id']},
                request_id='retained-workbench-quote',text='Change to foil boats instead.'))
        self.assertIn('earlier project quote', str(rejected.exception.__context__))
        replies.result = dict(candidates=[dict(draft()['candidates'][2],workbench_scope='DROP')])
        changed = self.service.plans.revise(dict(child_id='maya',starter={'id':plan['id']},
            request_id='drop-workbench',text='A new topic today: foil boats instead.'))['choices'][0]
        self.assertNotIn('workbench_ref', changed['brief'])
        detached = self.save(changed['id'], plan_id=plan['plan_id'], expected_version=1)
        self.assertFalse(detached['source_refs'])
        duplicate = self.service.plans.revise(dict(child_id='maya', starter={'id':choice['id']}, text='',
            planning=dict(minutes=9), request_id='different-review'))['choices'][0]
        original_plan = self.save(duplicate['id'])
        corrected = self.service.note(dict(record_id=child['record_id'], revision=1, text='Parent supplied correction.'))
        self.assertEqual(corrected['revision'],2)
        self.assertEqual(self.service.plans.listing(dict(child_id='maya'))['plans'], [detached])
        with self.assertRaises(ContextError):
            self.start(self.service, original_plan)
        with self.assertRaises(ContextError):
            self.workbench.preview_document(ticket)
        self.service.erase(dict(record_id=child['record_id'], revision=2))
        self.assertNotIn('again tomorrow', str(self.workbench.request(grant, 'view', {})['turns']))
        self.assertTrue(self.picks())
        self.assertEqual(self.picks()[0][0], 'topic')

    def test_parent_project_deletion_revokes_the_edition_and_preserves_charge_count(self):
        grant = self.workbench.open('maya')['grant']
        version = self.send(grant, 'Build a rain keyboard with a long echo.')
        self.workbench.request(grant, 'gallery/pin', {'preview_id':version})
        state = self.workbench.request(grant, 'view', {})
        plan = self.save(self.picks()[0][1]['id'])
        work_ref = plan['brief']['workbench_ref']
        proof = self.workbench.open_evidence(dict(child_id='maya',record_id=work_ref['source_id'],revision=1))
        parent = self.workbench.open_gallery()['grant']
        scope = {'project_id':state['project_id']}
        with self.assertRaises(PermissionError):
            self.workbench.request(grant,'history/delete',scope)
        self.assertTrue(self.workbench.request(parent,'history/delete',scope)['deleted'])
        self.assertEqual(self.workbench.request(parent,'gallery/view',{})['gallery'],[])
        after = self.workbench.request(grant,'view',{})
        self.assertEqual(after['remaining'],state['remaining'])
        self.assertEqual(after['turns'],[])
        self.assertEqual(self.picks(),[])
        with self.assertRaises(ContextError):
            self.workbench.preview_document(proof['url'].split('=')[1])
        with self.assertRaises(ContextError):
            self.start(self.service,plan)
        with self.assertRaises(ContextError):
            self.workbench.request(grant,'send',dict(text='Retry old work',request_id=version))
