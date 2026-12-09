import unittest

from src.conundrums import INTERESTS
from src.news_activities import make_activity


class NewsActivityTests(unittest.TestCase):
    def test_unseen_survey_opens_a_hypothetical_investigation(self):
        article = dict(title='New survey of neighborhood tree cover', publisher='NOAA',
                       url='https://www.noaa.gov/example-tree-survey', summary='')
        result = make_activity(article)
        self.assertIn(article['title'], result['fact'])
        self.assertIn('Imagine', result['opening'])
        self.assertTrue(result['session_guide']['wrap_up'])
        for title in ('New data privacy policy', 'Registration for our survey webinar'):
            self.assertIsNone(make_activity(dict(article, title=title)))

    def test_official_stories_make_distinct_complete_activities(self):
        stories = (
            ('https://www.nasa.gov/news-release/nasa-invites-media-public-to-join-voyager-1-one-light-day-activities/',
             'NASA Invites Media, Public to Join Voyager 1 One-Light Day Activities', '',
             'space', 'Two Days to Hear Back'),
            ('https://www.nasa.gov/news-release/nasa-invites-media-public-to-view-roman-telescopes-first-images/',
             'NASA Invites Media, Public to View Roman Telescope’s First Images', '',
             'space', 'The Telescope Has One Turn Left'),
            ('https://science.nasa.gov/blog/perseverance-update-the-ghostly-rocks-of-idubi-bright-remnants-of-aqueous-systems-from-long-ago/',
             'Perseverance Update: The Ghostly Rocks of Idubi — Bright Remnants of Aqueous Systems from Long Ago', '',
             'space', 'The Rock That Might Remember Rain'),
            ('https://www.fisheries.noaa.gov/feature-story/how-will-el-nino-affect-your-local-fisheries',
             'How Will El Niño Affect Your Local Fisheries?', '', 'animals', 'Did the Fish Move, or Did We Just Find It?'),
            ('https://www.fide.com/firouzja-caruana-giri-and-vachier-lagrave-win-groups-in-budapest/',
             'Firouzja, Caruana, Giri and Vachier-Lagrave win groups in Budapest',
             'The Fast Classic group stage of the Total Chess World Championship Tour Pilot.',
             'games', 'Who Wins When the Clock Changes?'),
        )
        for url, headline, summary, interest, expected in stories:
            with self.subTest(headline=headline):
                activity = make_activity(dict(url=url, title=headline, summary=summary))
                self.assertIsNotNone(activity)
                self.assertEqual(activity['title'], expected)
                self.assertIn(interest, activity['interests'])
                self.assertTrue(set(activity['interests']) <= INTERESTS.keys())
                self.assertIn(activity['kind'], {'discussion', 'conundrum'})
                self.assertTrue(activity['fact'] and activity['opening'])
                self.assertTrue(activity['session_guide']['explore'] and activity['session_guide']['wrap_up'])
                self.assertTrue(activity['prepared_investigations'][0]['skip_when'])

    def test_unrelated_and_unsupported_headlines_produce_no_activity(self):
        stories = (
            ('https://www.nasa.gov.example.org/news', 'Perseverance: Rocks Tell of Ancient Water'),
            ('https://www.nasa.gov/news/nasa-to-conduct-low-altitude-flights-over-texas-farmland/',
             'NASA to Conduct Low-Altitude Flights Over Texas Farmland'),
            ('https://www.nasa.gov/launches/', 'Voyager 1 Meets New Team'),
            ('https://www.noaa.gov/weather', 'El Niño Outlook and Temperatures'),
        )
        for url, title in stories:
            with self.subTest(title=title):
                self.assertIsNone(make_activity(dict(url=url, title=title, summary='')))
