from collections import Counter
from copy import deepcopy
from datetime import date
import unittest
from unittest.mock import patch
from urllib.parse import urlparse

from src import session_catalog as catalog
from src import session_library as library
from src.everyday_starters import prepare_everyday


class PublicCatalogTests(unittest.TestCase):
    def test_existing_editions_bind_to_one_work_and_the_exact_playable_plan(self):
        en, ko = (catalog.catalog_items(lang) for lang in ('en', 'ko'))
        self.assertEqual(len(en), 149)
        self.assertEqual(sum(row['catalog_id'].startswith('AG') for row in en), 100)
        self.assertEqual([r['catalog_id'] for r in en], [r['catalog_id'] for r in ko])
        self.assertEqual(len({r['id'] for r in en + ko}), len(en) * 2)
        for left, right in zip(en, ko):
            self.assertEqual(left['catalog_revision'], right['catalog_revision'])
            self.assertEqual(left['topic_tags'], right['topic_tags'])
            self.assertEqual(left['activity_tags'], right['activity_tags'])
            self.assertNotEqual(left['activity_label'], right['activity_label'])
            for edition in (left, right):
                with self.subTest(edition=edition['id']):
                    loader = library.prepare_library if edition['id'].startswith('AG') else prepare_everyday
                    brief = loader(edition['id'])
                    self.assertEqual(edition['content_revision'], brief['content_revision'])
                    self.assertEqual(edition['opening'], brief['opening'])
                    self.assertEqual(edition['title'], brief['title'])
                    self.assertEqual(catalog.catalog_identity(edition['id']),
                                     dict(catalog_id=left['catalog_id'], catalog_revision=left['catalog_revision']))

    def test_practice_matches_across_topics_and_preserves_reading_news_and_variants(self):
        rows = {r['id']: r for r in catalog.catalog_items('en', today=date(2026, 12, 2))}
        self.assertIn('games', rows['AG019']['topic_tags'])
        self.assertNotIn('games', rows['AG053']['topic_tags'])
        self.assertIn('compare', set(rows['AG019']['activity_tags']) & set(rows['AG053']['activity_tags']))
        self.assertEqual(catalog.catalog_identity('AG053-listen-ko'), catalog.catalog_identity('AG053'))
        self.assertFalse(catalog.catalog_identity('AG019-listen-ko'))
        self.assertEqual(rows['AG069']['reading_point'], library.prepare_library('AG069')['reading_point'])
        self.assertEqual(rows['AG093']['date'], '2026-11')
        self.assertFalse(rows['AG093']['recent'])
        self.assertEqual(rows['AG023']['source']['url'], prepare_everyday('EA239')['source']['url'])
        self.assertEqual(rows['AG023']['rights_basis'], prepare_everyday('EA239')['source']['rights_label'])
        self.assertNotEqual(rows['AG023']['catalog_id'], rows['EA239']['catalog_id'])
        self.assertTrue(all(s['use'] == 'reference_link' for s in rows['AG053']['references']))
        flat = [r for genre in catalog.catalog_shelf('en') for r in genre['items']]
        self.assertCountEqual([r['catalog_id'] for r in flat], rows.keys())

    def test_legacy_dispositions_and_sources_only_are_separate_from_private_selectors(self):
        audit = catalog.catalog_audit()
        self.assertEqual(Counter(r['status'] for r in audit.values()),
                         dict(published=149, held=35, archive=100))
        self.assertEqual(audit['LG102']['reason'], 'korean_adaptation_credit_pending')
        self.assertEqual(audit['EA103-ko']['reason'], 'missing_adaptation_credit')
        self.assertEqual(audit['LA001']['status'], 'archive')
        self.assertEqual(audit['EA237']['selectors'], ['EA237', 'EA237-ko'])
        self.assertEqual(len(prepare_everyday('EA237-ko')['parent_briefing']['choices']), 7)
        for selector in ('LA001', 'LG102','EA103-ko', 'SI_a', 'SP_a_1', None, [], 'AG000'):
            self.assertEqual(catalog.catalog_identity(selector), {})
        originals = catalog.catalog_external_sources()
        self.assertEqual(len(originals), 5)
        for source in originals:
            self.assertEqual((source['open_mode'], source['language']), ('external', 'en'))
            self.assertTrue(source['publisher'])
            self.assertEqual(urlparse(source['url']).scheme, 'https')
            self.assertNotIn('id', source)

    def test_changed_korean_edition_withholds_both_languages_until_paired_release(self):
        rows, history = library._editions()
        changed = deepcopy(rows)
        changed['053'][1]['ko']['opening'] += ' (edit)'
        catalog._index.cache_clear()
        self.addCleanup(catalog._index.cache_clear)
        with patch.object(library, '_editions', return_value=(changed, history)):
            for language in ('en', 'ko'):
                self.assertNotIn('AG053', [r['catalog_id'] for r in catalog.catalog_items(language)])
            self.assertEqual(catalog.catalog_identity('AG053-listen'), {})
            self.assertEqual(catalog.catalog_audit()['AG053']['reason'], 'edition_changed_or_unavailable')
            self.assertTrue(catalog.catalog_identity('AG054'))

    def test_one_request_cannot_mutate_another_language_or_familys_public_metadata(self):
        original = catalog.catalog_items('en')[0]
        original['topic_tags'].append('private')
        original['references'][0]['publisher'] = 'private'
        for language in ('en', 'ko'):
            next_request = catalog.catalog_items(language)[0]
            self.assertNotIn('private', next_request['topic_tags'])
            self.assertNotEqual(next_request['references'][0]['publisher'], 'private')


if __name__ == '__main__':
    unittest.main()
