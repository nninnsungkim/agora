"""Exercise the two planning journeys in real Edge, with authored replies and no outbound calls."""
from argparse import ArgumentParser
from contextlib import closing, contextmanager
from multiprocessing import get_context
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlsplit
import json
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from playwright.sync_api import expect, sync_playwright
from src.family.companion import CompanionPilot
from src.family.companion_fixture import PILOT_CHILD, PILOT_FAMILY, seed_companion_fixture
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from src.soniox_live import SonioxLiveSpeech
from tests.test_soniox_live import Socket


class AuthoredPlanner:
    mode = 'AUTHORED_FIXTURE'
    model = 'fixture'

    def __init__(self, log):
        self.log = log

    def request(self, packet, **options):
        task = options['task']
        turns = packet.get('planning_dialogue', packet.get('turns', []))
        with self.log.open('a', encoding='utf-8') as f:
            f.write(json.dumps(dict(task=task, roles=[t['role'] for t in turns],
                                    model=options.get('model'), effort=options.get('reasoning_effort'))) + '\n')
        ko = packet.get('language') == 'ko'
        if task == 'PLANNING_DIALOGUE':
            return dict(reply='둘이 다른 규칙을 골라도 괜찮을까요?' if ko else
                        'Would you like to hear what happened first, or try out two rules?',
                        plan_requested=False)
        assert task == 'PLANNING_FINAL' and turns and options['model'] == 'gpt-6.2-astra'
        revised = 'previous_invitation' in packet
        title = ('점심시간에 있었던 일' if ko else 'What happened at lunch?') if revised else (
            '마지막 빈자리' if ko else 'One seat left')
        fields = options['output_schema']['properties']['candidates']['items']['properties']
        row = dict(title=title, opening='빈자리 하나를 누구에게 줄까?' if ko else 'Who gets the last seat?',
            educational_opportunity='기다린 아이도 뒤늦게 온 친구도 받아들일 만한 규칙을 함께 찾아봐요.' if ko else 'Choose a rule that works for both people.',
            session_guide=dict(minutes=8, materials=[], explore='이번엔 부모님이 기다리던 아이가 되어 보세요. 자리를 바꿔도 같은 규칙이 공평할까요?' if ko else
                'Trade places and see whether you would keep the same rule.',
                wrap_up='둘이 남기고 싶은 규칙을 골라 봐.' if ko else 'Pick one rule you would keep.'),
            topics=['급식' if ko else 'Lunch'], inquiry_routes=[
                dict(kind='QUESTION', opening='누가 먼저였어?' if ko else 'Who got there first?',
                     when='기다린 사람을 짚을 때' if ko else 'When someone mentions the line',
                     next='친구라면 달라질까?' if ko else 'Would it change for a friend?',
                     skip_when='이미 순서를 정했을 때' if ko else 'They have settled this.'),
                dict(kind='ACTION', opening='역할을 바꿔 보자.' if ko else 'Try swapping seats.',
                     when='다른 자리를 떠올릴 때' if ko else 'They consider the other seat.',
                     next='새 규칙을 한 번 써 보자.' if ko else 'Try out your new rule.',
                     skip_when='새 주제로 옮겼을 때' if ko else 'They move on.')])
        if 'reading_ids' in fields: row['reading_ids'] = []
        if 'edit_scope' in fields: row['edit_scope'] = 'PLAN'
        return dict(candidates=[row])


def serve(directory, language, first, key, ready, stopped):
    directory = Path(directory)
    with closing(Repository('sqlite:///' + (directory/'family.sqlite').as_posix(), initialize=True)) as repo:
        speech = SonioxLiveSpeech(key='fixture', allow_paid_api=True, audio_enabled=True, connector=lambda *a, **kw: Socket())
        with closing(FamilyService(repo, PILOT_FAMILY, family_voice=True, transcribe=speech)) as family:
            if first:
                seed_companion_fixture(family)
                repo.set_language(PILOT_FAMILY, language)
            family.companion = CompanionPilot(family, PILOT_CHILD)
            family.rehearsal.session_starters.provider = AuthoredPlanner(directory/'requests.jsonl')
            with create_server('127.0.0.1', 0, key, family.rehearsal) as server:
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                ready.send(server.server_port)
                ready.close()
                stopped.wait(180)
                server.shutdown()
                thread.join(3)


@contextmanager
def window(pw, directory, language, width, first=False, allow_family_start=False):
    ctx = get_context('spawn')
    parent, child = ctx.Pipe(duplex=False)
    stopped, key = ctx.Event(), token_hex(16)
    proc = ctx.Process(target=serve, args=(directory,language,first,key,child,stopped))
    proc.start()
    child.close()
    try:
        assert parent.poll(25), 'Server failed to start'
        url = 'http://127.0.0.1:' + str(parent.recv())
        browser = pw.chromium.launch(channel='msedge', headless=True)
        try:
            page = browser.new_page(viewport=dict(width=width,height=850))
            page.set_default_timeout(10000)
            errors, outside, starts = [], [], []
            def local(route):
                if route.request.url.startswith(url+'/'):
                    route.continue_()
                else:
                    outside.append(route.request.url.partition('?')[0])
                    route.abort()
            page.route('http**/*',local)
            if allow_family_start:
                mic = runpy.run_path(str(ROOT/'scripts/check-family-voice-ui.py'))['MIC']
                def synthetic_microphone(route):
                    source = (ROOT/'web/library-audio.js').read_text(encoding='utf-8')
                    route.fulfill(content_type='text/javascript',body=source.replace(
                        'export class BrowserMicrophone', 'class DeviceMicrophone') + mic)
                page.route('**/library-audio.js', synthetic_microphone)
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.on('request',lambda req:starts.append(req.method) if urlsplit(req.url).path in ('/recording/start','/start') else None)
            page.add_init_script("""window.__micOpens=0; navigator.mediaDevices.getUserMedia=async () => {
                window.__micOpens++; throw new DOMException('Permission denied','NotAllowedError'); };""")
            page.add_init_script("""window.planningClicks=[]; document.addEventListener('click', e => {
                const b=e.target.closest('button'); if (b) window.planningClicks.push([b.innerText,b.getAttribute('aria-disabled')]);
            },true);""")
            page.goto(url+'/library?companion=1#local-key='+key,wait_until='domcontentloaded',timeout=30000)
            expect(page.locator('[data-action=start-scratch]')).to_be_visible(timeout=20000)
            try:
                yield page
            except Exception:
                print('Local browser state:', page.locator('main').inner_text()[-2000:], errors,
                      page.evaluate('window.planningClicks.slice(-8)'), flush=True)
                raise
            assert not errors and not outside, (errors,outside)
            assert len(starts) == int(allow_family_start), starts
        finally:
            browser.close()
    finally:
        parent.close()
        stopped.set()
        proc.join(12)
        if proc.is_alive():
            proc.terminate()
            proc.join(5)
        assert proc.exitcode == 0, proc.exitcode


def act(page, name):
    return page.locator(f'[data-action="{name}"]:visible')


def small_screen(page):
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1'), 'Horizontal overflow'


def enter(page, message):
    field = page.locator('#planning-parent-turn')
    if not field.is_visible():
        act(page,'type').click()
    expect(field).to_be_visible()
    field.fill(message)
    with page.expect_response('**/family/planning/turn') as received:
        field.press('Enter')
    assert received.value.ok, received.value.text()
    expect(page.locator('.agora-planning-turns')).to_contain_text(message)


def check_selected_catalog(pw, directory, language, width):
    ko = language == 'ko'
    opening = ('급식 줄에 서 있으면 언제부터 네 점심시간 같아?' if ko else
               'You are the ferry captain today. What would make you wait?')
    requested_minutes = 9
    with window(pw, directory, language, width, first=True) as page:
        if ko:
            filt = page.locator('.agora-feed-filter')
            filt.locator('summary').click()
            filt.get_by_role('textbox').fill('학교')
            act(page,'apply-feed').click()
        lane = 'today' if ko else 'topic'
        choices = page.locator(f'.agora-feed-row[data-row-id="{lane}"] [data-action="choose-session"]')
        second = choices.nth(1)
        expect(second).to_be_visible()
        first_work = choices.first.get_attribute('data-catalog-id')
        work = second.get_attribute('data-catalog-id')
        assert work and first_work != work
        title = second.locator('strong').inner_text()
        with page.expect_response('**/family/planning/open') as selected:
            second.click()
        assert selected.value.ok, selected.value.text()
        selection = selected.value.request.post_data_json
        revision = selection['catalog_revision']
        assert revision
        act(page,'use-original').click()
        expect(page.locator('#plan-title')).to_have_text(title)
        if ko:
            # The second school recommendation has two distinct authored intents.
            assert work == 'AG053'
            alternate = page.locator('.agora-plan-detail').get_by_role('button', name='다른 방향', exact=False)
            alternate.click()
            expect(page.locator('#plan-title')).not_to_have_text(title)
        chosen_title = page.locator('#plan-title').inner_text()
        editor = page.locator('.agora-plan-editor')
        def expand(details):
            if details.get_attribute('open') is None:
                details.locator(':scope > summary').click()
        expand(editor)
        # Select the immediate details containing the exact-opening field.
        line = editor.locator('details').filter(has=page.get_by_role('button',name=
            '이 문장 쓰기' if ko else 'Use this wording',include_hidden=True))
        expand(line)
        line.get_by_role('textbox').fill(opening)
        with page.expect_response('**/family/plans/revise') as first_edit:
            line.get_by_role('button').click()
        assert first_edit.value.ok, first_edit.value.text()
        expect(page.locator('#plan-opening')).to_have_text(opening)
        expand(editor)
        duration = editor.locator('details').filter(has=page.get_by_text(
            '시간과 난이도' if ko else 'Time and difficulty',exact=True))
        expand(duration)
        duration.get_by_role('textbox').fill(str(requested_minutes))
        with page.expect_response('**/family/plans/revise') as second_edit:
            editor.get_by_role('button',name='이렇게 바꾸기' if ko else 'Update plan', exact=True).click()
        assert second_edit.value.ok, second_edit.value.text()
        edited = second_edit.value.json()['choices'][0]['brief']
        assert edited['catalog_id'] == work and edited['catalog_revision'] == revision
        assert edited['session_guide']['minutes'] == requested_minutes
        selector = work + ('-listen-ko' if ko else '')
        assert edited['catalog_selector'] == selector
        with page.expect_response('**/family/plans/save') as response:
            page.get_by_role('button',name='계획 저장' if ko else 'Save for later',exact=True).click()
        assert response.value.ok, response.value.text()
        saved = response.value.json()['plan']
        assert saved['brief']['catalog_selector'] == selector
        small_screen(page)
        assert page.evaluate('window.__micOpens') == 0
    with window(pw, directory, language, width, allow_family_start=True) as page:
        with page.expect_response('**/family/plans/open') as loaded:
            page.locator('section[aria-labelledby=agora-saved-title]').get_by_role('button',name=chosen_title,exact=True).click()
        assert loaded.value.json()['plan'] == saved
        expect(page.locator('#plan-opening')).to_have_text(opening)
        page.get_by_role('button',name='함께 시작' if ko else 'Start together',exact=True).click()
        expect(page.locator('#recording-assent:visible, #choose-recording-settings:visible')).to_have_count(1)
        pref = page.get_by_role('button',name='받아쓰기만 유지하기' if ko else 'Keep transcription only',exact=True)
        if pref.is_visible():
            pref.click()
        expect(page.locator('#recording-assent')).not_to_be_checked()
        page.locator('#recording-assent').check()
        with page.expect_response(lambda r:urlsplit(r.url).path in ('/recording/start','/start')) as started:
            page.locator('#start-recording').click()
        assert started.value.ok, started.value.text()
        live = started.value.json()['session_brief']
        for field in ('catalog_id','catalog_selector','catalog_revision','content_revision','saved_plan',
                      'session_guide','title','opening'):
            assert live[field] == saved['brief'][field], field
        expect(page.locator('#recording-indicator')).to_have_text('녹음 중' if ko else 'Recording')
        small_screen(page)
        page.locator('#end').click()
    assert not (directory/'requests.jsonl').exists(), 'Explicit edits invoked the model'
    return dict(language=language,width=width,first_work=first_work,chosen_position=2,
                lane=lane,selected_title=title,started_title=chosen_title,public_selector=selector,
                catalog_id=work,catalog_revision=revision,opening=opening,minutes=requested_minutes,
                edited_content_revision=live['content_revision'],reopened_saved_version=saved['version'],
                actual_process_and_browser_restart=True,explicit_family_start_count=1,
                provider_requests=0,audio='SYNTHETIC_LOCAL')


def check(pw, directory, lang, width, out):
    ko = lang == 'ko'
    msg = '급식 시간에 친구 자리를 맡아주는 이야기를 하고 싶어.' if ko else 'My child saved her friend a seat at lunch.'
    correction = '훈계는 싫어. 먼저 무슨 일이 있었는지 듣고 싶어.' if ko else 'Skip the lecture. I want to hear what happened first.'
    with window(pw, directory, lang, width, first=True) as page:
        page.locator('.agora-session').first.click()
        expect(page.locator('[data-planning-mode=selected]')).to_be_visible()
        act(page,'use-original').click()
        expect(page.locator('#plan-opening')).to_be_visible()
        assert not (directory/'requests.jsonl').exists(), 'Catalog original caused a model request'
        small_screen(page)
        page.reload()
        act(page,'start-scratch').click()
        expect(page.locator('[data-planning-mode=scratch]')).to_be_visible()
        assert page.evaluate('window.__micOpens') == 0
        enter(page, msg)
        small_screen(page)
    with window(pw, directory, lang, width) as page:
        page.locator('[data-draft-id]').filter(has_text=msg).click()
        expect(page.locator('.agora-planning-turns')).to_contain_text(msg)
        assert page.evaluate('window.__micOpens') == 0
        enter(page, correction)
        with page.expect_response('**/family/planning/finish') as result:
            act(page,'finish').click()
        assert result.value.ok, result.value.text()
        draft = result.value.json()
        expect(page.locator('#plan-opening')).to_be_visible()
        expect(page.locator('#plan-title')).to_contain_text('마지막 빈자리' if ko else 'One seat left')
        small_screen(page)
        page.screenshot(path=str(out/(lang+'-review.png')),animations='disabled')
        assert draft['saved']['version'] == 1
        assert page.evaluate('window.__micOpens') == 0
    with window(pw, directory, lang, width) as page:
        title = draft['choice']['brief']['title']
        page.locator('section[aria-labelledby=agora-saved-title]').get_by_role('button',name=title,exact=True).click()
        expect(page.locator('#plan-title')).to_have_text(title)
        with page.expect_response('**/family/planning/open') as back:
            act(page,'reopen-planning').click()
        assert back.value.ok, back.value.text()
        expect(page.locator('.agora-planning-turns')).to_contain_text(correction)
        expect(page.locator('[data-planning-mode]')).to_be_visible()
        enter(page, '이번엔 아이가 겪은 일부터.' if ko else 'This time, start with her own experience.')
        act(page,'finish').click()
        new_title = '점심시간에 있었던 일' if ko else 'What happened at lunch?'
        expect(page.locator('#plan-title')).to_have_text(new_title)
        undo = page.get_by_role('button',name='마지막 수정 되돌리기' if ko else 'Undo last change',exact=True)
        undo.click()
        expect(page.locator('#plan-title')).to_have_text(title)
        act(page,'reopen-planning').click()
        enter(page, '경험부터 이야기하고 마지막에 규칙을 골라 볼래.' if ko else
              'Start with her experience, then let her choose a rule at the end.')
        act(page,'finish').click()
        expect(page.locator('#plan-title')).to_have_text(new_title)
        save = page.get_by_role('button',name='수정 사항 저장' if ko else 'Save changes',exact=True)
        with page.expect_response('**/family/plans/save') as saved:
            save.click()
        assert saved.value.ok, saved.value.text()
        updated = saved.value.json()['plan']
        assert updated['version'] == 2 and updated['plan_id'] == draft['saved']['plan_id']
        small_screen(page)
    with window(pw, directory, lang, width, allow_family_start=True) as page:
        with page.expect_response('**/family/plans/open') as reopened:
            page.locator('section[aria-labelledby=agora-saved-title]').get_by_role('button',name=new_title,exact=True).click()
        assert reopened.value.json()['plan'] == updated
        page.get_by_role('button',name='함께 시작' if ko else 'Start together',exact=True).click()
        preference = page.get_by_role('button',name='받아쓰기만 유지하기' if ko else 'Keep transcription only',exact=True)
        if preference.is_visible():
            preference.click()
        else:
            expect(page.locator('#recording-assent:visible, #choose-recording-settings:visible')).to_have_count(1)
            if preference.is_visible(): preference.click()
        expect(page.locator('#recording-assent')).to_be_visible()
        expect(page.locator('#recording-assent')).not_to_be_checked()
        expect(page.locator('#plan-title:visible, #companion-recording-title:visible')).to_have_text(new_title)
        assert page.evaluate('window.__micOpens') == 0
        page.locator('#recording-assent').check()
        with page.expect_response(lambda r:urlsplit(r.url).path in ('/recording/start','/start')) as started:
            page.locator('#start-recording').click()
        assert started.value.ok, started.value.text()
        live = started.value.json()
        assert live['session_brief']['saved_plan'] == updated['brief']['saved_plan']
        for key in ('title','opening','session_guide','educational_opportunity'):
            assert live['session_brief'][key] == updated['brief'][key], key
        page.locator('#end').click()
    requests = [json.loads(s) for s in (directory/'requests.jsonl').read_text(encoding='utf-8').splitlines()]
    assert [r['task'] for r in requests].count('PLANNING_FINAL') == 3, requests
    assert any(r['task']=='PLANNING_FINAL' and r['roles'].count('parent')==2 for r in requests), requests
    return dict(language=lang, width=width, saved_title=title, draft_reopened_after_process_restart=True,
                catalog_original_calls=0, final_generation_calls=3, undo=True, saved_version=updated['version'],
                same_saved_plan_on_fresh_server=True, recording_setup_opened=True,
                explicit_family_start_count=1, live_received_saved_version=updated['version'],
                hardware_mic_opens=0, requests=requests)


if __name__ == '__main__':
    parser = ArgumentParser()
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--catalog-selected', action='store_true')
    args = parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory() as temporary, sync_playwright() as pw:
        results = []
        for language, width in [('en',1280),('ko',360)]:
            directory = Path(temporary)/language
            directory.mkdir()
            result = check_selected_catalog(pw,directory,language,width) if args.catalog_selected else check(
                pw,directory,language,width,args.out)
            results.append(result)
    (args.out/'edge.json').write_text(json.dumps(results,ensure_ascii=False, indent=2),encoding='utf-8')
    print('Passed both local Edge journeys. No remote requests.')
