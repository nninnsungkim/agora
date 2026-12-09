"""Exercise R01/R02 home discovery and handoff in Edge with an isolated family."""
import argparse
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from playwright.sync_api import expect, sync_playwright
from tests.ui_onboarding import finish_onboarding, open_details

family_window = runpy.run_path(str(ROOT / 'scripts/check-korean-pilot-ui.py'))['family_window']


def ids(row):
    return row.locator('[data-catalog-id]').evaluate_all('(cards) => cards.map(card => card.dataset.catalogId)')


def check(driver, folder, lang, width, output=None):
    ko = lang == 'ko'
    with family_window(driver, folder/f'{lang}.db', width=width) as (page, family, _, audio):
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        if ko:
            page.locator('#family-language').select_option(lang)
        finish_onboarding(page, 'Robin', 'Taylor')
        cold = page.locator('.agora-feed-row[data-row-id="discover"]')
        expect(cold.get_by_role('heading')).to_be_visible()
        cold_ids = ids(cold)
        assert cold_ids and len(cold_ids) == len(set(cold_ids))
        expect(cold.locator('details[data-action="reason"]')).to_have_count(0)
        if output:
            page.screenshot(path=output/f'catalog-home-{lang}.png')

        # Public shelves open from home and support scrolling, full-topic view
        # and the same exact-version planning entry as the personalized rows.
        topic_shelves = page.locator('.agora-topic-shelves')
        space = topic_shelves.locator('[data-row-id="browse-space"]')
        topic_link = page.get_by_role('button', name='주제별 수업' if ko else 'Browse by topic')
        expect(topic_link).to_be_visible()
        topic_link.click()
        expect(topic_shelves.locator('h2')).to_be_focused()
        expect(space.get_by_role('heading')).to_have_text('우주 탐사' if ko else 'Space exploration')
        topic_ids = {
            row.get_attribute('data-row-id'):ids(row)
            for row in topic_shelves.locator('[data-row-id]').all()
        }
        assert len(topic_ids) >= 5 and all(len(items) > 1 for items in topic_ids.values())
        assert all(len(items) == len(set(items)) for items in topic_ids.values())
        if output:
            # Capture the start of the topic section at each real viewport size.
            topic_shelves.evaluate('(section) => section.scrollIntoView({block:"start"})')
            page.screenshot(path=output/f'topic-shelves-{lang}.png')
        track = space.locator('.agora-feed-track')
        next_shelf = space.get_by_role('button', name=('다음 수업' if ko else 'Next sessions'), exact=False)
        prev_shelf = space.get_by_role('button', name=('이전 수업' if ko else 'Previous sessions'), exact=False)
        expect(next_shelf).to_be_enabled()
        next_shelf.focus()
        next_shelf.press('Enter')
        expect(prev_shelf).to_be_enabled()
        assert track.evaluate('(rail) => rail.scrollLeft > 0')
        prev_shelf.click()
        expect(prev_shelf).to_be_disabled()
        space.locator('[aria-expanded="false"][aria-controls]').click()
        expect(track).to_have_attribute('data-expanded','true')
        assert len(ids(space)) > len(topic_ids['browse-space'])
        space.locator('[aria-expanded="true"][aria-controls]').click()
        expect(track).to_have_attribute('data-expanded','false')
        selected_topic = space.locator('[data-action="choose-session"]').nth(1)
        edition = selected_topic.get_attribute('data-session-id')
        expected_topic = selected_topic.locator('strong').inner_text()
        with page.expect_response('**/family/planning/open') as topic_reply:
            selected_topic.click()
        assert topic_reply.value.ok
        topic_request = topic_reply.value.request.post_data_json
        assert topic_request['starter']['id'] == edition and topic_request['catalog_revision']
        page.locator('[data-action="use-original"]').click()
        expect(page.locator('#plan-title')).to_have_text(expected_topic)
        page.locator('.agora-plan-detail header button').first.click()
        expect(selected_topic).to_be_focused()
        page.locator('#family-language').select_option('en' if ko else 'ko')
        expect(space.get_by_role('heading')).to_have_text('Space exploration' if ko else '우주 탐사')
        expect(selected_topic).to_be_focused()
        assert ids(space) == topic_ids['browse-space']
        page.locator('#family-language').select_option(lang)
        expect(selected_topic.locator('strong')).to_have_text(expected_topic)

        book = page.locator('.agora-session-library')
        open_details(book)
        for axis in ('topic','activity','genre'):
            book.locator(f'[data-axis="{axis}"]').click()
            options = book.locator('select option')
            assert options.count() >= 2
            book.locator('select').select_option(index=1)
            expect(book.locator('[data-session-id]').first).to_be_visible()
        book.locator(':scope > summary').click()

        filt = page.locator('.agora-feed-filter')
        open_details(filt)
        field = filt.get_by_role('textbox')
        field.fill('루마네프' if ko else 'Zunerlex')
        page.locator('[data-action="apply-feed"]').click()
        expect(page.locator('[data-action="make-from-feed"]')).to_be_visible()
        expect(page.locator('.agora-feed-rows .agora-feed-row')).to_have_count(0)
        expect(topic_shelves).to_be_visible()
        filt.get_by_role('button', name='관찰' if ko else 'Observe', exact=True).click()
        today = page.locator('.agora-feed-row[data-row-id="today"]')
        expect(today).to_be_visible()
        filtered = ids(today)
        assert filtered
        today.locator('[data-action="choose-session"]').nth(1).focus()
        page.locator('#family-language').select_option('en' if ko else 'ko')
        expect(filt.locator('summary')).to_contain_text('Change today’s picks' if ko else '오늘 추천 바꾸기')
        expect(today).to_be_visible()
        assert ids(today) == filtered
        expect(today.locator('[data-action="choose-session"]').nth(1)).to_be_focused()
        page.locator('#family-language').select_option(lang)
        expect(filt.locator('summary')).to_contain_text('오늘 추천 바꾸기' if ko else 'Change today’s picks')
        expect(today).to_be_visible()
        open_details(filt)
        page.locator('[data-action="clear-feed"]').click()
        expect(cold).to_be_visible()
        assert ids(cold) == cold_ids

        note = family.repo.put_source(family.family_id, external_key='test-notebook-interest',
            text_value='Board games', kind='PARENT_NOTE', subject_id=family.companion.child_id,
            data=dict(origin='FAMILY_NOTEBOOK',basis='PARENT_REPORTED',memory_kind='INTEREST_TOPIC'))
        page.locator('[data-view="history"]').click()
        page.locator('[data-view="companion"]').click()
        matches = page.locator('.agora-feed-row[data-row-id="topic"]')
        expect(matches).to_be_visible()
        reason = matches.locator('details[data-action="reason"]').first
        open_details(reason)
        open_details(reason.locator('details'))
        expect(reason.locator('blockquote').first).to_have_text('Board games')
        second = matches.locator('[data-action="choose-session"]').nth(1)
        expected = second.locator('strong').inner_text()
        with page.expect_response('**/family/planning/open') as reply:
            second.click()
        assert reply.value.ok, reply.value.text()
        chosen = reply.value.request.post_data_json
        assert chosen['starter']['id'].startswith('SI_') and chosen['catalog_revision']
        page.locator('[data-action="use-original"]').click()
        expect(page.locator('#plan-title')).to_have_text(expected)
        page.locator('.agora-plan-detail header button').first.click()
        # Reopen the catalog by itself so this check exercises the feed's
        # source revalidation independently of an unsaved preview in memory.
        page.reload(wait_until='domcontentloaded')
        expect(matches).to_be_visible()
        # Trigger the production focus listener while another device removes the notebook note.
        page.evaluate("window.dispatchEvent(new Event('blur'))")
        expect(matches).to_be_hidden()
        family.erase({'record_id':note['id'],'revision':note['revision']})
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(matches).to_have_count(0)
        expect(page.locator('[data-action="reason"] blockquote')).to_have_count(0)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        assert not errors and not audio, (errors,audio)
        return dict(language=lang, width=width, cold=cold_ids, filtered=filtered, selected=expected,
                    topic_rows=topic_ids, selected_topic=expected_topic,
                    stale_reason_removed=True, audio_connections=len(audio), errors=errors)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as folder, sync_playwright() as driver:
        cases = [check(driver, Path(folder), lang, width, args.out.parent if args.out else None)
                 for lang,width in [('ko',360),('en',1280)]]
    assert cases[0]['cold'] == cases[1]['cold']
    assert cases[0]['topic_rows'] == cases[1]['topic_rows']
    result = json.dumps(dict(browser='Edge', provider='fixture', cases=cases), ensure_ascii=False, indent=2)
    if args.out:
        args.out.write_text(result, encoding='utf-8')
    print(result)
