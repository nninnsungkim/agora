"""Load a fixed set of official public RSS feeds without sending family data."""

from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.client import HTTPException
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree


FEEDS = (
    ('NASA', 'https://www.nasa.gov/feed/',
     frozenset({'www.nasa.gov', 'science.nasa.gov', 'blogs.nasa.gov'})),
    ('NOAA', 'https://www.noaa.gov/rss.xml',
     frozenset({'www.noaa.gov', 'www.fisheries.noaa.gov'})),
    ('FIDE', 'https://www.fide.com/feed/',
     frozenset({'www.fide.com'})),
)
MAX_FEED_BYTES = 750_000
MAX_ITEMS = 30
REQUEST_TIMEOUT_SECONDS = 4


def _allowed_url(url, hosts):
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if parsed.scheme != 'https' or parsed.netloc.lower() not in hosts:
        return None
    return parsed


class _OfficialRedirects(HTTPRedirectHandler):
    def __init__(self, host):
        self.hosts = {host}

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _allowed_url(newurl, self.hosts) is None:
            raise ValueError('The public news feed redirected outside its official host.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _VisibleText(HTMLParser):
    _hidden_tags = {'script', 'style', 'template'}
    _break_tags = {'br', 'div', 'figcaption', 'li', 'p', 'section', 'td', 'tr'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = []

    def handle_starttag(self, tag, attrs):
        if tag in self._hidden_tags:
            self.hidden.append(tag)
        elif not self.hidden and tag in self._break_tags:
            self.parts.append(' ')

    def handle_endtag(self, tag):
        if self.hidden and tag == self.hidden[-1]:
            self.hidden.pop()
        elif not self.hidden and tag in self._break_tags:
            self.parts.append(' ')

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _text(node, limit):
    if node is None:
        return ''
    reader = _VisibleText()
    try:
        if len(node):
            reader.feed(ElementTree.tostring(node, encoding='unicode'))
        else:
            reader.feed(node.text or '')
        reader.close()
    except AssertionError:
        return ''
    return ' '.join(''.join(reader.parts).split())[:limit].rstrip()


def _published_on(value):
    try:
        # Keep the source's publication day. This is distinct from the
        # date the article is about and from the date of the local refresh.
        return parsedate_to_datetime(value).date().isoformat()
    except (TypeError, ValueError, OverflowError):
        return None


def _parse_feed(raw, publisher, feed_url, article_hosts):
    if len(raw) > MAX_FEED_BYTES:
        raise ValueError('The public news feed exceeded its size limit.')
    text = raw.decode('utf-8-sig')
    lowered = text.lower()
    if '\x00' in text or '<!doctype' in lowered or '<!entity' in lowered:
        raise ValueError('Document types and entity definitions are unavailable in news feeds.')
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as error:
        raise ValueError('The public news feed returned malformed XML.') from error
    channel = root.find('channel')
    if root.tag != 'rss' or channel is None:
        raise ValueError('The public news feed did not return an RSS channel.')

    rows = []
    feed_path = urlsplit(feed_url).path
    for item in channel.findall('item')[:MAX_ITEMS]:
        title = _text(item.find('title'), 220)
        summary = _text(item.find('description'), 1_400)
        published_on = _published_on(item.findtext('pubDate'))
        link = _allowed_url((item.findtext('link') or '').strip(), article_hosts)
        if not title or not published_on or link is None or link.path in ('', '/', feed_path):
            continue
        url = urlunsplit(('https', link.netloc.lower(), link.path, '', ''))
        rows.append(dict(title=title, publisher=publisher, url=url,
                         published_on=published_on, summary=summary))
    return rows


def _fetch_feed(publisher, url, article_hosts):
    opener = build_opener(_OfficialRedirects(urlsplit(url).netloc))
    request = Request(url, headers={
        'User-Agent': 'LittleAgora/1.0 (public RSS reader)',
        'Accept': 'application/rss+xml, application/xml, text/xml',
    })
    try:
        with opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            raw = response.read(MAX_FEED_BYTES + 1)
    except HTTPException as error:
        raise OSError('The public news feed connection was interrupted.') from error
    return _parse_feed(raw, publisher, url, article_hosts)


def fetch_stories():
    """Return recent public stories or report that every source is unavailable."""
    batches = []
    with ThreadPoolExecutor(max_workers=len(FEEDS), thread_name_prefix='agora-feed') as pool:
        tasks = [pool.submit(_fetch_feed, *feed) for feed in FEEDS]
        for task in tasks:
            try:
                batches.append(task.result())
            except (OSError, ValueError):
                continue
    if not batches:
        raise OSError('Public news feeds are unavailable.')

    by_url = {}
    for batch in batches:
        for story in batch:
            current = by_url.get(story['url'])
            if not current or story['published_on'] > current['published_on']:
                by_url[story['url']] = story
    return sorted(by_url.values(), key=lambda row: row['published_on'], reverse=True)
