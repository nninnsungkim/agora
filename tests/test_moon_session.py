"""The authored family session follows the normal catalog and coaching contracts."""
from copy import deepcopy
import unittest

from src.everyday_starters import everyday_catalog
from src.live_coach_context import session_plan
from src.plan_background import preparation_readings
from src.session_preparation import _input
from src.session_starters import SessionWorkshop


class MoonSessionTests(unittest.TestCase):
    def test_everyday_selection_preserves_each_locale_and_its_authored_routes(self):
        for language, starter_id in [('en', 'EA013'), ('ko', 'EA013-ko')]:
            with self.subTest(language=language):
                item, = [row for row in everyday_catalog(language) if row['id'] == starter_id]
                workshop = SessionWorkshop()
                brief = workshop.prepare({'id': starter_id})
                self.assertEqual((item['title'], item['opening']), (brief['title'], brief['opening']))
                self.assertEqual(brief.get('language', 'en'), language)
                self.assertEqual(brief['parent_briefing']['format'], 'one_page')
                self.assertEqual(len(brief['parent_briefing']['responses']), 3)
                self.assertEqual(brief['session_guide']['materials'], [])
                self.assertEqual([row['kind'] for row in brief['inquiry_routes']], ['QUESTION', 'ACTION'])
                self.assertTrue(all(row['when'] and row['skip_when'] for row in brief['inquiry_routes']))
                live_reference = session_plan(brief)
                self.assertEqual(live_reference['finish'], brief['session_guide']['wrap_up'])
                self.assertEqual(live_reference['clue'], brief['inquiry_routes'][0]['next'])
                self.assertEqual(workshop.attempts, 0)

    def test_preparation_receives_authored_sources_and_rejects_a_modified_reading(self):
        for language, starter_id in [('en', 'EA013'), ('ko', 'EA013-ko')]:
            with self.subTest(language=language):
                brief = SessionWorkshop().prepare({'id': starter_id})
                facts = brief['background_facts']
                self.assertEqual([r['id'] for r in facts], ['thumb-parallax', 'moon-follow-view', 'moon-follow-distance'])
                self.assertEqual(preparation_readings(brief, language), facts)
                setup = _input(brief, [])['session_brief']
                self.assertEqual([row['text'] for row in setup['readings']], [row['text'] for row in facts])
                tampered = deepcopy(brief)
                tampered['background_facts'][0]['text'] = 'a different explanation'
                self.assertEqual(preparation_readings(tampered, language), facts[1:])
