"""Plan preparation and family handoff with local, authored provider responses."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from src.inquiry_routes import identify_routes, plan_routes
from src.session_preparation import _input
from src.session_starters import SessionWorkshop, planning_options
from tests.test_session_starters import Provider, draft


FOCUS = dict(curiosity=0, creativity=70, critical_thinking=0, persistence=30)
ROUTES = [
    dict(kind='QUESTION', opening='What might a half moon look like from the other side?',
         when='If the child suggests changing where they stand',
         next='Where would you put a friend who should see the whole bright half?',
         skip_when='They have already compared two viewing positions.'),
    dict(kind='ACTION', opening='Use your hands to show where the light goes.',
         when='If it is awkward to hold both hands still',
         next='I can be the light. Which part do you want to move?',
         skip_when='Leave the model if they want to draw instead.'),
]


class RouteContracts(TestCase):
    def test_generated_pair_uses_one_request_and_the_same_material_enters_preparation(self):
        model = Provider()
        candidate = dict(draft()['candidates'][0], title='A half moon', inquiry_routes=list(reversed(ROUTES)))
        model.result = dict(candidates=[candidate])
        workshop = SessionWorkshop(model)
        result = workshop.generate(dict(prompt='Moon phases', request_id='weighted-session'), child_id='child',
            preferences={'coaching_weights':FOCUS}, require_guide=True)
        brief = result['candidates'][0]['brief']
        self.assertEqual(brief['inquiry_routes'], identify_routes(ROUTES))
        self.assertEqual(brief['plan_preferences']['coaching_weights'], FOCUS)
        self.assertEqual(brief['background_facts'][0]['publisher'], 'NASA')
        self.assertEqual(len(model.calls), 1)
        packet, options = model.calls[0]
        self.assertEqual(packet['plan_preferences'], {'coaching_weights':FOCUS})
        self.assertIn('inquiry_routes', options['output_schema']['properties']['candidates']['items']['required'])
        prep = _input(brief, [])['session_brief']
        self.assertEqual(prep['inquiry_routes'], ROUTES)
        self.assertEqual(prep['plan_preferences'], packet['plan_preferences'])
        self.assertEqual(brief, workshop.prepare({'id': brief['starter_id']}, child_id='child'))

    def test_unsupported_weights_and_duplicate_paths_are_rejected(self):
        for weights in ({'curiosity':100}, dict(FOCUS, curiosity=True), dict(FOCUS, persistence=29),
                        dict(FOCUS, persistence=30.0), dict(FOCUS, score=5)):
            with self.subTest(weights=weights), self.assertRaises(ValueError):
                planning_options({'coaching_weights':weights})
        for routes in ([ROUTES[0], ROUTES[0]], [ROUTES[0], dict(ROUTES[1], opening=ROUTES[0]['opening'])]):
            with self.assertRaises(ValueError):
                identify_routes(routes)

    def test_exact_topic_only_freezes_the_ready_paths_the_parent_actually_previewed(self):
        try:
            from src.family.repository import Repository
            from src.family.service import FamilyService
        except ModuleNotFoundError as exc:
            if exc.name == 'sqlalchemy':
                self.skipTest('Family Context dependencies unavailable.')
            raise
        repo = Repository('sqlite:///:memory:', initialize=True)
        self.addCleanup(repo.close)
        family = FamilyService(repo, 'moon')
        self.addCleanup(family.close)
        family.onboard(dict(context_consent_active=True, parent_name='Casey', child_name='Maya', child_id='maya'))
        app = family.rehearsal
        model = app.session_preparer.provider = Provider()
        options = [dict(approach=approach, title='Path '+str(i), distinction=f'Compare views {i}',
                   compare=f'If you stood in spot {i}, which part of the ball would look bright?',
                   leave_to_child='Choose where to stand.', when_to_use='When comparing different views.',
                   small_hint='Make a fist and move around a lamp.', extension=f'Which position would you try after {i}?',
                   skip_when='The child has already tested both positions.', cue_phrases=[], covered_phrases=[])
                   for i, approach in enumerate(('CHECK', 'CHANGE', 'FOLLOW'))]
        model.result = dict(investigations=options)
        for pin in (False, True):
            topic = 'Moon phases' if pin else 'Looking at a half moon'
            exact = app.session_starters.use_topic(dict(prompt=topic), child_id='maya')['brief']
            payload = dict(child_id='maya', starter={'id':exact['starter_id']})
            token = app.warm_preparation(exact, target_child_id='maya')['id']
            app.session_preparer._records[token]['future'].result(timeout=4)
            ready = family.plans.preparation(payload)
            self.assertEqual(ready['status'], 'READY')
            self.assertEqual(ready['inquiry_routes'][0]['opening'], options[0]['compare'])
            self.assertEqual(ready['inquiry_routes'][1]['opening'], options[1]['small_hint'])
            self.assertNotEqual(ready['inquiry_routes'], exact['inquiry_routes'])
            edit = family.plans.revise(dict(payload, route_version=ready['route_version'], text='',
                request_id='refocus-before-save', planning=dict(coaching_weights=FOCUS)))['choices'][0]
            self.assertEqual([r['opening'] for r in edit['brief']['inquiry_routes']],
                             [r['opening'] for r in ready['inquiry_routes']])
            self.assertEqual(edit['brief']['inquiry_route_source'], 'FOCUS_EDIT')
            self.assertNotIn('route_version', edit['brief']['plan_preparation'])
            with self.assertRaisesRegex(ValueError, 'changed'):
                family.plans.save(dict(payload, route_version='0' * 64))
            result = family.plans.save(dict(payload, route_version=ready['route_version']) if pin else payload)['plan']
            frozen = result['brief']
            self.assertEqual(frozen['inquiry_routes'], ready['inquiry_routes'] if pin else exact['inquiry_routes'])
            self.assertEqual(frozen['inquiry_route_source'], 'PREPARATION' if pin else 'PROJECTED')
            retry = family.plans.save(dict(payload, route_version=ready['route_version']) if pin else payload)['plan']
            self.assertEqual(result, retry)
            with self.assertRaisesRegex(ValueError, 'different version'):
                family.plans.save(payload if pin else dict(payload, route_version=ready['route_version']))
            saved_prep = family.plans.preparation(dict(payload, starter={'id':result['id']}))
            self.assertNotIn('route_version', saved_prep)
        self.assertEqual(len(model.calls), 2)

    def test_direct_and_older_plans_work_in_both_languages_without_model(self):
        for language, topic in [('en','Moon phases'), ('ko','달의 모양'), ('ko','Moon phases?')]:
            with self.subTest(language=language, topic=topic):
                plan = SessionWorkshop().use_topic(dict(prompt=topic), child_id='child', language=language,
                                                   preferences={'coaching_weights':FOCUS})['brief']
                self.assertEqual(plan['inquiry_routes'], plan_routes(plan, FOCUS))
                self.assertEqual([p['kind'] for p in plan['inquiry_routes']], ['QUESTION', 'ACTION'])
                self.assertEqual(len({p['id'] for p in plan['inquiry_routes']}), 2)
                if language == 'ko':
                    for r in plan['inquiry_routes']:
                        for key in ('opening', 'next', 'when', 'skip_when'):
                            self.assertRegex(r[key], '[가-힣]')
                self.assertEqual(plan['background_facts'][0]['publisher'], 'NASA')

    def test_weight_only_edit_preserves_saved_lineage_sources_and_exact_restart(self):
        try:
            from src.family.repository import Repository, ref
            from src.family.service import FamilyService
        except ModuleNotFoundError as exc:
            if exc.name == 'sqlalchemy':
                self.skipTest('Family Context dependencies unavailable.')
            raise
        folder = self.enterContext(TemporaryDirectory())
        url = 'sqlite:///' + (Path(folder) / 'family.db').as_posix()
        def open_family():
            repo = Repository(url, initialize=True)
            self.addCleanup(repo.close)
            family = FamilyService(repo, 'test-family')
            self.addCleanup(family.close)
            return family
        family = open_family()
        family.onboard(dict(context_consent_active=True, parent_name='Casey', child_name='Maya',child_id='maya'))
        source = family.note(dict(kind='GROWTH_OBSERVATION', subject_id='maya',
                                  text='Yesterday she drew the Moon.', event_id='moon-source'))
        workshop = family.rehearsal.session_starters
        saved_from = workshop._remember('Moon phases', 'Moon phases', ROUTES[0]['opening'],
            binding=dict(child_id='maya', source_refs=[ref(source)]), inquiry_routes=identify_routes(ROUTES),
            preferences={'coaching_weights':FOCUS})['brief']
        first = family.plans.save(dict(child_id='maya', starter={'id':saved_from['starter_id']}))['plan']
        def edit(plan, weights):
            return family.plans.revise(dict(child_id='maya', starter={'id':plan['id']}, text='',
                request_id='weight-edit', planning={'coaching_weights':weights}))['choices'][0]
        self.assertEqual(edit(first, FOCUS)['brief'], first['brief'])
        similar = edit(first, dict(FOCUS, creativity=90, persistence=10))
        self.assertEqual(similar['brief']['inquiry_routes'], first['brief']['inquiry_routes'])
        changed = edit(first, dict(curiosity=20, creativity=0, critical_thinking=80, persistence=0))
        self.assertEqual(family.plans.listing({'child_id':'maya'})['plans'], [first])
        second = family.plans.save(dict(child_id='maya', starter={'id':changed['id']},
            plan_id=first['plan_id'], expected_version=1))['plan']
        first_routes = first['brief']['inquiry_routes']
        second_routes = second['brief']['inquiry_routes']
        self.assertEqual([r['opening'] for r in first_routes], [r['opening'] for r in second_routes])
        self.assertNotEqual([r['next'] for r in first_routes], [r['next'] for r in second_routes])
        self.assertEqual(first['source_refs'], second['source_refs'])
        self.assertEqual(second['version'], 2)
        fresh = open_family()
        self.assertEqual(fresh.plans.listing({'child_id':'maya'})['plans'], [second])
        started = fresh.rehearsal.begin_context(dict(child_id='maya', adult_script_consent=True,
            input_kind='SYNTHETIC_TEXT', starter={'id':second['id']}))
        self.assertEqual(started['session_brief'], second['brief'])
        self.assertEqual(fresh.rehearsal.begin_context(dict(child_id='maya', adult_script_consent=True,
            input_kind='SYNTHETIC_TEXT', starter={'id':second['id']}))['session_id'], started['session_id'])
        family.erase(dict(record_id=source['id'], revision=source['revision']))
        for key in (changed['id'], second['id']):
            with self.assertRaises(ValueError):
                family.plans.preview({'child_id':'maya', 'starter':{'id':key}})
