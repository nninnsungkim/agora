"""Measure the Windows app's bilingual pilot screens in real Edge. No provider calls."""
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import runpy

from playwright.sync_api import expect, sync_playwright
from tests.ui_onboarding import finish_onboarding, open_details

family_window = runpy.run_path(str(Path(__file__).with_name('check-korean-pilot-ui.py')))['family_window']
SIZES = [(360,740), (600,800), (768,720), (1024,660), (1440,900)]
LONG_NAME = 'MicropachycephalosaurusHongtuyanensisMuseumCollection'
GEOMETRY = """() => {
    const view = document.documentElement.clientWidth;
    const problems = [];
    function visit(root) {
        for (const el of root.querySelectorAll('*')) {
            if (el.shadowRoot) visit(el.shadowRoot);
            const r = el.getBoundingClientRect(), style = getComputedStyle(el);
            if (!el.checkVisibility() || r.width < 2 || r.height < 2 || style.position === 'absolute') continue;
            const label = el.id || el.classList[0] || el.localName;
            // Astryx translates a full-width fill inside a track that clips it.
            const track = el.matches('.astryx-progress-bar-fill') && el.closest('.astryx-progress-bar-track');
            const fillClipped = track && getComputedStyle(track).overflowX === 'hidden';
            if (!fillClipped && (r.right > view + 2 || r.left < -2)) problems.push(label + ' extends outside the window');
            if (el.matches('button,summary,p,a,h1,h2,h3,label,li,strong,blockquote,.lc-chat,.lc-guidance,.lc-flow')
                && el.clientWidth && el.scrollWidth > el.clientWidth + 2)
                problems.push(label + ' overflows by ' + (el.scrollWidth - el.clientWidth) + 'px');
            if (el.matches('button,h1,h2,h3') && style.overflowY !== 'visible'
                && el.clientHeight && el.scrollHeight > el.clientHeight + 2)
                problems.push(label + ' exceeds its height by ' + (el.scrollHeight - el.clientHeight) + 'px');
            if (el.matches('button span') && el.textContent.trim() && style.overflowX === 'hidden'
                && el.clientWidth && el.scrollWidth > el.clientWidth + 2)
                problems.push(label + ' button text is cut off: ' + el.textContent.trim().slice(0, 80));
        }
    }
    visit(document);
    return {pageOverflow:document.documentElement.scrollWidth - view, problems:[...new Set(problems)]};
}"""


def inspect(page, lang, stage, results, screenshots):
    for width, height in SIZES:
        page.set_viewport_size({'width':width, 'height':height})
        # Scroll after resizing so an earlier horizontal overflow cannot conceal the next one.
        page.evaluate("window.scrollTo(0, 0)")
        result = page.evaluate(GEOMETRY)
        if stage == 'history' and page.locator('#detail').is_hidden():
            columns = page.locator('#history .columns')
            occupied = columns.locator(':scope > :first-child').bounding_box()
            if occupied['width'] < columns.bounding_box()['width'] - 2:
                result['problems'].append('Empty detail pane reserves a column')
        results.append(dict(language=lang, stage=stage, width=width, height=height, **result))
        if screenshots and width in (360, 1440):
            if stage == 'long-saved-title':
                page.locator('.agora-saved-plans button').last.scroll_into_view_if_needed()
            page.screenshot(path=str(screenshots / f'{lang}-{stage}-{width}.png'))


def exercise(pw, db, lang, results, screenshots):
    with family_window(pw, db) as (page, family, provider, _configs):
        if lang=='ko':
            page.locator('#family-language').select_option(lang)
        expect(page.locator('#onboarding-step-title')).to_be_visible()
        expect(page.locator('html')).to_have_attribute('lang',lang)
        inspect(page, lang, 'setup', results, screenshots)
        finish_onboarding(page, 'Robin' if lang=='en' else '서현', 'Cameron' if lang=='en' else '지수')
        choices = page.locator('.agora-review-link')
        expect(choices).to_have_count(3)
        offered = family.companion.inbox({})
        rows = next(message['choices'] for message in offered['messages']
                    if message['id'] == offered['recommendation_id'])
        assert len({choice['feed_lane'] for choice in rows}) == 1
        expect(page.locator('.agora-card-surface')).to_have_count(0)
        expect(page.locator('.agora-session-type')).to_have_text([row['session_type'] for row in rows])
        inspect(page, lang, 'recommendations', results, screenshots)
        page.locator('[data-view="history"]').click()
        expect(page.locator('#history')).to_be_visible()
        inspect(page,lang,'history',results,screenshots)
        page.locator('[data-view="note"]').click()
        expect(page.locator('#note')).to_be_visible()
        inspect(page,lang,'note',results,screenshots)
        # Hold the background feed refresh while the parent opens a visible plan.
        pending = []
        inbox_url = '**/companion/inbox'
        page.route(inbox_url, lambda route: pending.append(route))
        with page.expect_request(inbox_url):
            page.locator('[data-view="companion"]').click()
        expected_title = page.locator('.agora-session strong').nth(1).inner_text()
        choices.nth(1).click()
        expect(page.locator('#plan-title')).to_have_text(expected_title)
        assert pending
        with page.expect_response(inbox_url):
            for route in pending:
                route.continue_()
        page.unroute(inbox_url)
        expect(page.locator('#plan-title')).to_have_text(expected_title)
        inspect(page, lang, 'plan', results, screenshots)
        page.get_by_role('button',name='함께 시작' if lang=='ko' else 'Start together',exact=True).click()
        expect(page.locator('#plan-title:visible, #companion-recording-title:visible')).to_be_visible()
        inspect(page, lang, 'microphone', results, screenshots)
        if lang=='en':
            # These authored English responses exercise the same UI and production checks.
            from tests.test_soniox_coaching import FixtureProvider
            english = FixtureProvider()
            def request(packet, *, task, **options):
                if task=='SESSION_REVIEW':
                    turn = next(t for t in packet['transcript'] if t['usable_evidence'])
                    return dict(state_version=packet['state_version'], keep_doing=None, try_next_time=None,
                                revisit=dict(message='What might change if the order were reversed?',
                                             evidence_turn_ids=[turn['turn_id']]))
                if task=='COACHING':
                    row = (english.request(packet, task=task, **options)
                           if 'guidance_stack' in packet else english.reason(packet))
                    if 'prepared_investigation_id' in options['output_schema']['properties']:
                        row['prepared_investigation_id'] = None
                    return row
                return english.request(packet, task=task, **options)
            provider.request = request
            provider.reason = english.reason
        page.locator('#recording-assent').check()
        page.locator('#recording-coach').check()
        open_details(page.locator('#recording-extras'))
        page.locator('#recording-review').check()
        page.locator('#start-recording').click()
        expect(page.locator('#coaching .talking-point-lead').first).to_be_visible(timeout=25000)
        inspect(page, lang, 'live', results, screenshots)
        page.locator('#end').click()
        review = page.locator('#session-review-content')
        expect(review.locator('summary').first).to_be_visible(timeout=15000)
        review.locator('summary').first.click()
        inspect(page, lang, 'review', results, screenshots)
        page.locator('#close-session-review').click()
        expect(choices.first).to_be_visible()
        child = family.companion.child_id
        topic = f'Who gets to name {LONG_NAME}?' if lang=='en' else f'{LONG_NAME}에 누가 이름을 붙일까?'
        choice = family.rehearsal.session_starters.use_topic({'prompt':topic}, child_id=child, language=lang)
        family.plans.save(dict(child_id=child,starter={'id':choice['item']['id']}))
        page.reload()
        saved = page.locator('.agora-saved-plans button').filter(has_text=topic)
        expect(saved).to_be_visible()
        inspect(page, lang, 'long-saved-title', results, screenshots)
        saved.click()
        expect(page.locator('#plan-title')).to_have_text(topic)
        inspect(page, lang, 'long-plan-title', results, screenshots)
        family.guided_pilot = False
        page.get_by_role('button',name='함께 시작' if lang=='ko' else 'Start together',exact=True).click()
        expect(page.locator('#recording-assent:visible, #enable-recording-features:visible').first).to_be_visible()
        if page.locator('#choose-recording-settings').is_visible():
            page.locator('#enable-recording-features').click()
        page.locator('#recording-assent').check()
        if page.locator('#recording-coach').is_visible():
            page.locator('#recording-coach').check()
        page.locator('#start-recording').click()
        expect(page.locator('#coaching .talking-point-lead').first).to_be_visible(timeout=25000)
        optional_chat = page.locator('.lc-optional-chat')
        if optional_chat.count():
            open_details(optional_chat)
        expect(page.locator('.lc-chat')).to_be_visible(timeout=15000)
        inspect(page,lang,'live-chat',results,screenshots)
        page.locator('#end').click()


def run(output, screenshots=False):
    output.mkdir(parents=True, exist_ok=True)
    results=[]
    with TemporaryDirectory() as folder, sync_playwright() as pw:
        for lang in ('en','ko'):
            exercise(pw, Path(folder)/(lang+'.db'), lang, results, output if screenshots else None)
    (output/'geometry.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    failures = [r for r in results if r['pageOverflow']>2 or r['problems']]
    for row in failures: print(row)
    print(f'{len(results)-len(failures)} of {len(results)} viewport checks passed.')
    if failures:
        raise SystemExit(1)


if __name__=='__main__':
    parser=ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--screenshots', action='store_true')
    args=parser.parse_args()
    run(args.output,args.screenshots)
