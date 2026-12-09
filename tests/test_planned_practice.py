"""Selected plans reaching the coaching request. All provider output here is authored."""
from copy import deepcopy
from importlib.util import find_spec
from unittest import SkipTest, TestCase
from unittest.mock import patch

if find_spec('sqlalchemy') is None:
    raise SkipTest('Optional Family Context dependencies are required.')

from src.ede.guided_reasoner import GuidedReasoner
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import Rehearsal
from src.session_preparation import material_version
from src.session_starters import SessionWorkshop
from tests.test_coaching_preparation import event
from tests.test_session_preparation_flow import PipelineProvider, prepared_output
from tests.test_session_starters import Provider


class PlannedPracticeTests(TestCase):
    def test_four_selected_plans_reach_the_coach_without_creating_observations(self):
        topics = {
            'LG204': ('curiosity', 'choose what you need to learn', 'arcade-first-move', 'arcade-pause'),
            'LG205': ('creativity', 'invent a way', 'one-push-trace-the-motion', 'one-push-reach-versus-direction'),
            'LG103': ('critical thinking', 'choose a check', 'same-leak-different-temperature', 'test-without-cup-water'),
            'LG206': ('persistence', 'choose a part', 'tray-find-the-moment-it-fails', 'tray-repeat-the-trouble-spot'),
        }
        for catalog_id, (lens, action, *routes) in topics.items():
            with self.subTest(lens=lens):
                provider = PipelineProvider()
                with patch('src.ede.guided_reasoner.OpenAIReasoner', return_value=provider):
                    coach = GuidedReasoner(enable_search=False, prepare_while_speaking=False)
                repo = Repository('sqlite:///:memory:', initialize=True)
                self.addCleanup(repo.close)
                family = FamilyService(repo, 'test-family', reasoner=coach, prepare_sessions=True)
                self.addCleanup(family.close)
                family.onboard(dict(context_consent_active=True, parent_name='Casey', child_name='Maya', child_id='maya'))
                plan = family.plans.save(dict(child_id='maya', starter=dict(id=catalog_id)))['plan']
                app = family.rehearsal
                opened = app.begin_context(dict(child_id='maya', adult_script_consent=True,
                    starter=dict(id=plan['id']), input_kind='SYNTHETIC_TEXT'))
                self.assertEqual(opened['session_brief'], plan['brief'])
                self.assertEqual(app.engine.state.learning_history, [])
                app.engine.push(event('p1', 'Which part would you like to try?', role='PARENT'))
                snapshot = app.engine.state.snapshot(2000)
                snapshot['delivery_policy'] = dict(cadence_is_target=True)
                result = coach.reason(snapshot)
                kind, packet, _ = provider.requests[-1]
                self.assertEqual(kind, 'COACHING')
                brief = packet['session_brief']
                self.assertEqual(brief['saved_plan']['version'], 1)
                self.assertEqual(brief['saved_plan']['id'], plan['plan_id'])
                self.assertIn(action, brief['educational_opportunity'].lower())
                available = packet['prepared_investigations']['available']
                self.assertEqual([r['id'] for r in available], routes)
                self.assertEqual(brief['plan_preparation']['version'], material_version(available))
                self.assertTrue(all(r['move'] and r['skip_when'] for r in available))
                self.assertEqual([t['turn_id'] for t in packet['session_evidence']], ['p1'])
                self.assertEqual(packet['learning_history'], [])
                self.assertIsNone(result['guidance'])
                self.assertEqual(provider.count('PRESESSION_PREPARATION'), 0)
                snapshot['discussion_boundary'] = dict(turn_id='p1')
                pivot = coach.build_context(snapshot)
                self.assertNotIn('prepared_investigations', pivot)
                self.assertNotIn('educational_opportunity', pivot.get('session_brief', {}))

    def test_selected_async_material_is_pinned_with_source_revisions_only_if_ready_and_current(self):
        app = Rehearsal()
        self.addCleanup(app.session_preparer.close)
        provider = PipelineProvider()
        self.addCleanup(provider.preparation_release.set)
        app.session_preparer.provider = provider
        brief = app.session_starters.use_topic(dict(prompt='Which route might work?'))['brief']
        refs = [dict(source_id='prior', revision=2)]
        permitted = [True]
        token = app.warm_preparation(brief, binding=dict(source_refs=refs), is_current=lambda: permitted[0],
            target_child_id='maya')['id']
        self.assertTrue(provider.preparation_started.wait(2))
        self.assertEqual(app.reviewed_preparation(brief, 'maya'), (brief, []))
        provider.preparation_release.set()
        app.session_preparer._records[token]['future'].result(timeout=3)
        self.assertEqual(app.reviewed_preparation(brief, 'sibling'), (brief, []))
        other = dict(brief, title='New choice')
        self.assertEqual(app.reviewed_preparation(other, 'maya'), (other, []))
        saved, used = app.reviewed_preparation(brief, 'maya')
        self.assertEqual(used, refs)
        self.assertEqual(saved['plan_preparation'], dict(id=token, version=material_version(saved['prepared_investigations'])))
        self.assertEqual([r['compare'] for r in saved['prepared_investigations']],
                         [r['compare'] for r in prepared_output()['investigations']])
        self.assertNotIn('prepared_investigations', brief)
        permitted[0] = False
        with self.assertRaisesRegex(ValueError, 'history'):
            app.reviewed_preparation(brief, 'maya')

    def test_saving_a_draft_reuses_the_same_preparation_under_its_saved_alias(self):
        app = Rehearsal()
        self.addCleanup(app.session_preparer.close)
        provider = PipelineProvider()
        self.addCleanup(provider.preparation_release.set)
        app.session_preparer.provider = provider
        brief = app.session_starters.use_topic(dict(prompt='Which route might work?'))['brief']
        sources = dict(source_refs=[dict(source_id='prior',revision=2)])
        status = app.warm_preparation(brief, binding=sources, target_child_id='maya')
        self.assertTrue(provider.preparation_started.wait(2))
        saved = dict(**brief, saved_plan=dict(starter_id=brief['starter_id'],
            content_revision=brief['content_revision'], id='some-plan', version=1))
        saved['starter_id'] = 'SP_some-plan_1'
        repeated = app.warm_preparation(saved, binding=sources, target_child_id='maya')
        self.assertEqual(repeated['id'], status['id'])
        self.assertEqual(app.session_preparer.attempts, 1)
        other = app.warm_preparation(saved, binding=sources, target_child_id='another-child')
        self.assertNotEqual(other['id'], status['id'])

    def test_revising_keeps_material_provenance_and_supplies_the_selected_practice(self):
        provider = Provider()
        workshop = SessionWorkshop(provider)
        source = dict(kind='BOOK_REFERENCE', title='A book', publisher='Publisher', url='https://example.org/book')
        original = workshop._remember('Read it together', 'A book', 'Which detail would you follow?',
            educational_opportunity='Choose what you want to look up.', source=source, visible_materials=['One book'],
            origin='MATERIAL_SESSION', binding=dict(child_id='maya', source_refs=[]))
        edit = workshop.generate(dict(prompt='Five minutes, please.', request_id='edit-test'),
            child_id='maya', previous_invitation=original['item'])
        packet = provider.calls[0][0]['previous_invitation']
        self.assertEqual(packet['educational_opportunity'], original['brief']['educational_opportunity'])
        self.assertEqual(packet['visible_materials'], ['One book'])
        self.assertEqual(packet['source'], source)
        amended = edit['candidates'][0]['brief']
        self.assertEqual(amended['source'], source)
        self.assertEqual(amended['visible_materials'], ['One book'])
        self.assertNotEqual(amended['content_revision'], original['brief']['content_revision'])

    def test_a_new_guided_draft_cannot_silently_omit_the_planned_action(self):
        for missing in (None, '  '):
            with self.subTest(action=missing):
                provider = Provider()
                provider.result = deepcopy(provider.result)
                provider.result['candidates'][0]['educational_opportunity'] = missing
                with self.assertRaisesRegex(ValueError, 'incomplete'):
                    SessionWorkshop(provider).generate(dict(prompt='Boats', request_id='no-action'))

    def test_easier_discussion_replaces_the_old_hands_on_activity_and_its_preparation(self):
        repo = Repository('sqlite:///:memory:', initialize=True)
        self.addCleanup(repo.close)
        family = FamilyService(repo, 'drawing-family')
        self.addCleanup(family.close)
        family.onboard(dict(context_consent_active=True, parent_name='Casey', child_name='Maya', child_id='maya'))
        original = family.plans.save(dict(child_id='maya', starter=dict(id='LG205')))['plan']
        provider = family.rehearsal.session_starters.provider = Provider()
        revised = dict(title=original['title'], opening='Can you point to where you would give it a push?',
            educational_opportunity='Choose which direction you would try pushing.',
            session_guide=dict(minutes=4, materials=[], explore='Use a finger to trace the motion or talk it through.',
                               wrap_up='Let the child choose which direction to show you.'))
        provider.result = dict(candidates=[revised])
        change = 'Make it easier. Let us talk and use our hands instead of building anything.'
        edit = family.plans.revise(dict(child_id='maya', starter=dict(id=original['id']), text=change,
                                        request_id='easier-discussion'))['choices'][0]
        packet = provider.calls[-1][0]
        self.assertEqual(packet['parent_request'], change)
        self.assertEqual(packet['previous_invitation']['session_guide'], original['session_guide'])
        final = family.plans.save(dict(child_id='maya', starter=dict(id=edit['id']),
                                       plan_id=original['plan_id'], expected_version=1))['plan']
        opened = family.rehearsal.begin_context(dict(child_id='maya', adult_script_consent=True,
                                            starter=dict(id=final['id']), input_kind='SYNTHETIC_TEXT'))
        self.assertEqual(opened['session_brief']['session_guide'], revised['session_guide'])
        self.assertEqual(opened['session_brief']['educational_opportunity'], revised['educational_opportunity'])
        self.assertIn('plan_preparation', original['brief'])
        self.assertNotIn('plan_preparation', final['brief'])
        self.assertFalse(opened['session_brief'].get('prepared_investigations'))
