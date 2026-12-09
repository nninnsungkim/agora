"""Exercise all six shelves in Edge, then start a real local session on fixture audio."""
import argparse
from base64 import b64decode
import json
from pathlib import Path
import runpy
import re
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from src.session_library import shelf
from src.session_catalog import catalog_shelf
from src.everyday_starters import conundrum_library, prepare_everyday
from tests.ui_onboarding import finish_onboarding


ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT / 'scripts/check-korean-pilot-ui.py'))


class MaterialFixture(fixture['FixtureProvider']):
    def __init__(self):
        super().__init__()
        self.seen = []

    def request(self, packet, *, task, **options):
        self.seen.append(task)
        if task == 'SESSION_MATERIALS':
            return dict(visible_materials=['Red square'], printed_product=None, printed_book=None,
                        material_observations=['A red square fills the picture.'])
        return super().request(packet, task=task, **options)


def check(browser, db, lang, width):
    ko = lang == 'ko'
    results = []
    with fixture['family_window'](browser, db, width=width,
            provider_factory=MaterialFixture) as (page, family, provider, _):
        if ko:
            page.locator('#family-language').select_option('ko')
        finish_onboarding(page)
        # Exercise the actual browser image conversion and draft route with a declared recognition fixture.
        page.locator('[data-action=start-scratch]').click()
        material = page.locator('.agora-planning-material')
        material.locator('summary').click()
        encoded = page.evaluate("""() => {
            const canvas = document.createElement('canvas');
            canvas.width = canvas.height = 32;
            const context = canvas.getContext('2d');
            context.fillStyle = '#ff0000'; context.fillRect(0,0,32,32);
            return canvas.toDataURL('image/png').split(',')[1];
        }""")
        with page.expect_response('**/family/planning/material') as image_reply:
            material.locator('input[type=file]').set_input_files(
                dict(name='square.png', mimeType='image/png', buffer=b64decode(encoded)))
        assert image_reply.value.ok, image_reply.value.text()
        expect(material.locator('summary')).to_contain_text('Red square')
        material.get_by_role('button', name='설명 직접 고치기' if ko else 'Edit the description').click()
        correction = '빨간 천 조각' if ko else 'A red fabric scrap'
        material.locator('#planning-material-description').fill(correction)
        with page.expect_response('**/family/planning/material') as correction_reply:
            material.get_by_role('button', name='이 설명 쓰기' if ko else 'Save description').click()
        assert correction_reply.value.ok, correction_reply.value.text()
        expect(material.locator('summary')).to_contain_text(correction)
        assert provider.seen.count('SESSION_MATERIALS') == 1 and 'PLANNING_FINAL' not in provider.seen
        expect(page.locator('[data-action=finish]')).to_be_visible()
        results.append(dict(test='optional material', language=lang, width=width, recognition='AUTHORED_FIXTURE',
                            identification='Red square', correction=correction, recognition_calls=1, final_plan_calls=0))
        page.locator('.agora-planning-room header button').first.click()
        library = page.locator('.agora-session-library')
        # Read every mission directly from the review, without opening parent references.
        collection = conundrum_library(lang)
        mission = next(item for item in collection if item['source']['url'].rstrip('/').endswith('/i/the-nasa-conundrum'))
        page.get_by_role('button', name='상황 퍼즐 둘러보기' if ko else 'Browse conundrums').click()
        page.locator('.agora-sessions .agora-session').filter(has_text=mission['title']).click()
        page.locator('[data-action=use-original]').click()
        mission_brief = prepare_everyday(mission['id'])
        mission_plan = page.locator('.agora-one-page')
        expected_choices = mission_brief['parent_briefing']['choices']
        assert len(expected_choices) == 7
        for choice in expected_choices:
            expect(mission_plan.get_by_text(choice, exact=True)).to_be_visible()
        for material in mission_brief['session_guide']['materials']:
            expect(mission_plan.get_by_text(material, exact=False)).to_be_visible()
        expect(mission_plan.get_by_text(mission_brief['session_guide']['wrap_up'], exact=True)).to_be_visible()
        opening = mission_plan.locator('#plan-opening').bounding_box()
        activity = mission_plan.locator('.agora-plan-activity').bounding_box()
        assert activity['y'] > opening['y'] + opening['height'], (opening, activity)
        results.append(dict(id=mission['id'], title=mission['title'], width=width,
                            choices_visible=len(expected_choices), materials=mission_brief['session_guide']['materials']))
        page.locator('.agora-plan-detail header button').first.click()
        page.locator('.agora-recommendation-head button').last.click()
        genres = shelf(lang)
        published = {group['genre']: group['items'] for group in catalog_shelf(lang)}
        for index, genre in enumerate(genres):
            if not library.evaluate('(el) => el.open'):
                library.locator(':scope > summary').click()
            if index:
                library.get_by_role('combobox').select_option(genre['genre'])
            entry_buttons = library.locator('li button[data-session-id]')
            expect(entry_buttons).to_have_count(len(published[genre['genre']]))
            visible_ids = set(entry_buttons.evaluate_all('(entries) => entries.map(b => b.dataset.sessionId)'))
            assert {entry['id'] for entry in genre['items']} <= visible_ids
            entry = genre['items'][0]
            library.locator('[data-session-id="'+entry['id']+'"]').click()
            page.locator('[data-action=use-original]').click()
            expect(page.locator('#plan-title')).to_have_text(entry['title'])
            body = page.locator('.agora-one-page')
            assert body.locator('dt').count() >= 2
            if genre['genre'] == 'concepts':
                before = page.locator('#plan-opening').inner_text()
                page.get_by_role('button',name=re.compile('다른 방향|Another direction')).click()
                expect(page.locator('#plan-opening')).not_to_have_text(before)
                expect(body.locator('details')).to_have_count(0)
                page.get_by_role('button',name=re.compile('다른 방향|Another direction')).click()
                expect(page.locator('#plan-opening')).to_have_text(before)
            body.locator('details summary').click()
            expect(body.locator('a').first).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
            results.append(dict(id=entry['id'],title=entry['title'],width=width,links=body.locator('a').count()))
            if index + 1 < len(genres):
                page.locator('.agora-plan-detail header button').first.click()
            else:
                with page.expect_response('**/family/plans/save') as response:
                    page.get_by_role('button',name='함께 시작' if ko else 'Start together',exact=True).click()
                assert response.value.ok
                brief = response.value.json()['plan']['brief']
                page.locator('#recording-assent').check()
                page.locator('#start-recording').click()
                expect(page.locator('#recording-indicator')).to_have_text('녹음 중' if ko else 'Recording',timeout=24000)
                live = family.rehearsal.engine.state.session_brief
                for name in ('session_guide','content_revision','saved_plan','inquiry_routes','background_facts'):
                    assert live[name] == brief[name], name
                results[-1]['started_version'] = live['saved_plan']['version']
    return results


if __name__ == '__main__':
    args = argparse.ArgumentParser()
    args.add_argument('--out', type=Path, required=True)
    output = args.parse_args().out
    all_cases = []
    with TemporaryDirectory() as temp, sync_playwright() as browser:
        for lang, width in (('en',1280),('ko',390),('en',390),('ko',360)):
            all_cases.extend(check(browser, Path(temp)/f'{lang}-{width}.db', lang, width))
            print(lang, width, 'verified', flush=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(dict(browser='Edge',provider='fixture',cases=all_cases),
                                 ensure_ascii=False,indent=2),encoding='utf-8')
