"""Exercise a selected plan across two Windows server and Edge processes, using authored text."""
from contextlib import closing, contextmanager
from multiprocessing import get_context
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from secrets import token_hex
from argparse import ArgumentParser
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import expect, sync_playwright
from tests.ui_onboarding import open_details

from src.family.companion import CompanionPilot
from src.family.companion_fixture import PILOT_CHILD, PILOT_FAMILY, seed_companion_fixture
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from src.soniox_live import SonioxLiveSpeech
from tests.test_session_starters import Provider, draft


class EditFixture(Provider):
    def request(self, packet, **options):
        if 'previous_invitation' in packet:
            assert packet['previous_invitation']['title'] in (
                'A heavy boat, a light stone', 'A five-minute paper boat')
            candidate = dict(title='A five-minute paper boat',
                opening='Can a flat sheet become a boat without cutting it?',
                educational_opportunity='Choose a change to the shape and explain what it might do.',
                session_guide=dict(minutes=5, materials=['Paper'],
                    explore='Fold one sheet. Choose one fold to change and compare your versions.',
                    wrap_up='Let your child point out what changed and what they would try next.'))
            self.result = dict(candidates=[candidate])
        else:
            self.result = draft()
            if options['output_schema']['properties']['candidates']['maxItems'] == 1:
                self.result['candidates'] = self.result['candidates'][1:2]
                assert packet['child_age'] == 10
                assert packet['plan_preferences'] == {'minutes':15, 'difficulty':'CHALLENGING'}
        return super().request(packet, **options)


def serve_family(path, first, key, ready, stop, voice_preview):
    with closing(Repository('sqlite:///' + path, initialize=True)) as repo:
        speech = SonioxLiveSpeech(key='fixture',allow_paid_api=False) if voice_preview else None
        service = FamilyService(repo, PILOT_FAMILY, family_voice=voice_preview, transcribe=speech)
        try:
            if first:
                seed_companion_fixture(service)
            service.companion = CompanionPilot(service, PILOT_CHILD)
            service.rehearsal.session_starters.provider = EditFixture()
            with create_server('127.0.0.1', 0, key, service.rehearsal) as server:
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                ready.send(server.server_port)
                ready.close()
                stop.wait(120)
                server.shutdown()
                thread.join(4)
        finally:
            service.close()


@contextmanager
def launched(path, first, *, voice_preview=False):
    ctx = get_context('spawn')
    reader, writer = ctx.Pipe(duplex=False)
    stop = ctx.Event()
    key = token_hex(16)
    process = ctx.Process(target=serve_family, args=(path, first, key, writer, stop, voice_preview))
    process.start()
    writer.close()
    try:
        if not reader.poll(20):
            raise TimeoutError('Saved-plan test server did not start.')
        base = f'http://127.0.0.1:{reader.recv()}'
        yield base, key
    finally:
        reader.close()
        stop.set()
        process.join(8)
        if process.is_alive():
            process.terminate()
            process.join(5)
        assert process.exitcode == 0, process.exitcode


@contextmanager
def open_app(pw, base, key):
    browser = pw.chromium.launch(channel='msedge', headless=True)
    try:
        page = browser.new_page(viewport={'width':1320, 'height':880})
        errors, remote = [], []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('request', lambda r: remote.append(r.url) if not r.url.startswith(base) else None)
        page.add_init_script("navigator.mediaDevices.getUserMedia=()=>{throw Error('Unexpected microphone access')}")
        page.goto(base+'/library?companion=1#local-key='+key)
        expect(page.get_by_role('list', name='Ready to explore')).to_be_visible()
        yield page
        assert not errors and not remote, (errors,remote)
    finally:
        browser.close()


def check_background_invalidation(path, pw, *, voice_preview=False):
    with launched(path, True, voice_preview=voice_preview) as (base,key), open_app(pw,base,key) as page:
        feed = page.get_by_role('list',name='Ready to explore')
        feed.get_by_role('link',name='View plan',exact=False).first.click()
        with page.expect_response('**/family/plans/save') as result:
            page.get_by_role('button',name='Save for later',exact=True).click()
        stored = result.value.json()['plan']
        source = stored['source_refs'][0]
        expect(page.get_by_text('Saved version 1',exact=True)).to_be_visible()
        title = page.locator('#plan-title')
        if voice_preview:
            page.get_by_role('button',name='Start together',exact=True).click()
            title = page.locator('#plan-title:visible, #companion-recording-title:visible')
            expect(title).to_have_text(stored['title'])
            expect(page.locator('#recording-assent')).not_to_be_checked()
        # Headless Edge cannot measure OS attention. Dispatch the same browser lifecycle
        # events and change the real server record from an entirely separate HTTP context.
        page.evaluate("window.dispatchEvent(new Event('blur'))")
        expect(title).to_be_hidden()
        peer = pw.request.new_context(base_url=base,extra_http_headers={'X-Agora-Key':key})
        try:
            ref = dict(record_id=source['source_id'],revision=source['revision'])
            reply = peer.post('/family/delete',data=ref) if voice_preview else peer.post(
                '/family/note',data=dict(ref,text='The rider followed a different route.',event_id=token_hex(16)))
            assert reply.ok, reply.text()
        finally:
            peer.dispose()
        with page.expect_response('**/family/plans/preview') as checked:
            page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
        assert not checked.value.ok, 'An obsolete plan passed source revalidation.'
        expect(title).to_be_hidden()
        expect(page.get_by_role('heading',name='My plans')).to_have_count(0)
        expect(feed).to_be_visible()
        assert page.get_by_text('Saved version 1',exact=True).count() == 0
        assert not page.get_by_role('button',name=stored['title'],exact=True).is_visible()
        return True


def check(out=None):
    if out:
        out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        dbpath = (Path(directory)/'family.sqlite').as_posix()
        with launched(dbpath, True) as (base,key), open_app(pw,base,key) as page:
            feed = page.get_by_role('list', name='Ready to explore')
            page.get_by_role('textbox', name='Your topic').fill('Floating boats')
            open_details(page.locator('.agora-planning-settings'))
            page.get_by_role('button', name='Suggest openings').click()
            expect(feed).to_contain_text('A heavy boat, a light stone')
            openings = feed.get_by_role('link',name='View plan',exact=False).all_text_contents()
            initial = draft()['candidates'][1]
            feed.get_by_role('link',name=initial['title'], exact=False).click()
            expect(page.locator('#plan-title')).to_have_text(initial['title'])
            open_details(page.locator('details:has(.agora-route-preview)'))
            expect(page.get_by_text(initial['educational_opportunity'],exact=True)).to_be_visible()
            with page.expect_response('**/family/plans/save') as first_save:
                page.get_by_role('button',name='Save for later',exact=True).click()
            v1 = first_save.value.json()['plan']
            assert v1['version'] == 1 and v1['brief']['session_guide'] == initial['session_guide']
            expect(page.get_by_text('Saved version 1',exact=True)).to_be_visible()
            page.get_by_role('button',name='Back to ideas',exact=True).click()
            expect(feed).to_be_visible()
            assert feed.get_by_role('link',name='View plan',exact=False).all_text_contents() == openings
            page.get_by_role('button',name=initial['title'],exact=True).click()
            for attempt in range(2):
                open_details(page.locator('.agora-plan-editor'))
                page.get_by_role('textbox',name='Change this plan').fill('Five minutes and only paper')
                with page.expect_response('**/family/plans/revise') as response:
                    page.get_by_role('button',name='Update plan',exact=True).click()
                assert response.value.ok and response.value.request.post_data_json['starter'] == {'id':v1['id']}
                expect(page.locator('#plan-title')).to_have_text('A five-minute paper boat')
                expect(page.locator('details').filter(has=page.get_by_text('What changed',exact=True))).to_contain_text('7 min')
                if attempt == 0:
                    page.get_by_role('button',name='Undo last change').click()
                    expect(page.locator('#plan-title')).to_have_text(initial['title'])
                    expect(page.get_by_text('Saved version 1',exact=True)).to_be_visible()
            with page.expect_response('**/family/plans/save') as updated:
                page.get_by_role('button',name='Save changes',exact=True).click()
            v2 = updated.value.json()['plan']
            assert v2['plan_id'] == v1['plan_id'] and v2['version'] == 2 and v2['id'] != v1['id']
            expect(page.get_by_text('Saved version 2',exact=True)).to_be_visible()
            page.get_by_role('button',name='Back to ideas',exact=True).click()
            assert feed.get_by_role('link',name='View plan',exact=False).all_text_contents() == openings
            # In the general composer, no plan was selected. Ambiguity requires choosing the target.
            page.get_by_role('textbox',name='Your topic').fill('We only have five minutes')
            open_details(page.locator('.agora-planning-settings'))
            page.get_by_role('button',name='Suggest openings').click()
            picker = page.get_by_role('region',name='Choose a plan to change')
            expect(picker).to_be_visible()
            with page.expect_response('**/family/plans/revise') as third:
                picker.get_by_role('button',name=initial['title'],exact=True).click()
            assert third.value.ok and third.value.request.post_data_json['starter']['id'] != v1['id']
            expect(page.locator('#plan-title')).to_have_text('A five-minute paper boat')
        with launched(dbpath, False) as (base,key), open_app(pw,base,key) as page:
            with page.expect_response('**/family/plans/open') as reopened:
                page.get_by_role('button',name='A five-minute paper boat',exact=True).click()
            same = reopened.value.json()['plan']
            assert same == v2, 'The reopened plan is not identical to the saved version.'
            expect(page.get_by_text('Saved version 2',exact=True)).to_be_visible()
            page.get_by_text('Ideas for the conversation',exact=True).click()
            expect(page.get_by_text('You’ll need: Paper',exact=True)).to_be_visible()
            if out:
                page.screenshot(path=str(out/'reopened-plan.png'), animations='disabled')
            starts = []
            page.on('request', lambda r: starts.append(r.post_data_json) if r.url == base+'/start' else None)
            with page.expect_response(base+'/start') as start:
                page.get_by_role('button',name='Start together',exact=True).evaluate('(button)=>{button.click(); button.click();}')
            expect(page.locator('#session-topic')).to_have_text('A five-minute paper boat')
            data = start.value.json()
            assert data['session_brief']['saved_plan'] == v2['brief']['saved_plan']
            for field in ('title','opening','session_guide','educational_opportunity'):
                assert data['session_brief'][field] == v2['brief'][field]
            assert len(starts) == 1
            retry = page.request.post(base+'/start',headers={'X-Agora-Key':key},data=starts[0])
            assert retry.ok and retry.json()['session_id'] == data['session_id'], retry.text()
            result = dict(fixture='AUTHORED_TEXT',fresh_browser_and_server=True,selected_candidate=2,
                plan_id=v2['plan_id'],version=v2['version'],session_id=data['session_id'],
                identical_reopen=True,double_click_requests=len(starts),same_session_on_http_retry=True,
                siblings_unchanged=True,undo_before_save=True,opportunity=data['session_brief']['educational_opportunity'])
            page.get_by_role('button',name='End conversation').click()
            expect(page.get_by_role('list',name='Ready to explore')).to_be_visible()
            expect(page.get_by_role('heading',name='My plans')).to_have_count(0)
        result['background_source_correction'] = check_background_invalidation(
            (Path(directory)/'corrected.sqlite').as_posix(), pw)
        result['recording_preview_background_deletion'] = check_background_invalidation(
            (Path(directory)/'deleted.sqlite').as_posix(), pw, voice_preview=True)
        result['planning_first_and_profile'] = check_planning_entry(
            (Path(directory)/'planning-entry.sqlite').as_posix(), pw, out=out)
        result['foreground_event_source'] = 'Headless Edge with dispatched blur and persisted pageshow, separate HTTP writer.'
        print(json.dumps(result))
        if out:
            (out/'result.json').write_text(json.dumps(result, indent=2)+'\n',encoding='utf-8')


def check_planning_entry(path, pw, *, out=None):
    with launched(path, True) as (base, key), open_app(pw, base, key) as page:
        page.set_viewport_size({'width':360, 'height':780})
        feed = page.get_by_role('list', name='Ready to explore')
        # The full card goes to review, and the parent can finish it later.
        feed.get_by_role('link',name='View plan',exact=False).first.click()
        expect(page.get_by_role('region',name='Plan review')).to_be_visible()
        expect(page.locator('#live')).to_be_hidden()
        page.get_by_role('button',name='Back to ideas',exact=True).click()
        in_progress = page.get_by_role('region',name='In progress')
        expect(in_progress).to_be_visible()
        in_progress.get_by_role('button').click()
        expect(page.get_by_role('region',name='Plan review')).to_be_visible()
        page.get_by_role('button',name='Back to ideas',exact=True).click()
        page.get_by_text('More planning options',exact=True).click()
        expect(page.get_by_label('Child’s age')).to_be_visible()
        page.get_by_label('Child’s age').fill('10')
        with page.expect_response('**/family/child-age') as profile:
            page.get_by_role('button',name='Save age').click()
        assert profile.value.ok and profile.value.json()['age'] == 10
        page.get_by_label('Time in minutes').fill('15')
        difficulty = page.get_by_role('combobox',name='Difficulty')
        difficulty.click()
        page.get_by_role('option',name='More challenging').click()
        expect(difficulty).to_contain_text('More challenging')
        expect(difficulty).to_have_css('background-color','rgba(0, 0, 0, 0)')
        expect(page.get_by_label('Time in minutes')).to_have_css('border-top-width','0px')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        if out:
            page.screenshot(path=str(out/'planning-options-360.png'),animations='disabled')
        page.get_by_role('textbox', name='Your topic').fill('Floating boats')
        with page.expect_response('**/companion/reply') as draft_result:
            page.get_by_role('button',name='Create a plan').click()
        assert draft_result.value.ok, draft_result.value.text()
        expect(page.locator('#plan-title')).to_have_text('A heavy boat, a light stone')
        expect(page.locator('#live')).to_be_hidden()
        draft = draft_result.value.json()['starting_choice']
        with page.expect_response('**/family/plans/save') as saved:
            page.get_by_role('button', name='Save for later', exact=True).click()
        persisted = saved.value.json()['plan']
        assert persisted['title'] == draft['title'] and persisted['version'] == 1
        assert persisted['brief']['child_age'] == 10
        assert persisted['brief']['session_guide']['minutes'] == 15
        assert persisted['brief']['plan_preferences']['difficulty'] == 'CHALLENGING'
        text = 'Why does a folded boat carry more than the flat paper?'
        page.get_by_role('button',name='Add a note',exact=True).click()
        page.locator('#note-kind').select_option('PARENT_NOTE')
        page.locator('#note-person').select_option(PILOT_CHILD)
        page.locator('#note-text').fill(text)
        page.get_by_role('button',name='Save note',exact=True).click()
        page.get_by_role('button',name='Family history',exact=True).click()
        page.locator('#timeline .record').filter(has_text=text).click()
        with page.expect_response('**/family/plans/from-source') as history_plan:
            page.get_by_role('button',name='Explore this again',exact=True).click()
        assert history_plan.value.ok
        expect(page.get_by_role('region',name='Plan review')).to_contain_text(text)
        expect(page.locator('#live')).to_be_hidden()
    with launched(path, False) as (base, key), open_app(pw, base, key) as page:
        page.get_by_text('More planning options',exact=True).click()
        expect(page.get_by_label('Child’s age')).to_have_value('10')
        page.get_by_role('button',name=persisted['title'],exact=True).click()
        expect(page.get_by_role('region',name='Plan review')).to_contain_text('15 min')
        expect(page.get_by_role('region',name='Plan review')).to_contain_text('More challenging')
        expect(page.locator('#live')).to_be_hidden()
        page.get_by_role('button',name='Back to ideas',exact=True).click()
        page.set_viewport_size({'width':360, 'height':780})
        page.locator('#family-language').select_option('ko')
        expect(page.locator('html')).to_have_attribute('lang','ko')
        page.get_by_text('주제와 계획 옵션',exact=True).click()
        expect(page.get_by_label('아이 나이')).to_have_value('10')
        expect(page.get_by_role('combobox',name='난이도')).to_be_visible()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        if out:
            page.screenshot(path=str(out/'planning-options-ko-360.png'),animations='disabled')
    return dict(recommendation_opens_review=True, resumes_unsaved_draft=True, generated_plan_requires_review=True,
                original_record_opens_review=True,
                age_survives_restart=True, time_and_difficulty_survive_restart=True, width=360)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path)
    check(parser.parse_args().out)

