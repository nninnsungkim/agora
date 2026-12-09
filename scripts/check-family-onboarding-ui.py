"""Check first-run exploration in real Edge with offline voice/provider fixtures."""
import argparse
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
WINDOW = runpy.run_path(str(ROOT / 'scripts/check-korean-pilot-ui.py'))['family_window']


def walk(pw, path, output, language):
    korean = language == 'ko'
    with WINDOW(pw, path, width=390 if korean else 1440) as (page, family, provider, configs):
        requests = []
        page.on('request', lambda request: requests.append(request.url)
                if request.method == 'POST' else None)
        flow = page.locator('#onboarding-flow')
        title = flow.get_by_role('heading')
        expect(title).to_have_text('How old is your child?')
        flow.locator('button[name="onboarding-age"][value="9"]').press('Enter')
        expect(title).to_be_focused()
        if korean:
            page.locator('#family-language').select_option('ko')
            expect(title).to_have_text('아이는 요즘 뭘 좋아하나요?')
            flow.get_by_role('button', name='이전', exact=True).click()
            expect(title).to_have_text('아이 나이가 어떻게 되나요?')
            flow.locator('button[name="onboarding-age"][value="4"]').click()
        expect(title).to_have_text('아이는 요즘 뭘 좋아하나요?' if korean else 'What sounds fun to talk about?')
        assert not family.repo.status(family.family_id)['consent']
        assert not any(path.endswith('/family/setup') for path in requests)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        page.screenshot(path=str(output / (language+'-topic.png')))
        flow.locator('button[name="onboarding-interest"][value="'+('stories' if korean else 'space')+'"]').click()
        submit = flow.get_by_role('button', name='첫 질문 보기' if korean else 'See first questions')
        expect(submit).to_be_disabled()
        expect(flow.get_by_role('checkbox')).not_to_be_checked()
        flow.locator('.agora-onboarding-data summary').click()
        expect(flow.get_by_text('Agora', exact=False).last).to_be_visible()
        if not korean:
            flow.locator('.agora-onboarding-names summary').click()
            flow.locator('input[name="onboarding-child"]').fill('Robin')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        page.screenshot(path=str(output / (language+'-consent.png')))
        flow.get_by_role('checkbox').check()
        if not korean:
            page.route('**/family/setup', lambda route: route.abort())
            submit.click()
            expect(flow.get_by_role('alert')).to_have_text('Couldn’t finish setup. Try again.')
            expect(flow.get_by_role('checkbox')).to_be_checked()
            assert not family.repo.status(family.family_id)['consent']
            page.unroute('**/family/setup')
        with page.expect_response('**/family/setup') as setup:
            submit.click()
        assert setup.value.ok
        cards = page.locator('.agora-review-link')
        expect(cards).to_have_count(3)
        expect(cards.first.locator('.agora-chevron')).to_have_text('계획 보기' if korean else 'View plan')
        expect(page.locator('.brand')).to_have_text('Agora')
        expect(page.locator('.brand img')).to_have_js_property('complete', True)
        assert page.locator('.brand img').evaluate('node => node.naturalWidth') > 0
        assert page.locator('.agora-sessions').evaluate(
            "(list) => Boolean(list.compareDocumentPosition(document.querySelector('.agora-topic-host')) & Node.DOCUMENT_POSITION_FOLLOWING)")
        expect(page.locator('.agora-planning-settings')).not_to_have_attribute('open', '')
        expected = '비둘기가 널 설득할 수 있을까?' if korean else 'Seven space missions, money for three'
        expect(cards.first.locator('strong')).to_have_text(expected)
        assert family.repo.child_age(family.family_id, family.companion.child_id) == (4 if korean else 9)
        assert family.repo.listing(family.family_id)['sources'] == []
        page.screenshot(path=str(output / (language+'-first-questions.png')))
        page.reload()
        expect(cards.first.locator('strong')).to_have_text(expected)
        expect(flow).to_be_hidden()
        cards.first.click()
        expect(page.locator('#plan-title')).to_have_text(expected)
        expect(page.locator('.agora-plan-editor')).not_to_have_attribute('open','')
        opening = page.locator('#plan-opening').inner_text()
        start = page.get_by_role('button', name='함께 시작' if korean else 'Start together', exact=True)
        with page.expect_response('**/family/plans/save') as saved:
            start.click()
        stored = saved.value.json()['plan']
        expect(page.locator('.agora-plan-detail #recording-form')).to_be_visible()
        expect(page.locator('#plan-title')).to_have_text(expected)
        expect(page.locator('#plan-opening')).to_have_text(opening)
        briefing = page.locator('.agora-parent-briefing')
        briefing.locator('summary').click()
        if not korean:
            expect(briefing.locator('ol li')).to_have_count(7)
            sources = page.locator('.agora-plan-detail .agora-parent-background').get_by_role('link', name='NASA')
            expect(sources).to_have_count(3)
            assert all(urlparse(link.get_attribute('href')).hostname.endswith('.nasa.gov') for link in sources.all())
        expect(page.locator('#companion-recording-title')).to_be_hidden()
        expect(page.locator('#recording-assent')).not_to_be_checked()
        expect(page.locator('#first-recording-preview')).to_be_visible()
        expect(page.locator('#recording-review')).to_be_visible()
        expect(page.locator('#recording-review')).not_to_be_checked()
        assert family.rehearsal.engine is None and not provider.seen
        assert not any('/stream/start' in path or path.endswith('/start') for path in requests)
        page.screenshot(path=str(output / (language+'-inline-setup.png')), animations='disabled')
        page.get_by_role('button',name='계획으로 돌아가기' if korean else 'Back to the plan',exact=True).click()
        expect(page.locator('#recording-form')).to_be_hidden()
        expect(page.locator('#plan-opening')).to_have_text(stored['opening'])
        start.click()
        expect(page.locator('.agora-plan-detail #recording-form')).to_be_visible()
        assert sum(path.endswith('/family/plans/save') for path in requests) == 1
        return dict(language=language, title=expected, three_questions=True, no_audio_before_assent=True,
                    local_setup_saved=True, layout_no_overflow=True, same_screen=True, cancel_kept_plan=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as temporary, sync_playwright() as playwright:
        result = [walk(playwright, Path(temporary)/(language+'.db'), args.out, language) for language in ('en','ko')]
    (args.out/'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2),encoding='utf-8')
    print('First-run, language switch, consent, chosen topic and recording screen verified in Edge.')
