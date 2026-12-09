"""Exercise the customer Windows companion entry in Edge using fictional text."""
import argparse
from base64 import b64decode
from contextlib import closing
from pathlib import Path
from secrets import token_hex
from threading import Event, Thread
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import expect, sync_playwright
from tests.ui_onboarding import open_details

from src.family.companion import CompanionPilot
from src.family.companion_fixture import MAP_EVIDENCE, MAP_OPENING, PILOT_CHILD, PILOT_FAMILY, seed_companion_fixture
from src.family.compiler import prepare_output
from src.family.repository import Repository, ref
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from src.timely_sessions import TimelySessions
from tests.test_timely_sessions import ROMAN, TODAY
from tests.test_session_starters import Provider
from tests.test_session_materials import (BOOK, BOOK_CLUE, BOOK_FACT, BOOK_PLAN, BOOK_URL, PLAN, SPACE_INTEREST,
                                          BookLookupFixture, CatalogFixture, MaterialsProvider)


def run_check(check, timely=None):
    key = token_hex(16)
    with closing(Repository('sqlite:///:memory:', initialize=True)) as repo:
        service = FamilyService(repo, PILOT_FAMILY, timely_sessions=timely)
        seed_companion_fixture(service)
        service.companion = CompanionPilot(service, PILOT_CHILD)
        service.companion.inbox({})
        with create_server('127.0.0.1', 0, key, service.rehearsal) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                check(service, server.server_port, key)
            finally:
                server.shutdown()
                thread.join(3)
                service.close()


def check_page(service, port, key, *, screenshot=None):
    base = f'http://127.0.0.1:{port}'
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='msedge', headless=True)
        page = browser.new_page(viewport={'width': 1440, 'height': 900})
        urls, errors = [], []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('request', lambda request: urls.append(request.url))
        page.add_init_script("navigator.mediaDevices.getUserMedia = () => { throw Error('Pilot opened a mic'); };")
        page.goto(base+'/library?companion=1#local-key='+key)
        invitation = page.get_by_role('list', name='Ready to explore')
        expect(invitation).to_contain_text(MAP_OPENING)
        expect(invitation.get_by_role('link',name='View plan',exact=False)).to_have_count(3)
        expect(page.get_by_text('For Maya', exact=True)).to_be_visible()
        panels = invitation.get_by_role('listitem')
        assert panels.first.evaluate("(node) => getComputedStyle(node).backdropFilter.includes('blur(')")
        boxes = [panel.bounding_box() for panel in panels.all()]
        assert max(box['y'] for box in boxes) - min(box['y'] for box in boxes) < 1
        assert boxes[0]['x'] < boxes[1]['x'] < boxes[2]['x']
        if screenshot:
            screenshot.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(screenshot), animations='disabled')
        session = page.context.new_cdp_session(page)
        session.send('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-reduced-transparency', 'value': 'reduce'}]})
        expect(panels.first).to_have_css('backdrop-filter', 'none')
        session.send('Emulation.setEmulatedMedia', {'features': []})
        session.detach()
        assert base+'/companion/reply' not in urls
        assert base+'/conundrums/select' not in urls
        assert urls.count(base+'/companion/inbox') == 1
        expect(page.locator('#timeline .record')).to_have_count(0)
        choices = invitation.get_by_role('link',name='View plan',exact=False)
        last_choice = choices.last.bounding_box()
        assert page.get_by_role('textbox', name='Your topic').bounding_box()['y'] >= last_choice['y'] + last_choice['height']
        page.get_by_role('button', name='Family history', exact=True).click()
        page.locator('#timeline .record').filter(has_text=MAP_EVIDENCE).click()
        expect(page.locator('#detail')).to_be_visible()
        page.get_by_role('button', name='Add a note', exact=True).click()
        expect(page.locator('#note-text')).to_be_editable()
        page.get_by_role('button', name='Explore', exact=True).click()
        expect(invitation).to_contain_text(MAP_OPENING)

        composer = page.get_by_role('textbox', name='Your topic')
        service.rehearsal.session_starters.provider = Provider()
        composer.fill('Boats and floating cargo')
        open_details(page.locator('.agora-planning-settings'))
        page.get_by_role('button', name='Suggest openings').click()
        expect(invitation).to_contain_text('A heavy boat, a light stone')
        page.get_by_role('button', name='Undo', exact=True).click()
        expect(choices).to_have_count(3)
        expect(invitation).to_contain_text(MAP_OPENING)
        opening = 'Is passing always the best move in soccer?'
        composer.fill(opening)
        page.set_viewport_size({'width': 390, 'height': 760})
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        small = [panel.bounding_box() for panel in invitation.get_by_role('listitem').all()]
        assert small[0]['y'] < small[1]['y'] < small[2]['y']
        if screenshot:
            page.screenshot(path=str(screenshot.with_stem(screenshot.stem + '-narrow')), animations='disabled')
        composer.press('Enter')
        expect(page.get_by_role('button',name='Use my words as the plan')).to_be_enabled()
        page.get_by_role('button',name='Use my words as the plan').click()
        expect(page.get_by_role('region',name='Plan review')).to_be_visible()
        page.get_by_role('button',name='Start together',exact=True).click()
        expect(page.locator('#session-topic')).to_have_text(opening)
        state = service.rehearsal.engine.state
        assert state.session_brief['parent_request'] == opening
        assert not state.turns
        page.get_by_label('Words from the conversation').fill('The teammate might be in a better spot.')
        page.get_by_role('button', name='Add words').click()
        expect(page.locator('#turns')).to_contain_text('The teammate might be in a better spot.')
        page.get_by_role('button', name='End conversation').click()
        expect(invitation).to_contain_text(opening)
        assert service.repo.session(PILOT_FAMILY, state.session_id)['status'] == 'ENDED'
        assert urls.count(base+'/start') == 1
        page.reload()
        expect(invitation).to_contain_text(opening)
        assert not page.evaluate('location.hash')
        assert not errors and all(url.startswith(base) for url in urls), (errors, urls)
        browser.close()
    print('PASS: three initial ideas, family history, update and undo, direct text session and return in Edge.')

def check_materials(service, port, key, *, screenshot=None, book=False, book_photo=None):
    if book:
        note = service.note(dict(subject_id=PILOT_CHILD, text=SPACE_INTEREST['text']))
        job = service.repo.claim_job(PILOT_FAMILY)
        claim = dict(subject_id=PILOT_CHILD, entity_id=None, kind=SPACE_INTEREST['record_kind'],
                     text=SPACE_INTEREST['text'], basis='OBSERVED', source_refs=[ref(note)],
                     valid_from=None, valid_to=None)
        output = prepare_output(dict(entities=[], claims=[claim], links=[], supersedes=[]),
                                service.repo.job_input(job), PILOT_FAMILY+':'+job['scope'])
        service.repo.publish(job, output, 'AUTHORED_FIXTURE_NOT_AI')
        provider = MaterialsProvider(book=BOOK, observations=[BOOK_CLUE])
        catalog = BookLookupFixture()
        plan, material = BOOK_PLAN, 'Book'
        source_title, source_url = catalog.note['title'], BOOK_URL
    else:
        provider = MaterialsProvider(printed=dict(brand='LEGO', code='10696'))
        catalog = CatalogFixture()
        plan, material = PLAN, 'Building blocks'
        source_title, source_url = 'LEGO set 10696', 'https://www.lego.com/en-us/product/example'
    workshop = service.rehearsal.session_starters
    workshop.provider, workshop.catalog_search = provider, catalog
    base = f'http://127.0.0.1:{port}'
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='msedge', headless=True)
        page = browser.new_page(viewport={'width': 1440, 'height': 900})
        errors, urls = [], []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('request', lambda request: urls.append(request.url))
        page.add_init_script("""
            window.materialsMicAttempts = 0;
            navigator.mediaDevices.getUserMedia = () => {
                window.materialsMicAttempts += 1;
                throw Error('The materials test requested a microphone');
            };
        """)
        page.goto(base+'/library?companion=1#local-key='+key)
        open_details(page.locator('.agora-planning-settings'))
        page.get_by_role('button', name='Use materials', exact=True).click()
        build = page.get_by_role('button', name='Create a plan')
        expect(build).to_be_disabled()
        attachment = page.locator('input[type=file][aria-label="Materials photo"]')
        if book_photo:
            attachment.set_input_files(book_photo)
        else:
            png = page.evaluate("""() => {
                const c = document.createElement('canvas'); c.width = 640; c.height = 480;
                const ctx = c.getContext('2d');
                ctx.fillStyle = 'white'; ctx.fillRect(0, 0, 640, 480);
                ctx.fillStyle = 'red'; ctx.fillRect(150, 100, 140, 85);
                ctx.fillStyle = 'navy'; ctx.fillRect(300, 210, 180, 90);
                return c.toDataURL('image/png').split(',')[1];
            }""")
            attachment.set_input_files(dict(name='materials.png', mimeType='image/png', buffer=b64decode(png)))
        expect(page.get_by_role('img', name='Attached materials')).to_be_visible()
        expect(build).to_be_enabled()
        with page.expect_response('**/companion/reply') as generated:
            build.click()
        selected = generated.value.json()['starting_choice']
        detail = page.locator('.agora-plan-detail')
        expect(detail.locator('#plan-title')).to_have_text(plan['title'])
        detail.get_by_text('Ideas for the conversation', exact=True).click()
        expect(detail.get_by_text(plan['session_guide']['explore'], exact=True).first).to_be_visible()
        assert material in selected['visible_materials']
        expect(detail).to_contain_text('You’ll need: '+', '.join(plan['session_guide']['materials']))
        detail.get_by_text('Reference', exact=True).click()
        reference = detail.get_by_role('link', name=source_title, exact=True)
        expect(reference).to_have_attribute('href', source_url)
        if screenshot:
            suffix = '-book-materials' if book else '-materials'
            page.screenshot(path=str(screenshot.with_stem(screenshot.stem+suffix)), animations='disabled')
        assert [options['task'] for _, options in provider.calls] == ['SESSION_MATERIALS','SESSION_CREATION']
        assert provider.calls[0][1]['photo'].startswith('data:image/jpeg;base64,')
        assert len(catalog.queries) == 1
        page.get_by_role('button',name='Start together',exact=True).click()
        expect(page.locator('#session-topic')).to_be_visible()
        state = service.rehearsal.engine.state
        assert state.session_brief['session_guide'] == plan['session_guide']
        assert state.session_brief['origin'] == 'MATERIAL_SESSION'
        assert 'data:image/' not in str(state.session_brief)
        assert page.evaluate('window.materialsMicAttempts') == 0
        if book:
            packet = provider.calls[1][0]
            assert packet['parent_request'] == ''
            assert packet['material_context']['book_reference']['facts'] == [BOOK_FACT]
            assert SPACE_INTEREST['text'] not in str(packet.get('material_child_context', []))
            assert 'child_context' not in packet
            assert SPACE_INTEREST['text'] not in catalog.queries[0]
            page.locator('#session-starting-point > summary').click()
            guide = page.locator('#session-starting-content details.parent-guide')
            guide.locator('summary').click()
            expect(guide).to_contain_text(BOOK_PLAN['session_guide']['explore'])
            expect(guide).to_contain_text('Book reference')
            expect(guide.get_by_role('link', name=source_title, exact=True)).to_have_attribute('href', BOOK_URL)
            assert not errors and all(url.startswith(base) for url in urls), (errors, urls)
            browser.close()
            print('PASS: book photo, source-linked scene guide and session handoff in Edge (authored providers).')
            return
        page.get_by_role('button', name='End conversation', exact=True).click()
        expect(build).to_be_visible()
        page.get_by_role('textbox', name='Your topic').fill('Some building blocks and wheels')
        with page.expect_response('**/companion/reply') as next_plan:
            build.click()
        expect(detail.locator('#plan-title')).to_have_text(plan['title'])
        assert not next_plan.value.json()['starting_choice'].get('visible_materials')
        assert [options['task'] for _, options in provider.calls] == [
            'SESSION_MATERIALS','SESSION_CREATION','SESSION_CREATION']
        assert len(catalog.queries) == 1
        assert not errors and all(url.startswith(base) for url in urls), (errors, urls)
        browser.close()
    print('PASS: real Edge attachment, sourced product, text-only plan and session handoff (authored providers).')


def check_feed_refresh(*, change_ideas):
    release = Event()
    def stories():
        if not release.wait(20):
            raise TimeoutError('Edge never opened the initial feed.')
        return [ROMAN]

    def check(service, port, key):
        base = f'http://127.0.0.1:{port}'
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel='msedge', headless=True)
            page = browser.new_page()
            urls = []
            page.on('request', lambda request: urls.append(request.url))
            page.goto(base+'/library?companion=1#local-key='+key)
            feed = page.get_by_role('list', name='Ready to explore')
            choices = feed.get_by_role('link',name='View plan',exact=False)
            expect(choices).to_have_count(3)
            expect(choices.first).to_contain_text(MAP_OPENING)
            expect(feed.get_by_role('link', name='NASA')).to_have_count(0)
            if change_ideas:
                composer = page.get_by_role('textbox', name='Your topic')
                service.rehearsal.session_starters.provider = Provider()
                composer.fill('Boats and floating cargo')
                release.set()
                open_details(page.locator('.agora-planning-settings'))
                page.get_by_role('button', name='Suggest openings').click()
                expect(feed).to_contain_text('A heavy boat, a light stone')
                page.reload()
                expect(feed).to_contain_text('A heavy boat, a light stone')
                page.get_by_role('button', name='Back to recommendations').click()
                expect(choices).to_have_count(3)
                expect(feed.get_by_role('link', name='NASA', exact=True)).to_have_attribute('href', ROMAN['url'])
            else:
                release.set()
                credit = feed.get_by_role('link', name='NASA', exact=True)
                expect(credit).to_have_attribute('href', ROMAN['url'])
                expect(choices).to_have_count(3)
                expect(feed.locator('time')).to_have_attribute('datetime', ROMAN['published_on'])
                expect(choices.first).to_contain_text(MAP_OPENING)
                feed.locator('li').first.locator('summary').click()
                expect(feed.locator('blockquote').first).to_have_text(MAP_EVIDENCE)
                story = feed.get_by_role('listitem').filter(has=page.get_by_role('link', name='NASA', exact=True))
                opening = story.locator('.agora-session-copy > span').inner_text()
                story.get_by_role('link',name='View plan',exact=False).click()
                page.get_by_role('button',name='Start together',exact=True).click()
                expect(page.locator('#session-starting-content')).to_contain_text(opening)
                brief = service.rehearsal.engine.state.session_brief
                assert brief['source']['url'] == ROMAN['url'] and brief['session_guide']['wrap_up']
                assert not service.rehearsal.engine.state.turns
            assert all(url.startswith(base) for url in urls), urls
            browser.close()

    with closing(TimelySessions(fetch=stories, today=lambda: TODAY)) as timely:
        try:
            run_check(check, timely)
        finally:
            release.set()


def check_own_topic(service, port, key):
    entered, release = Event(), Event()

    class SlowOpenings(Provider):
        def request(self, packet, **options):
            entered.set()
            if not release.wait(15):
                raise AssertionError('Starting a topic waited for the optional openings request.')
            return super().request(packet, **options)

    provider = SlowOpenings()
    topic = 'Make it about water access issues my eighth grader encounters'
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True)
        try:
            page = browser.new_page()
            page.goto(f'http://127.0.0.1:{port}/library?companion=1#local-key='+key)
            field = page.get_by_role('textbox', name='Your topic')
            field.fill(topic)
            open_details(page.locator('.agora-planning-settings'))
            suggest = page.get_by_role('button', name='Suggest openings')
            direct = page.get_by_role('button', name='Use my words as the plan')
            suggest.click()
            expect(page.get_by_role('alert')).to_contain_text('You can open a plan with your own words')
            expect(field).to_have_value(topic)
            expect(direct).to_be_enabled()
            service.rehearsal.session_starters.provider = provider
            suggest.click()
            assert entered.wait(4)
            expect(direct).to_be_enabled()
            direct.click()
            expect(page.get_by_role('region',name='Plan review')).to_be_visible()
            expect(page.locator('#live')).to_be_hidden()
            page.get_by_role('button',name='Start together',exact=True).click()
            expect(page.locator('#session-topic')).to_have_text(topic, timeout=5000)
            assert not release.is_set()
            assert service.rehearsal.engine.state.session_brief['parent_request'] == topic
            with page.expect_response(lambda reply: reply.url.endswith('/companion/reply') and reply.status == 400):
                release.set()
            assert len(provider.calls) == 1
            assert 'previous_invitation' not in provider.calls[0][0]
            expect(page.locator('#session-topic')).to_have_text(topic)
            assert service.companion.inbox({})['messages'][-1]['choices'][0]['title'] == topic
        finally:
            release.set()
            browser.close()
    print('PASS: during a pending openings request, the exact topic opens review and starts after the parent saves (fixture).')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--screenshot', type=Path, help='Capture the fictional family home.')
    parser.add_argument('--book-photo', type=Path, help='Use a local public book cover in the authored book check.')
    args = parser.parse_args()
    screenshot = args.screenshot
    run_check(lambda service, port, key: check_page(service, port, key, screenshot=screenshot))
    run_check(check_own_topic)
    run_check(lambda service, port, key: check_materials(service, port, key, screenshot=screenshot))
    run_check(lambda service, port, key: check_materials(service, port, key, screenshot=screenshot,
                                                       book=True, book_photo=args.book_photo))
    check_feed_refresh(change_ideas=False)
    check_feed_refresh(change_ideas=True)
    print('PASS: delayed news, original family evidence, source-linked session and parent edit in Edge (fixtures).')
