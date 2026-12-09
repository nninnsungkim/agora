"""Check date, relevance, and selection with fictionalized feed inputs."""

from datetime import date, timedelta
import unittest
from unittest.mock import Mock

from src.session_starters import SessionWorkshop
from src.timely_sessions import FAILURE_RETRY_SECONDS, TimelySessions


TODAY = date(2026, 11, 17)
ROMAN = dict(title='NASA Invites Media, Public to View Roman Telescope’s First Images',
             publisher='NASA', url='https://www.nasa.gov/news-release/example-roman/',
             published_on=TODAY.isoformat(), summary='')
FISH = dict(title='How Will El Niño Affect Your Local Fisheries?', publisher='NOAA',
            url='https://www.fisheries.noaa.gov/feature-story/example-fisheries',
            published_on=(TODAY - timedelta(days=4)).isoformat(), summary='')
MARS = dict(title='Perseverance Update: Rocks and Ancient Water', publisher='NASA',
            url='https://science.nasa.gov/blog/example-rocks/',
            published_on=(TODAY - timedelta(days=1)).isoformat(), summary='')


class TimelySessionsTests(unittest.TestCase):
    def desk(self, fetch):
        self.day = TODAY
        self.now = 0
        desk = TimelySessions(fetch=fetch, today=lambda: self.day, clock=lambda: self.now)
        self.addCleanup(desk.close)
        return desk

    def ready(self, desk, interests=()):
        desk.pending.result(timeout=2)
        return desk.recommend(set(interests))

    def test_rank_and_limit_once_per_day_and_ignore_stale_or_unsupported(self):
        stale = dict(ROMAN, published_on='2026-11-10', url='https://www.nasa.gov/stale/')
        future = dict(ROMAN, published_on='2026-11-18', url='https://www.nasa.gov/future/')
        unrelated = dict(ROMAN, title='Personnel Announcement', url='https://www.nasa.gov/personnel/')
        fetch = Mock(return_value=[FISH, future, stale, unrelated, MARS, ROMAN, ROMAN])
        desk = self.desk(fetch)
        self.assertEqual(desk.recommend(set()), {'timely': [], 'timely_status': 'REFRESHING'})
        items = self.ready(desk)['timely']
        self.assertEqual([item['source']['url'] for item in items], [ROMAN['url'], MARS['url']])
        self.assertEqual([item['kind'] for item in items], ['conundrum', 'discussion'])
        animals = desk.recommend({'animals'})['timely']
        self.assertEqual([item['source']['url'] for item in animals], [FISH['url']])
        self.assertEqual(desk.recommend({'teams'}), {'timely': [], 'timely_status': 'EMPTY'})
        fetch.assert_called_once_with()

    def test_stable_choice_is_preserved_until_expiry_without_mutating_saved_brief(self):
        fetch = Mock(side_effect=[[FISH], []])
        desk = self.desk(fetch)
        workshop = SessionWorkshop(timely_sessions=desk)
        desk.recommend({'animals'})
        item, = self.ready(desk, ['animals'])['timely']
        self.assertEqual(item, desk.recommend({'animals'})['timely'][0])
        selection = {'id': item['id']}
        brief = workshop.prepare(selection)
        self.assertEqual(brief['opening'], item['opening'])
        self.assertEqual(brief['source'], item['source'])
        self.assertTrue(brief['session_guide']['wrap_up'])
        with self.assertRaises(ValueError):
            workshop.prepare({**selection, 'opening': 'untrusted'})
        self.day = TODAY + timedelta(days=1)
        desk.recommend({'animals'})
        self.assertEqual(self.ready(desk, ['animals'])['timely'], [])
        self.assertEqual(workshop.prepare(selection), brief)
        self.day = TODAY + timedelta(days=3)
        with self.assertRaises(ValueError):
            workshop.prepare(selection)

    def test_two_data_headlines_offer_one_sampling_activity(self):
        birds = dict(FISH, title='Bird survey along the coast', published_on=TODAY.isoformat())
        glaciers = dict(ROMAN, title='Survey of glaciers', published_on=TODAY.isoformat())
        desk = self.desk(lambda: [birds, glaciers])
        desk.recommend(set())
        desk.pending.result(timeout=2)
        feed = desk.recommend(set(), include_discovery=True)
        self.assertEqual(1, len(feed['timely']))
        self.assertEqual(2, len(feed['discovery']))

    def test_us_pilot_prefers_domestic_sources_but_keeps_a_better_interest_match(self):
        chess = dict(title='Budapest Total Chess World Championship Tour Pilot: Fast Classic groups',
                     url='https://www.fide.com/budapest/', publisher='FIDE',
                     published_on=TODAY.isoformat(), summary='')
        desk = self.desk(lambda: [chess, FISH])
        desk.recommend(set())
        desk.pending.result(timeout=2)
        feed = desk.recommend(set(), include_discovery=True)
        self.assertEqual([r['source']['publisher'] for r in feed['timely']], ['NOAA', 'FIDE'])
        self.assertEqual([r['source']['publisher'] for r in feed['discovery']], ['NOAA', 'FIDE'])
        matching = desk.recommend({'games', 'teams', 'nature'})['timely']
        self.assertEqual([r['source']['publisher'] for r in matching], ['FIDE', 'NOAA'])

    def test_failed_public_feed_has_cooldown_and_can_recover(self):
        fetch = Mock(side_effect=[OSError('offline'), [ROMAN]])
        desk = self.desk(fetch)
        desk.recommend(set())
        with self.assertRaises(OSError):
            desk.pending.result(timeout=2)
        self.assertEqual(desk.recommend(set()), {'timely': [], 'timely_status': 'UNAVAILABLE'})
        desk.recommend(set())
        fetch.assert_called_once()
        self.now = FAILURE_RETRY_SECONDS
        self.assertEqual(desk.recommend(set())['timely_status'], 'REFRESHING')
        self.assertEqual(self.ready(desk)['timely'][0]['source']['url'], ROMAN['url'])
