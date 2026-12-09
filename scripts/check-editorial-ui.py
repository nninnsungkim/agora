"""Check a narrow Korean planning, live delivery, and review path in Windows Edge."""
import argparse
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright


FIXTURE = runpy.run_path(str(Path(__file__).with_name('check-korean-pilot-ui.py')))


def capture(page, directory, name):
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'), name
    page.screenshot(path=str(directory / (name + '.png')))


def check(output):
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        with FIXTURE['family_window'](pw, Path(directory) / 'family.db', width=480) as (page, _, _, configs):
            page.locator('#family-language').select_option('ko')
            FIXTURE['finish_onboarding'](page, '도윤', '유나')
            choice = page.locator('.agora-feed-rows .agora-review-link').first
            expect(choice).to_be_visible()
            capture(page, output, 'home')
            choice.click()
            expect(page.locator('#plan-title')).to_be_visible()
            capture(page, output, 'plan')
            page.get_by_role('button', name='함께 시작', exact=True).click()
            page.locator('#recording-assent').check()
            page.locator('#recording-coach').check()
            FIXTURE['open_details'](page.locator('#recording-extras'))
            page.locator('#recording-review').check()
            page.locator('#start-recording').click()
            expect(page.locator('#turns')).to_contain_text(FIXTURE['CHILD'], timeout=20_000)
            card = page.get_by_text(FIXTURE['CARD'], exact=True)
            expect(card).to_be_visible(timeout=22_000)
            assert configs[-1]['language_hints'] == ['ko']
            card.scroll_into_view_if_needed()
            capture(page, output, 'live')
            page.locator('#end').click()
            review = page.locator('#session-review-content')
            expect(review).to_contain_text(FIXTURE['REVIEW'], timeout=16_000)
            capture(page, output, 'review')
    print('PASS Korean recommendations, plan, fixture speech and coaching, parent End and review at 480px.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    check(parser.parse_args().output)
