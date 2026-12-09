"""Run the workbench reminder lifecycle in Edge with a deterministic local clock."""
from contextlib import ExitStack, closing, contextmanager
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright
from scripts.desktop.rehearsal import SampleWorkbench
from src.family.repository import Repository
from src.family.service import FamilyService
from src.family.workbench import Workbench
from src.iphone_experiment import create_server


class RehearsalProjects(SampleWorkbench):
    def __init__(self, calls):
        self.calls = calls

    def new_connection(self):
        return RehearsalProjects(self.calls)

    def run(self, chat, text, *args):
        self.calls.append((chat,text))
        return super().run(chat,text,*args)


@contextmanager
def workbench(database, clock, calls):
    with ExitStack() as stack:
        repo = stack.enter_context(closing(Repository('sqlite:///'+database.as_posix(),initialize=True)))
        family = stack.enter_context(closing(FamilyService(repo,'workbench-reminders')))
        if not repo.status(family.family_id)['consent']:
            family.onboard(dict(context_consent_active=True,parent_name='Casey',child_name='Maya',child_id='maya'))
        bench = Workbench(family,RehearsalProjects(calls),max_turns=8,reminder_clock=lambda:clock[0])
        server = stack.enter_context(create_server('127.0.0.1',0,'a'*32,family.rehearsal,workbench=bench))
        thread = Thread(target=server.serve_forever,daemon=True)
        thread.start()
        stack.callback(thread.join,4)
        stack.callback(server.shutdown)
        grant = bench.open('maya')['grant']
        yield repo, f'http://127.0.0.1:{server.server_port}/workbench', grant


def go(page, url, grant, when):
    origin = url.rsplit('/',1)[0]
    page.route('**/*',lambda route:route.continue_() if route.request.url.startswith(origin+'/') else route.abort())
    page.on('response',lambda response:print(response.status,urlsplit(response.url).path,file=sys.stderr)
        if response.status >= 400 else None)
    page.add_init_script("""if (window === top) {
      const Native = Date;
      let clock = Native.now();
      window.setTestTime = when => { clock = Native.parse(when); };
      window.Date = new Proxy(Native, {
        construct(target, args) { return new target(...(args.length ? args : [clock])); },
        get(target, field) { return field === 'now' ? () => clock : target[field]; },
        apply() { return new Native(clock).toString(); }
      });
    }""")
    page.goto(url+'#'+grant)
    page.evaluate('value => window.setTestTime(value)',when)


def send(page, note):
    page.get_by_role('textbox',name='What would you like to make?').fill(note)
    page.get_by_role('button',name='Send',exact=True).click()


def play(page, title, button, output):
    frame = page.frame_locator(f'iframe[title="{title}"]')
    try:
        frame.get_by_role('button',name=button,exact=True).press('Space',timeout=12000)
    except Exception:
        print(page.locator('#workbench').inner_text()[:2500],file=sys.stderr)
        raise
    expect(frame.locator('#result')).to_have_text(output)


def narrow(page):
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')


def wait_for_page(page, expression, timeout=10):
    # Page.wait_for_function evaluates a string inside the page's strict CSP.
    deadline = monotonic() + timeout
    while not page.evaluate(expression):
        if monotonic() >= deadline:
            raise AssertionError(expression)
        sleep(.1)


def run():
    clock = ['2026-12-03T20:00:00+00:00']
    calls = []
    original = 'Remind me tomorrow at 4 pm to play both rain notes.'
    unused = 'Maybe it should count how many buses cross.'
    with TemporaryDirectory() as folder, sync_playwright() as playwright:
        db = Path(folder)/'workbench.db'
        browser = playwright.chromium.launch(channel='msedge',headless=True)
        with workbench(db,clock,calls) as (_,url,grant):
            context = browser.new_context(viewport=dict(width=420,height=850),timezone_id='America/New_York')
            page = context.new_page()
            go(page,url,grant,clock[0])
            send(page,'Build rain keys.')
            page.get_by_role('button',name='Project',exact=True).click()
            play(page,'Rain keys','Play rain','440 Hz')
            frame = page.locator('iframe[title="Rain keys"]')
            first_edition = frame.get_attribute('src')
            page.get_by_role('button',name='Conversation',exact=True).click()
            send(page,'Use a lower note.')
            page.get_by_role('button',name='Project',exact=True).click()
            expect(frame).not_to_have_attribute('src',first_edition,timeout=12000)
            play(page,'Rain keys','Play rain','220 Hz')
            page.get_by_role('button',name='Conversation',exact=True).click()
            page.get_by_role('textbox',name='What would you like to make?').fill(original)
            page.get_by_role('button',name='Set a reminder',exact=True).click()
            form=page.locator('[data-reminder-editor]')
            expect(form.get_by_label('Day')).to_have_value('2026-12-04')
            expect(form.get_by_label('Time')).to_have_value('16:00')
            expect(form.get_by_role('textbox',name='What do you want to come back to?')).to_have_value(original)
            form.get_by_role('button',name='Version 1 · Rain keys').click()
            with page.expect_response('**/reminders/save') as saved:
                form.get_by_role('button',name='Save reminder').click()
            assert saved.value.ok, saved.value.text()
            expect(page.get_by_text(original,exact=True)).to_be_visible()
            narrow(page)
            expect(page.get_by_role('textbox',name='What would you like to make?')).to_have_value('')
            assert len(calls)==2
            with page.expect_response('**/chat/new'):
                page.get_by_role('button',name='New project',exact=True).click()
            send(page,'Build a bridge counter.')
            page.get_by_role('button',name='Project',exact=True).click()
            play(page,'Bridge counter','Count','8')
            context.close()

        clock[0]='2026-12-05T02:05:00+00:00'
        with workbench(db,clock,calls) as (repo,url,grant):
            repo.set_language('workbench-reminders','ko')
            context = browser.new_context(viewport=dict(width=420,height=850),timezone_id='America/New_York')
            page = context.new_page()
            go(page,url,grant,clock[0])
            page.get_by_role('button',name='Build a bridge counter.',exact=True).click()
            expect(page.locator('.workbench-chat').get_by_text('Build a bridge counter.',exact=True)).to_be_visible()
            expect(page.get_by_role('heading',name='내일 이 작품을 한 번 더 열어볼래?')).to_be_visible()
            composer = page.get_by_role('textbox',name='뭘 만들고 싶어?')
            composer.fill(unused)
            expect(composer).to_have_value(unused)
            notice=page.locator('[data-reminder-notice]')
            expect(page.get_by_role('button',name='부탁해 둔 일')).to_be_visible(timeout=9000)
            expect(notice).to_have_count(0)

            clock[0]='2026-12-05T13:00:00+00:00'
            page.evaluate('value => window.setTestTime(value)',clock[0])
            expect(notice.get_by_text(original,exact=True)).to_be_visible(timeout=10000)
            expect(notice.get_by_role('heading',name='지금 두 판을 열어볼래?')).to_be_visible()
            expect(composer).to_have_value(unused)
            narrow(page)
            other=context.new_page()
            go(other,url,grant,clock[0])
            expect(other.get_by_role('button',name='부탁해 둔 일')).to_be_visible(timeout=9000)
            expect(other.locator('[data-reminder-notice]')).to_have_count(0)
            other.close()
            page.bring_to_front()

            notice.get_by_role('button',name='나중에 알려줘',exact=True).click()
            form=page.locator('[data-reminder-editor]')
            form.get_by_label('날짜').fill('2026-12-05')
            form.get_by_label('시각').fill('08:15')
            with page.expect_response('**/reminders/snooze') as snooze:
                form.get_by_role('button',name='이때 알려줘').click()
            assert snooze.value.ok, snooze.value.text()
            expect(notice).to_have_count(0)
            clock[0]='2026-12-05T13:15:00+00:00'
            page.evaluate('value => window.setTestTime(value)',clock[0])
            expect(notice.get_by_text(original,exact=True)).to_be_visible(timeout=10000)
            notice.get_by_role('button',name='두 판 열기').click()
            expect(page.get_by_role('button',name='알림에 담은 2번째 판')).to_be_visible()
            play(page,'Rain keys','Play rain','220 Hz')
            page.get_by_role('button',name='알림에 담은 2번째 판').click()
            play(page,'Rain keys','Play rain','440 Hz')
            page.get_by_role('button',name='Build a bridge counter.',exact=True).click()
            expect(composer).to_have_value(unused)
            assert len(calls)==3
            expect(notice).to_have_count(0)
            for index, note in enumerate(('다리 위에 버스를 한 대 올려 보기','버스 두 대가 지나가는 모습 보기','다리 길이를 바꿔 보기')):
                page.locator('.workbench-chat').get_by_role('button',name='나중에 알려줘',exact=True).click()
                form = page.locator('[data-reminder-editor]')
                form.get_by_label('다시 해 보고 싶은 일').fill(note)
                form.get_by_label('날짜').fill('2026-12-05')
                form.get_by_label('시각').fill(f'08:{30+index*10}')
                form.get_by_role('button',name='이때 알려줘').click()
                expect(page.get_by_text(note,exact=True)).to_be_visible()
            first = page.get_by_role('article').filter(has_text='다리 위에 버스를 한 대 올려 보기')
            first.get_by_role('button',name='이번엔 넘기기',exact=True).click()
            expect(first).to_have_count(0)
            page.get_by_role('button',name='이 작품 알림 끄기',exact=True).first.click()
            expect(page.get_by_role('button',name='부탁해 둔 일')).to_have_count(0)
            expect(composer).to_have_value(unused)
            assert len(calls)==3
            narrow(page)
            context.close()
        browser.close()
    print(json.dumps(dict(browser='Edge',languages=['en','ko'],width=420,persisted_across_restart=True,
        quiet_deferral=True,duplicate_notices=0,snoozed_delivery=True,restored_editions=[220,440],
        draft_preserved=True,skip_and_project_off=True,sample_project_turns=len(calls),extra_project_turns=0,paid_requests=0)))


def check_in_run():
    clock = ['2026-12-03T20:00:00+00:00']
    calls = []
    with TemporaryDirectory() as folder, sync_playwright() as playwright:
        db = Path(folder)/'check-in.db'
        browser = playwright.chromium.launch(channel='msedge',headless=True)
        with workbench(db,clock,calls) as (_,url,grant):
            context = browser.new_context(viewport=dict(width=420,height=850),timezone_id='America/New_York')
            context.grant_permissions(['notifications'],origin=url.rsplit('/',1)[0])
            context.add_init_script("""if (window === top) {
              const native = window.Notification;
              window.notificationCalls = [];
              window.Notification = class extends native {
                constructor(title, options) {
                  super(title, options);
                  window.notificationCalls.push({title,body: options.body});
                }
              };
            }""")
            page = context.new_page()
            go(page,url,grant,clock[0])
            offer = page.locator('[data-project-check-in]')
            send(page,'Build rain keys.')
            page.get_by_role('button',name='Project',exact=True).click()
            frame = page.locator('iframe[title="Rain keys"]')
            expect(frame).to_be_visible()
            expect(offer).to_have_count(0)
            play(page,'Rain keys','Play rain','440 Hz')
            expect(offer.get_by_role('heading',name='Want to give it another try tomorrow?')).to_be_visible()
            expect(page.get_by_role('button',name='My reminders')).to_have_count(0)
            first = frame.get_attribute('src')
            page.get_by_role('button',name='Conversation',exact=True).click()
            send(page,'Use a lower note.')
            page.get_by_role('button',name='Project',exact=True).click()
            expect(frame).not_to_have_attribute('src',first,timeout=12000)
            play(page,'Rain keys','Play rain','220 Hz')
            expect(offer.get_by_role('heading',name='Want to try the two versions side by side?')).to_be_visible()
            with page.expect_response('**/reminders/save') as saved:
                offer.get_by_role('button',name='Remind me tomorrow at 3:00 PM').click()
            assert saved.value.ok, saved.value.text()
            assert len(saved.value.request.post_data_json['preview_ids']) == 2
            expect(offer).to_have_count(0)
            expect(page.get_by_text('I’ll remind you then.',exact=False)).to_be_visible()
            assert page.evaluate('notificationCalls.length') == 0
            page.get_by_role('button',name='Turn on Windows alerts').click()
            expect(page.get_by_role('button',name='Turn off Windows alerts')).to_be_visible()
            other = context.new_page()
            for tab in (page,other):
                context.new_cdp_session(tab).send('Emulation.setFocusEmulationEnabled',{'enabled':False})
            other.bring_to_front()
            wait_for_page(page,'() => document.hidden || !document.hasFocus()')
            clock[0]='2026-12-04T20:00:00+00:00'
            page.evaluate('value => window.setTestTime(value)',clock[0])
            wait_for_page(page,'() => notificationCalls.length === 1',timeout=12)
            assert page.evaluate('notificationCalls') == [dict(title='Agora',body='Ready to pick up where you left off?')]
            page.bring_to_front()
            notice = page.locator('[data-reminder-notice]')
            expect(notice.get_by_role('heading',name='Want to try both versions now?')).to_be_visible()
            notice.get_by_role('button',name='Open both versions').click()
            expect(page.get_by_role('button',name='Open linked version 2')).to_be_visible()
            play(page,'Rain keys','Play rain','440 Hz')
            page.get_by_role('button',name='Open linked version 2').click()
            play(page,'Rain keys','Play rain','220 Hz')
            assert len(calls)==2 and page.evaluate('notificationCalls.length') == 1
            narrow(page)
            context.close()
        browser.close()
    print(json.dumps(dict(companion_prompt=True,explicit_confirmation=True,background_notification_calls=1,
        private_notification_text=True,opened_editions=[440,220],additional_codex_requests=0)))


if __name__=='__main__':
    run()
    check_in_run()
