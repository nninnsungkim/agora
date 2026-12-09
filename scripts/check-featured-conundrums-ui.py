"""Open the actual bilingual Windows collection, inspect credit, and start a saved plan."""
import argparse
import json
import os
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
from tests.ui_onboarding import finish_onboarding

from src.everyday_starters import conundrum_library, prepare_everyday


ROOT = Path(__file__).resolve().parents[1]
window = runpy.run_path(str(ROOT/'scripts/check-korean-pilot-ui.py'))['family_window']
COPY = {
    'en': ('Browse conundrums', 'Back to recommendations', 'Reference', 'Start together'),
    'ko': ('상황 퍼즐 둘러보기', '추천으로 돌아가기', '참고 자료', '함께 시작'),
}


def check(pw, database, language, out):
    browse, return_home, reference, start = COPY[language]
    with window(pw, database, width=900 if language == 'ko' else 1400) as (page, family, _, _):
        page.locator('#family-language').select_option(language)
        finish_onboarding(page, 'Casey', 'Robin')
        cards = page.locator('.agora-review-link')
        expect(cards).to_have_count(3)
        page.get_by_role('button', name=browse, exact=True).click()
        collection = conundrum_library(language)
        expect(cards).to_have_count(len(collection))
        assert page.locator('.agora-sessions .agora-session-type').evaluate_all(
            "(labels) => new Set(labels.map(node => node.textContent.split(' · ')[0])).size") == 10
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')

        ages = page.get_by_role('combobox',name='연령별로 보기' if language == 'ko' else 'Conundrums by age')
        ages.click()
        page.get_by_role('option',name='4–5세' if language == 'ko' else 'Ages 4–5',exact=True).click()
        youngest = [row for row in collection if row['age_range'][0] <= 5]
        expect(cards).to_have_count(len(youngest))
        for row in youngest:
            expect(cards.filter(has_text=row['title'])).to_be_visible()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        page.screenshot(path=str(out/(language+'-collection.png')))
        ages.click()
        page.get_by_role('option',name='모든 연령' if language == 'ko' else 'All ages',exact=True).click()
        expect(cards).to_have_count(len(collection))

        picks = [next(row for row in collection if row['id'].removesuffix('-ko') == chosen)
                 for chosen in ('EA215', 'EA220', 'EA265', 'EA237' if language == 'en' else 'EA259')]
        for index, row in enumerate(picks):
            cards.filter(has_text=row['title']).click()
            plan = page.locator('.agora-plan-detail')
            expect(page.locator('#plan-title')).to_have_text(row['title'])
            brief = prepare_everyday(row['id'])
            opening = brief.get('kid_opening') or row['opening']
            expect(plan.locator('#plan-opening')).to_have_text(opening)
            if opening != row['opening']:
                plan.get_by_text('상황 전체 보기' if language == 'ko' else 'Read the full setup', exact=True).click()
                full_setup = plan.get_by_text('상황 전체 보기' if language == 'ko' else 'Read the full setup', exact=True).locator('..')
                expect(full_setup.locator('p')).to_have_text(row['opening'])
            plan.get_by_text(reference, exact=True).click()
            credit = row['source']
            expect(plan.get_by_role('link',name=credit['title'],exact=True)).to_have_attribute('href',credit['url'])
            if credit.get('rights_url'):
                label = '미국 퍼블릭 도메인' if language == 'ko' and index == 0 else credit['rights_label']
                expect(plan.get_by_role('link',name=label,exact=True)).to_have_attribute('href',credit['rights_url'])
            else:
                expect(plan.get_by_text('허락을 받아 각색' if language == 'ko' else 'Adapted with permission',
                    exact=False)).to_be_visible()
            expect(plan.get_by_text(credit['adaptation'],exact=True)).to_be_visible()
            if index < len(picks) - 1:
                page.get_by_role('button',name='추천으로 돌아가기' if language == 'ko' else 'Back to ideas',exact=True).click()
                expect(cards).to_have_count(len(collection))

        page.screenshot(path=str(out/(language+'-credit.png')),full_page=True)
        with page.expect_response('**/family/plans/save') as saved:
            plan.get_by_role('button', name=start, exact=True).click()
        stored = saved.value.json()['plan']
        assert stored['brief']['source'] == credit and stored['opening'] == row['opening']
        expect(page.locator('#plan-opening:visible, #companion-recording-opening:visible')).to_have_text(opening)
        page.locator('#recording-assent').check()
        page.locator('#start-recording').click()
        expect(page.locator('#recording-indicator')).to_have_text('녹음 중' if language == 'ko' else 'Recording')
        live = family.rehearsal.engine.state.session_brief
        assert live['saved_plan'] == stored['brief']['saved_plan'] and live['source'] == credit
        assert live['inquiry_routes'] == prepare_everyday(row['id'])['inquiry_routes']
        page.locator('#end').click()
        expect(page.locator('#companion')).to_be_visible()
        expect(cards).to_have_count(len(collection))
        page.locator('.agora-recommendation-head').get_by_role('button',name=return_home,exact=True).click()
        expect(cards).to_have_count(3)
        return dict(language=language, cases=len(collection), credits_checked=len(picks), started=row['title'],
                    source_retained=True, routes=len(live['inquiry_routes']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    with patch.dict(os.environ, {'OPENAI_API_KEY':'fixture-never-sent','SONIOX_API_KEY':''}), \
            TemporaryDirectory() as temporary, sync_playwright() as pw:
        cases = [check(pw, Path(temporary)/(language+'.db'), language, args.out) for language in COPY]
    (args.out/'result.json').write_text(json.dumps(dict(cases=cases,paid_calls=0),ensure_ascii=False,indent=2),encoding='utf-8')
    print('Bilingual collection, licenses, plan, and live start verified in Edge.')
