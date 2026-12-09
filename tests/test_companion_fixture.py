"""Fictional companion history, source lineage and persistence checks."""
import importlib.util
import unittest

if importlib.util.find_spec('sqlalchemy') is None:
    raise unittest.SkipTest('Optional family dependencies absent.')

from src.family.companion_fixture import (MAP_EVIDENCE, MAP_OPENING, PILOT_CHILD, PILOT_FAMILY,
                                         seed_companion_fixture)
from src.family.repository import Repository
from src.family.service import FamilyService


class CompanionFixtureTests(unittest.TestCase):
    def setUp(self):
        self.repo = Repository('sqlite:///:memory:', initialize=True)
        self.service = FamilyService(self.repo, PILOT_FAMILY)
        self.addCleanup(self.repo.close)
        self.addCleanup(self.service.close)

    def test_seed_compiles_child_evidence_into_one_open_starting_point(self):
        self.assertEqual(seed_companion_fixture(self.service), dict(child_id=PILOT_CHILD, seeded=True))
        library = self.service.library()
        sources = library['sources']
        self.assertEqual(len({source['session_id'] for source in sources if source['session_id']}), 6)
        self.assertEqual(len({source['occurred_at'][:10] for source in sources}), 6)
        self.assertTrue(any(source['kind'] == 'PARENT_NOTE' for source in sources))
        self.assertEqual(library['compiler_mode'], 'AUTHORED_FIXTURE_NOT_AI')
        inquiry = self.service.projects.overview(PILOT_CHILD)['suggestion']
        self.assertEqual(inquiry['evidence'][0]['text'], MAP_EVIDENCE)
        starters = self.service.recommend_starters(PILOT_CHILD)['items']
        self.assertEqual(starters[0]['opening'], MAP_OPENING)
        self.assertEqual(sum(item['kind'] == 'continuation' for item in starters), 1)
        self.assertEqual(seed_companion_fixture(self.service), dict(child_id=PILOT_CHILD, seeded=False))
        self.assertEqual(self.service.library()['version'], library['version'])

    def test_correction_and_revocation_are_not_undone_on_restart(self):
        seed_companion_fixture(self.service)
        source = next(source for source in self.service.library()['sources'] if source['text'] == MAP_EVIDENCE)
        self.service.note(dict(record_id=source['id'], revision=source['revision'], text='I meant the bus map.'))
        seed_companion_fixture(self.service)
        self.assertEqual(self.repo.source(PILOT_FAMILY, source['id'])['text'], 'I meant the bus map.')
        self.assertIsNone(self.service.projects.overview(PILOT_CHILD)['suggestion'])
        self.service.onboard(dict(context_consent_active=False))
        self.assertEqual(seed_companion_fixture(self.service), dict(child_id=None, seeded=False))
        self.assertFalse(self.service.library()['consent'])

    def test_regular_family_cannot_be_seeded(self):
        regular = FamilyService(self.repo, 'normal-family')
        self.addCleanup(regular.close)
        with self.assertRaisesRegex(ValueError, 'isolated companion pilot'):
            seed_companion_fixture(regular)
        self.assertEqual(self.repo.status('normal-family')['version'], 0)
