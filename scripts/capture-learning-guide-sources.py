"""Capture provenance from the explicitly listed guide sources. No family data."""

import argparse
from datetime import datetime, timezone
from functools import lru_cache
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser


GUIDE_DIR = Path(__file__).resolve().parents[1] / 'content' / 'learning_guides'
BOT = 'LittleAgoraSourceAudit'
HOSTS = {'docsteach.org', 'www.loc.gov', 'www.read.gov', 'im.kendallhunt.com', 'illustrativemathematics.org',
         'www.usgs.gov', 'www.grc.nasa.gov', 'creativecommons.org'}
MAX_BYTES = 2_000_000


def origin(url):
    parts = urlsplit(url)
    if parts.scheme != 'https' or parts.netloc not in HOSTS:
        raise ValueError('Only approved public HTTPS sources can be captured.')
    return f'https://{parts.netloc}'


class CheckRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        if origin(newurl) != origin(request.full_url):
            raise ValueError('Cross-origin redirect requires review.')
        if not request.full_url.endswith('/robots.txt') and not robots(origin(newurl)).can_fetch(BOT, newurl):
            raise ValueError('Redirect disallowed by robots.txt.')
        return super().redirect_request(request, fp, code, msg, headers, newurl)


OPENER = build_opener(CheckRedirect())


@lru_cache(maxsize=32)
def fetch(url, content_types):
    origin(url)
    with OPENER.open(Request(url, headers={'User-Agent': BOT}), timeout=12) as response:
        if response.headers.get_content_type() not in content_types:
            raise ValueError('Unexpected source content type.')
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError('Source exceeds the text capture limit.')
        charset = response.headers.get_content_charset() or 'utf-8'
        return raw, raw.decode(charset, errors='replace'), response.geturl()


@lru_cache(maxsize=8)
def robots(site):
    rules = RobotFileParser(site + '/robots.txt')
    try:
        _, body, _ = fetch(rules.url, ('text/plain',))
    except HTTPError as error:
        if error.code not in (404, 410):
            raise
        body = ''
    rules.parse(body.splitlines())
    return rules


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.skipped = None

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style', 'template') and self.skipped is None:
            self.skipped = tag

    def handle_endtag(self, tag):
        if tag == self.skipped:
            self.skipped = None

    def handle_data(self, data):
        if self.skipped is None:
            self.parts.append(data)


def normalized(text):
    return ' '.join(re.findall(r'\w+', text.casefold()))


@lru_cache(maxsize=24)
def page(url):
    if not robots(origin(url)).can_fetch(BOT, url):
        raise ValueError('Source disallowed by robots.txt.')
    raw, html, final_url = fetch(url, ('text/html', 'application/xhtml+xml'))
    parser = PageText()
    parser.feed(html)
    return normalized(' '.join(parser.parts)), sha256(raw).hexdigest(), final_url


def matched(text, markers):
    return all(f' {normalized(marker)} ' in f' {text} ' for marker in markers)


def capture(row, selectors):
    source = row['source']
    source_text, digest, fetched_url = page(source['url'])
    if not matched(source_text, selectors['markers']):
        raise ValueError('Source text markers changed.')
    rights_url, rights_digest = fetched_url, digest
    if not matched(source_text, selectors['rights_markers']):
        rights_text, rights_digest, rights_url = page(selectors.get('rights_evidence_url', source['rights_url']))
        if not matched(rights_text, selectors['rights_markers']):
            raise ValueError('Rights statement markers changed.')
    return dict(status='CAPTURED', fetched_url=fetched_url, sha256=digest,
                rights_evidence_url=rights_url, rights_sha256=rights_digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    rows = {}
    for collection in ('discussion', 'homeschool'):
        content = json.loads((GUIDE_DIR / f'{collection}.json').read_text(encoding='utf-8'))
        selectors = json.loads((GUIDE_DIR / f'{collection}_sources.json').read_text(encoding='utf-8'))
        if {row['id'] for row in content} != set(selectors):
            raise ValueError(f'Missing source selectors for {collection}.')
        for row in content:
            try:
                rows[row['id']] = capture(row, selectors[row['id']])
            except (OSError, ValueError) as error:
                rows[row['id']] = dict(status='UNVERIFIED', source_url=row['source']['url'],
                                       error=str(error))
    audit = dict(checked_at_utc=datetime.now(timezone.utc).isoformat(), records=rows)
    args.out.write_text(json.dumps(audit, indent=2) + '\n', encoding='utf-8')
    count = sum(row['status'] == 'CAPTURED' for row in rows.values())
    print(f'{count}/{len(rows)} pages matched both content and rights markers.')
    return 0 if count == len(rows) else 1


if __name__ == '__main__':
    raise SystemExit(main())
