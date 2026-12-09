"""Local authored reading sessions use the current family's actual plan path."""
import unittest

from src.book_discussion import book_session
from src.ede.context import coaching_context
from src.family.companion import CompanionPilot
from src.family.repository import Repository
from src.family.service import FamilyService
from src.plan_background import preparation_readings
from src.session_starters import SessionWorkshop


class HomeBookTests(unittest.TestCase):
    def test_recognized_landmark_in_either_language(self):
        for language, line in (
            ('en', 'Charlotte’s Web — we just read the first words in the web.'),
            ('en', "Charlotte's Web, just read the part with some pig"),
            ('en', "Charlotte's Web — we just saw the first message"),
            ('ko', '샬롯의 거미줄, 거미줄에 처음 글씨가 나온 데까지 읽었어요.'),
            ('ko', "Charlotte's Web — the first words showed up in the web."),
        ):
            with self.subTest(line=line, language=language):
                candidate = SessionWorkshop().plan_book(line, child_id='reader', language=language)
                brief = candidate['brief']
                self.assertEqual(brief['origin'], 'HOME_BOOK')
                self.assertEqual(brief['parent_request'], line)
                self.assertEqual(brief['parent_briefing']['format'], 'one_page')
                self.assertEqual(len(brief['parent_briefing']['responses']), 3)
                self.assertEqual([entry['kind'] for entry in brief['inquiry_routes']], ['QUESTION', 'ACTION'])
                self.assertEqual(preparation_readings(brief, language), brief['background_facts'])
                self.assertEqual(brief['background_facts'][0]['id'], 'home-book-web')

    def test_other_reading_points_use_only_the_page_the_parent_supplied(self):
        for line in (
            "Charlotte's Web",
            "Charlotte’s Web — the first words of chapter one",
            "Charlotte's Web, before the words showed up in the web",
            "Charlotte's Web — haven't reached the first words in the web yet.",
            'Charlotte’s Web — we read the second message in the web',
            'Charlotte’s Web — the word Radiant appeared in the web',
            '샬롯의 거미줄, 거미줄에 두 번째 글씨가 나온 데까지 읽었어요.',
            '샬롯의 거미줄, 아직 거미줄에 글씨가 나오기 전이에요.',
            'The Lantern Island — the child drops a key on the dock',
            'A book about lunar phases — the first diagram',
            'Some Pig, the jacket illustration',
        ):
            with self.subTest(line=line):
                brief = SessionWorkshop().plan_book(line, child_id='reader')['brief']
                self.assertEqual(line, brief['parent_request'])
                self.assertNotIn('Wilbur', str(brief))
                self.assertEqual([r['id'] for r in preparation_readings(brief)], ['home-book-page'])

    def test_an_unknown_visual_and_unknown_prose_get_different_help(self):
        note = 'An unfamiliar atlas — the first map'
        visual = book_session(note)
        prose = book_session('An unfamiliar atlas — the unexpected knock on the door')
        self.assertEqual(prose['title'], visual['title'])
        self.assertNotEqual(prose['opening'], visual['opening'])
        self.assertNotEqual(prose['session_guide']['wrap_up'], visual['session_guide']['wrap_up'])
        self.assertIn('그림', book_session('어떤 곤충 책 — 나뭇잎을 닮은 벌레 사진', 'ko')['session_guide']['wrap_up'])

    def test_parent_input_cannot_supply_a_source(self):
        result = book_session('An unfamiliar atlas — the first map')
        self.assertEqual([r['id'] for r in result['background_facts']], ['home-book-page'])
        result['background_facts'][0]['text'] = 'New plot from an unverified website.'
        self.assertEqual(preparation_readings(dict(origin='HOME_BOOK', **result)), [])

    def test_companion_save_reopen_and_begin_exact_plan(self):
        repo = Repository('sqlite:///:memory:', initialize=True)
        self.addCleanup(repo.close)
        family = FamilyService(repo, 'home-book-family')
        self.addCleanup(family.close)
        family.onboard(dict(context_consent_active=True, child_name='Maya', child_id='reader'))
        family.companion = CompanionPilot(family, 'reader')
        note = 'Charlotte’s Web — the words first appear in the web.'
        payload = dict(intent='book', text=note, request_id='book-one-liner')
        choice = family.companion.reply(payload)['starting_choice']
        self.assertEqual(family.companion.reply(payload)['starting_choice'], choice)
        self.assertNotEqual(family.rehearsal.phase, 'live')
        selector = dict(id=choice['id'])
        with self.assertRaises(ValueError):
            family.rehearsal.prepare_starter(selector, child_id='another-reader')
        plan = family.plans.save(dict(child_id='reader', starter=selector))['plan']
        reopened = family.plans.open(dict(child_id='reader', plan_id=plan['plan_id'],
                                          version=plan['version']))['plan']
        started = family.rehearsal.begin_context(dict(child_id='reader', adult_script_consent=True,
            input_kind='SYNTHETIC_TEXT', starter=dict(id=reopened['id'])))
        coach = coaching_context(family.rehearsal.engine.state.snapshot(0))['session_brief']
        for field in ('saved_plan', 'opening', 'session_guide', 'inquiry_routes',
                      'background_facts', 'parent_briefing', 'parent_request'):
            self.assertEqual(coach[field], reopened['brief'][field])
            self.assertEqual(started['session_brief'][field], reopened['brief'][field])
        self.assertEqual(family.rehearsal.engine.state.turns, {})
