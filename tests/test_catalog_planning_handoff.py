"""Exercise the public recommendation, child-bound edition and durable planning paths together."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.family.companion import CompanionPilot
from src.family.repository import Repository, ref
from src.family.service import FamilyService
from src.session_catalog import catalog_items


class CatalogPlanningHandoff(unittest.TestCase):
    def setUp(self):
        self.stack = self.enterContext(ExitStack())
        directory = self.stack.enter_context(TemporaryDirectory())
        self.url = 'sqlite:///' + (Path(directory) / 'family.db').as_posix()
        self.app = self.start_server()
        self.app.onboard(dict(context_consent_active=True, child_name='Sam', child_id='sam'))
        self.app.set_language({'language': 'ko'})

    def start_server(self):
        repo = Repository(self.url, initialize=True)
        self.stack.callback(repo.close)
        app = FamilyService(repo, 'fixture-family')
        app.companion = CompanionPilot(app, 'sam')
        self.stack.callback(app.close)
        return app

    def test_second_choice_edit_save_and_restart_reaches_live_engine(self):
        app = self.app
        inbox = app.companion.inbox({})
        choice = inbox['feed_rows'][0]['items'][1]
        selector = dict(id=choice['id'])
        scope = dict(child_id='sam', starter=selector, catalog_revision=choice['catalog_revision'])
        for open_plan in (app.plans.preview, app.planning_dialogue.open):
            with self.assertRaisesRegex(ValueError, 'edition'):
                open_plan(dict(scope, catalog_revision='stale'))
        room = app.planning_dialogue.open(scope)['draft']
        original = app.plans.preview(dict(child_id='sam', starter=dict(id=room['base_id'])))['brief']
        self.assertEqual(original['title'], choice['title'])
        self.assertEqual(original['content_revision'], choice['content_revision'])
        self.assertEqual(original['catalog_selector'], selector['id'])
        edit = app.plans.revise(dict(child_id='sam', starter=dict(id=room['base_id']), text='',
            request_id='shorter-today', planning=dict(minutes=9),
            opening='두 가지 중 어느 쪽부터 볼까?'))['choices'][0]
        first = app.plans.save(dict(child_id='sam', starter=dict(id=edit['id'])))['plan']
        fresh = self.start_server()
        opened = fresh.plans.open(dict(child_id='sam', plan_id=first['plan_id'], version=first['version']))['plan']
        self.assertEqual(opened, first)
        started = fresh.rehearsal.begin_context(dict(adult_script_consent=True, input_kind='SYNTHETIC_TEXT',
                                                      child_id='sam', starter=dict(id=opened['id'])))
        live = fresh.rehearsal.engine.state.session_brief
        for key in ('catalog_id','catalog_revision','catalog_selector','content_revision','opening','session_guide'):
            self.assertEqual(live[key], opened['brief'][key], key)
        self.assertEqual(live['catalog_id'], choice['catalog_id'])
        self.assertEqual(live['session_guide']['minutes'], 9)
        self.assertEqual(live['opening'], '두 가지 중 어느 쪽부터 볼까?')
        fresh.rehearsal.control(started['session_id'], 'end')

    def test_personalized_alternate_keeps_binding_after_draft_restart(self):
        app = self.app
        note = app.note(dict(kind='PARENT_NOTE', text='Sam wants to revisit the lunch line.',
                             subject_id='sam', event_id='lunch-draft'))
        work = next(row for row in catalog_items('ko') if row['catalog_id'] == 'AG053')
        card = app.rehearsal.session_starters.bind_feed_item(work, 'sam', [ref(note)])
        room = app.planning_dialogue.open(dict(child_id='sam', starter=dict(id=card['id']),
                                               catalog_revision=work['catalog_revision']))['draft']
        fresh = self.start_server()
        fresh.planning_dialogue.status(dict(child_id='sam', draft_id=room['id']))
        def preview(key, child='sam'):
            return fresh.plans.preview(dict(child_id=child, starter=dict(id=key)))['brief']
        base = preview(room['base_id'])
        alternate_id = base['alternate_intent']['id']
        other = preview(alternate_id)
        self.assertEqual(other['alternate_intent']['id'], base['starter_id'])
        self.assertEqual(other['catalog_selector'], 'AG053-listen-ko')
        self.assertEqual(other['catalog_revision'], base['catalog_revision'])
        self.assertNotEqual(other['content_revision'], base['content_revision'])
        fresh.repo.add_person('fixture-family', 'CHILD', 'Lee', 'lee')
        with self.assertRaises(ValueError):
            preview(alternate_id, 'lee')
        saved = fresh.plans.save(dict(child_id='sam', starter=dict(id=alternate_id)))['plan']
        fresh.note(dict(record_id=note['id'], revision=note['revision'], text='Sam meant the bus line.'))
        for key in (base['starter_id'], alternate_id, saved['id']):
            with self.assertRaises(ValueError):
                preview(key)
        self.assertNotIn(saved['plan_id'], [p['plan_id'] for p in fresh.plans.listing(dict(child_id='sam'))['plans']])

    def test_public_preparation_survives_save_restart_and_live_handoff(self):
        app = self.app
        choice = app.plans.preview(dict(child_id='sam', starter={'id':'AG002-ko'}))['brief']
        with patch.object(app, '_starter_context', side_effect=AssertionError('Unexpected private lookup')):
            prepared = app.rehearsal.preparation_inputs(choice, child_id='sam')
        self.assertEqual(prepared['context'], [])
        saved = app.plans.save(dict(child_id='sam', starter={'id':'AG002-ko'}))['plan']
        self.assertEqual(saved['source_refs'], [])
        fresh = self.start_server()
        started = fresh.rehearsal.begin_context(dict(adult_script_consent=True, input_kind='SYNTHETIC_TEXT',
            child_id='sam', starter={'id':saved['id']}))
        live = fresh.rehearsal.engine.state.session_brief
        for key in ('plan_preparation', 'prepared_investigations', 'background_facts'):
            self.assertEqual(live[key], choice[key])
        self.assertEqual(fresh.rehearsal.session_preparer.attempts, 0)
        fresh.rehearsal.control(started['session_id'], 'end')

    def test_temporary_request_does_not_change_other_home_or_create_family_history(self):
        inbox = self.app.companion.inbox
        first = inbox({})
        change = inbox(dict(feed_request='동물'))
        self.assertEqual(change['feed_today']['status'], 'applied')
        self.assertTrue(change['feed_rows'])
        missing = inbox(dict(feed_request='zzzznonexistent'))
        self.assertEqual(missing['feed_today']['status'], 'unmatched')
        self.assertEqual(missing['feed_rows'], [])
        self.assertEqual(inbox({}), first)
        self.assertEqual(self.app.library()['sources'], [])
