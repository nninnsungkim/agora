import unittest
from unittest.mock import patch

from src.news_feeds import FEEDS, _parse_feed, fetch_stories


class NewsFeedTests(unittest.TestCase):
    def test_official_story_preserves_publication_day_and_sanitizes_feed_html(self):
        data = b"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>First images &amp; measurements</title>
            <link>https://science.nasa.gov/story/?utm_source=rss#anchor</link>
            <pubDate>Tue, 17 Nov 2026 23:59:00 -0500</pubDate>
            <description><![CDATA[
              <p>A telescope published a <em>picture</em>.</p>
              <script>hidden content</script><style>hidden style</style>
              <p>Keep this part.</p>
            ]]></description>
          </item>
          <item><title>External story</title>
            <link>https://example.com/status/</link>
            <pubDate>Tue, 17 Nov 2026 00:01:00 +0000</pubDate></item>
          <item><title>Undated story</title><link>https://www.nasa.gov/undated/</link></item>
          <item><title>Insecure story</title>
            <link>http://www.nasa.gov/story</link><pubDate>Tue, 17 Nov 2026 00:01:00 +0000</pubDate></item>
          <item><title>Redirect-looking userinfo</title>
            <link>https://www.nasa.gov@example.com/fake</link><pubDate>Tue, 17 Nov 2026 00:01:00 +0000</pubDate></item>
          <item><title>Malformed link</title>
            <link>https://[broken/abc</link><pubDate>Tue, 17 Nov 2026 00:01:00 +0000</pubDate></item>
        </channel></rss>"""
        self.assertEqual(_parse_feed(data, *FEEDS[0]), [dict(
            title='First images & measurements', publisher='NASA',
            url='https://science.nasa.gov/story/', published_on='2026-11-17',
            summary='A telescope published a picture. Keep this part.',
        )])

    def test_malformed_or_unexpected_document_does_not_look_like_an_empty_feed(self):
        for data in (b'<html></html>', b'<rss><channel>',
                     b'<!DOCTYPE rss><rss><channel /></rss>'):
            with self.subTest(data=data), self.assertRaises(ValueError):
                _parse_feed(data, *FEEDS[0])
        self.assertEqual(_parse_feed(b'<rss><channel /></rss>', *FEEDS[0]), [])

    @patch('src.news_feeds._fetch_feed')
    def test_partial_outages_preserve_stories_and_total_outage_is_detectable(self, fetch):
        def load(publisher, *_):
            if publisher != 'NOAA':
                raise OSError('DNS failure')
            return [{'url': 'https://www.noaa.gov/release', 'published_on': '2026-11-17'}]

        fetch.side_effect = load
        self.assertEqual(len(fetch_stories()), 1)
        fetch.side_effect = OSError('DNS failure')
        with self.assertRaises(OSError):
            fetch_stories()
