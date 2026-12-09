"""Check the live text conversation's End button in Edge without provider calls."""
from argparse import ArgumentParser
from importlib import import_module
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.local/web-python'))

from playwright.sync_api import expect, sync_playwright

launch = import_module('check-saved-plan-ui').launched
SETTINGS = {
    'en': ('Start together', 'End conversation'),
    'ko': ('함께 시작', '대화 끝내기'),
}


def inspect(page, lang, output):
    start_caption, end_caption = SETTINGS[lang]
    page.locator('#family-language').select_option(lang)
    expect(page.locator('html')).to_have_attribute('lang', lang)
    page.locator('.agora-review-link').first.click()
    page.get_by_role('button', name=start_caption, exact=True).click()
    expect(page.locator('#live')).to_be_visible()
    end = page.get_by_role('button', name=end_caption, exact=True)
    measurements = []
    for width, height in ((1280, 800), (360, 740)):
        page.set_viewport_size({'width': width, 'height': height})
        end.scroll_into_view_if_needed()
        expect(end).to_be_visible()
        geometry = end.evaluate(r"""button => {
            const style = getComputedStyle(button);
            const text = document.createRange();
            text.selectNodeContents(button);
            const box = button.getBoundingClientRect();
            const label = [...text.getClientRects()];
            const channel = value => value / 255 <= .04045
                ? value / 255 / 12.92 : ((value / 255 + .055) / 1.055) ** 2.4;
            const luminance = color => color.match(/\d+/g).slice(0, 3)
                .map(Number).map(channel).reduce((sum, value, index) =>
                    sum + value * [.2126, .7152, .0722][index], 0);
            const values = [style.color, style.backgroundColor].map(luminance).sort((a, b) => b - a);
            return {
                label: button.innerText,
                foreground: style.color,
                background: style.backgroundColor,
                contrast: (values[0] + .05) / (values[1] + .05),
                text_fits: label.length > 0 && label.every(rect => rect.width > 0 && rect.height > 0 &&
                    rect.left >= Math.max(0, box.left) && rect.right <= Math.min(innerWidth, box.right) &&
                    rect.top >= Math.max(0, box.top) && rect.bottom <= Math.min(innerHeight, box.bottom)),
            };
        }""")
        page.screenshot(path=output / f'{lang}-{width}.png')
        measurements.append(dict(language=lang, width=width, **geometry))
    with page.expect_response('**/control') as result:
        end.click()
    assert result.value.request.post_data_json['action'] == 'end'
    assert result.value.ok and result.value.json()['ended'] is True
    expect(page.locator('#live')).to_be_hidden()
    return measurements


def run(output):
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    with TemporaryDirectory() as folder, sync_playwright() as pw:
        for lang in SETTINGS:
            with launch((Path(folder) / f'{lang}.sqlite').as_posix(), True) as (base, key):
                browser = pw.chromium.launch(channel='msedge', headless=True)
                try:
                    page = browser.new_page(viewport={'width': 1280, 'height': 800})
                    page.set_default_timeout(10000)
                    page.goto(f'{base}/library?companion=1#local-key={key}')
                    rows.extend(inspect(page, lang, output))
                finally:
                    browser.close()
    (output / 'end-label.json').write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
    failures = [row for row in rows if not row['text_fits'] or row['contrast'] < 4.5]
    if failures:
        raise SystemExit('Unreadable end buttons: ' + json.dumps(failures, ensure_ascii=False))
    print(f'{len(rows)} Edge checks passed.')


if __name__ == '__main__':
    from multiprocessing import freeze_support

    freeze_support()
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    run(parser.parse_args().output)
