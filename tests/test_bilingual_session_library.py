from copy import deepcopy
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.ede.web_search import public_citation
from src.plan_background import preparation_readings
from src.session_library import prepare_library, shelf
from src.session_preparation import _input
from src.session_starters import SessionWorkshop


class LibraryTests(unittest.TestCase):
    def test_every_edition_opens_with_branches_and_exact_public_readings_in_preparation(self):
        editions = []
        for lang in ('en','ko'):
            genres = shelf(lang)
            self.assertEqual([len(g['items']) for g in genres], [18,18,16,16,16,16])
            ids = []
            for genre in genres:
                for item in genre['items']:
                    with self.subTest(id=item['id']):
                        brief = SessionWorkshop().prepare({'id':item['id']})
                        ids.append(brief['library_id'])
                        self.assertEqual(brief['title'], item['title'])
                        self.assertEqual('one_page',brief['parent_briefing']['format'])
                        branches = brief['parent_briefing']['responses']
                        self.assertGreaterEqual(len(set(r['reply'] for r in branches)),2)
                        self.assertTrue(all(brief[key].strip() for key in ('opening','educational_opportunity')))
                        self.assertTrue(all(brief['session_guide'][key].strip() for key in ('explore','wrap_up')))
                        self.assertTrue(brief['background_facts'])
                        self.assertTrue(all(public_citation(f['url']) and f['publisher'] and f['text']
                                            for f in brief['background_facts']))
                        setup = _input(brief, [])['session_brief']
                        self.assertEqual([f['id'] for f in setup['readings']], [f['id'] for f in brief['background_facts']])
                        self.assertEqual(setup['session_guide'], brief['session_guide'])
                        self.assertEqual(brief['content_revision'],prepare_library(item['id'])['content_revision'])
                        if lang == 'ko':
                            self.assertRegex(brief['educational_opportunity'], '[가-힣]')
            self.assertEqual(len(set(ids)), 100)
            editions.append(ids)
        self.assertEqual(*editions)

    def test_reading_content_is_verified_again_after_save(self):
        plan = prepare_library('AG001')
        plan['background_facts'][0]['text'] = 'Unsupported substitution'
        self.assertEqual(preparation_readings(plan),[])

    def test_representation_of_a_saved_reading_survives_a_later_edition(self):
        from src import session_library as library
        from src.plan_background import _published_readings
        import json
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            original = json.loads((library.ROOT/'phenomena.json').read_text(encoding='utf-8'))[:1]
            (root/'phenomena.json').write_text(json.dumps(original),encoding='utf-8')
            with patch.object(library,'ROOT',root), patch.object(library,'GENRES',library.GENRES[:1]):
                try:
                    library._editions.cache_clear()
                    saved = library.prepare_library('AG001')
                    revised = deepcopy(original)
                    revised[0]['en']['readings'][0][1] += ' The two viewing positions matter.'
                    folder = root/'editions'/'2'
                    folder.mkdir(parents=True)
                    (folder/'phenomena.json').write_text(json.dumps(revised),encoding='utf-8')
                    library._editions.cache_clear()
                    _published_readings.cache_clear()
                    current = library.prepare_library('AG001')
                    self.assertNotEqual(current['content_revision'],saved['content_revision'])
                    self.assertNotEqual(current['background_facts'][0]['id'],saved['background_facts'][0]['id'])
                    self.assertEqual(preparation_readings(current), current['background_facts'])
                    self.assertEqual(preparation_readings(saved), saved['background_facts'])
                finally:
                    library._editions.cache_clear()
                    _published_readings.cache_clear()

    def test_news_is_dated_and_leaves_the_recent_shelf_without_removing_the_session(self):
        news = shelf('en',today=date(2026,12,2))[-1]['items']
        self.assertEqual(sum(item['recent'] for item in news),5)
        archive = shelf('en',today=date(2027,1,15))[-1]['items']
        self.assertEqual([x['id'] for x in news],[x['id'] for x in archive])
        self.assertFalse(any(item['recent'] for item in archive))

    def test_selected_editions_survive_process_state_loss_and_start_with_the_same_material(self):
        try:
            from src.family.repository import Repository
            from src.family.service import FamilyService
        except ModuleNotFoundError as error:
            if error.name != 'sqlalchemy':
                raise
            self.skipTest('Install optional Family Context dependencies to check persistence.')
        with TemporaryDirectory() as tmp:
            url = 'sqlite:///' + (Path(tmp) / 'sessions.db').as_posix()
            for lang in ('en','ko'):
                family = 'test-shelf-' + lang
                child = 'sam-' + lang
                repo = Repository(url, initialize=True)
                service = FamilyService(repo, family)
                saved = []
                try:
                    service.onboard(dict(context_consent_active=True, parent_name='Alex',child_name='Sam',child_id=child))
                    for group in shelf(lang):
                        for item in group['items']:
                            row = service.plans.save(dict(child_id=child,starter={'id':item['id']}))['plan']
                            saved.append((item['id'],row['id'],row['plan_id'],row['version']))
                finally:
                    service.close()
                    repo.close()
                repo = Repository(url, initialize=True)
                service = FamilyService(repo, family)
                try:
                    for starter, key, plan_id, version in saved:
                        with self.subTest(id=starter):
                            expected = prepare_library(starter)
                            reopened = service.plans.open(dict(child_id=child,plan_id=plan_id,version=version))['plan']['brief']
                            session = service.rehearsal.begin_context(dict(child_id=child,adult_script_consent=True,
                                    input_kind='SYNTHETIC_TEXT',starter={'id':key}))
                            for field in ('content_revision','inquiry_routes','background_facts','educational_opportunity',
                                          'session_guide','parent_briefing','opening'):
                                self.assertEqual(reopened[field],expected[field])
                                self.assertEqual(session['session_brief'][field],expected[field])
                            service.rehearsal.control(session['session_id'],'end')
                finally:
                    service.close()
                    repo.close()

    def test_two_intentions_do_not_turn_a_complaint_into_family_evidence(self):
        for suffix in ('','-ko'):
            fair, listen = (prepare_library('AG053'+key+suffix) for key in ('','-listen'))
            self.assertEqual(fair['alternate_intent']['id'],listen['starter_id'])
            self.assertEqual(listen['alternate_intent']['id'],fair['starter_id'])
            self.assertEqual(fair['library_id'],listen['library_id'])
            self.assertNotEqual(fair['content_revision'],listen['content_revision'])
            self.assertNotEqual(fair['educational_opportunity'],listen['educational_opportunity'])
            self.assertGreaterEqual(len(fair['background_facts']),2)
            self.assertEqual(preparation_readings(listen,'ko' if suffix else 'en'), [])
            self.assertNotIn('child_context',listen)
        with self.assertRaises(ValueError):
            prepare_library('AG037-listen')

    def test_full_plan_edit_keeps_only_the_requested_readings(self):
        class EditingProvider:
            mode = 'REAL_LLM'
            def request(self, packet, **_):
                chosen = self.old['inquiry_routes']
                return {'candidates':[dict(title='Replaced title', opening='Can both clocks be right?',
                    educational_opportunity='Hear a story', topics=[], session_guide=deepcopy(self.old['session_guide']),
                    inquiry_routes=[{k:v for k,v in route.items() if k!='id'} for route in chosen],
                    edit_scope=self.scope, reading_ids=self.ids)]}
        provider = EditingProvider()
        workshop = SessionWorkshop(provider)
        before = provider.old = prepare_library('AG037')
        previous = dict(id='AG037', **before)
        def edit(request_id):
            return workshop.generate(dict(prompt='Edit the plan',request_id=request_id), previous_invitation=previous,
                                     targeted_edit=True,require_guide=True)['candidates'][0]['brief']
        provider.scope, provider.ids = 'OPENING_ONLY', []
        short = edit('short-opening')
        for field in ('title','background_facts','session_guide','parent_briefing'):
            self.assertEqual(short[field],before[field])
        self.assertEqual(short['inquiry_routes'][0]['opening'],short['opening'])
        self.assertEqual(short['inquiry_routes'][0]['next'],before['inquiry_routes'][0]['next'])
        self.assertEqual(short['inquiry_routes'][1],before['inquiry_routes'][1])
        self.assertNotEqual(short['opening'],before['opening'])
        provider.scope = 'PLAN'
        self.assertEqual(edit('new-goal')['background_facts'],[])
        provider.ids = ['invented-reading']
        with self.assertRaises(ValueError):
            edit('unpublished-reading')
