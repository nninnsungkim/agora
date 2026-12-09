"""Open an actual review artifact in Edge and verify the visible flow and download."""
import json
from pathlib import Path
import sys

from playwright.sync_api import sync_playwright


def check(path):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='msedge', headless=True)
        desktop = browser.new_page(accept_downloads=True)
        errors = []
        desktop.on('pageerror', lambda error: errors.append(str(error)))
        desktop.goto(path.as_uri())
        assert desktop.locator('section').count() == 6
        assert desktop.locator('section article').count() == 12
        assert desktop.locator('section .turns li').first.is_visible()
        assert desktop.get_by_text('Fact source available:', exact=True).first.is_visible()
        assert desktop.locator('input:checked').count() == 0
        for link in desktop.locator('article a[href^="#"]').all():
            assert desktop.locator(f'[id="{link.get_attribute("href")[1:]}"]').count() == 1
        desktop.locator('[name="01_preference"][value="tie"]').check()
        desktop.locator('[name="01_timing"][value="wait"]').check()
        desktop.locator('[name="01_notes"]').fill('Browser fixture only')
        desktop.reload()
        assert desktop.locator('[name="01_preference"][value="tie"]').is_checked()
        with desktop.expect_download() as exported:
            desktop.get_by_role('button', name='Export my review').click()
        result = json.loads(exported.value.path().read_text(encoding='utf-8'))
        assert result['selections']['01']['preference'] == 'tie'
        assert result['selections']['01']['timing'] == 'wait'
        assert result['selections']['06']['preference'] is None
        assert 'labels' not in result and 'experimental' not in json.dumps(result)
        assert not errors
        mobile = browser.new_page(java_script_enabled=False, viewport={'width': 390, 'height': 844})
        mobile.goto(path.as_uri())
        assert mobile.get_by_role('heading', name='Which coach would you want in the room?').is_visible()
        assert mobile.locator('section article').first.is_visible()
        left, right = [card.bounding_box() for card in mobile.locator('#case-01 article').all()]
        assert left['x'] == right['x'] and left['y'] < right['y']
        browser.close()
    print('Review verified in Edge: six cases, twelve results, citations, saved ratings, JSON download, and no-JavaScript mobile layout.')


if __name__ == '__main__':
    check(Path(sys.argv[1]).resolve())
