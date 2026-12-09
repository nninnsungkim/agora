"""Switch real browser tabs during an authored coaching run and verify the first paint."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
pilot = runpy.run_path(str(ROOT / 'scripts/check-friend-pilot-ui.py'))


@contextmanager
def native_tabs(pw, channel, profile):
    filename = ('Google/Chrome/Application/chrome.exe' if channel == 'chrome' else
                'Microsoft/Edge/Application/msedge.exe')
    install_dirs = [Path(os.environ[key]) for key in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA') if key in os.environ]
    exe = next(path for root in install_dirs if (path := root / filename).is_file())
    process = subprocess.Popen([str(exe), '--headless=new', '--disable-background-networking',
                                '--disable-sync', '--disable-extensions', '--no-first-run',
                                '--no-default-browser-check', '--remote-debugging-port=0',
                                '--user-data-dir=' + str(profile), 'about:blank'],
                               creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        port_file = profile / 'DevToolsActivePort'
        deadline = monotonic() + 15
        while not port_file.is_file() and monotonic() < deadline:
            sleep(.1)
        # Default Playwright sessions emulate focus, even for a background tab.
        endpoint = 'http://127.0.0.1:' + port_file.read_text().splitlines()[0]
        browser = pw.chromium.connect_over_cdp(endpoint, no_defaults=True)
        try:
            yield browser.contexts[0]
        finally:
            browser.new_browser_cdp_session().send('Browser.close')
    finally:
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=5)


def until(page, condition, timeout=30):
    deadline = monotonic() + timeout
    while not condition():
        if monotonic() > deadline:
            raise AssertionError('Timed out waiting for ' + condition.__name__)
        page.wait_for_timeout(100)


def check(channel, lang):
    text = pilot[lang.upper()]
    drafting, release = Event(), Event()

    class Provider(pilot['LocalProvider']):
        def request(self, packet, *, task, **kwargs):
            answer = super().request(packet, task=task, **kwargs)
            if task == 'COACHING' and answer.get('guidance'):
                drafting.set()
                if not release.wait(20):
                    raise AssertionError('Browser did not switch tabs while the draft was in flight.')
            return answer

    with TemporaryDirectory(ignore_cleanup_errors=True) as temp, sync_playwright() as pw:
        directory = Path(temp)
        with native_tabs(pw, channel, directory/'profile') as context, pilot['window'](
                pw, directory/'family.db', guided_pilot=False, spoken_delivery=True,
                provider_factory=lambda: Provider(lang, text), parent_words=text['parent'],
                child_words=text['child'], browser_context=context, width=480) as (page, family, _, _):
            try:
                cover = context.pages[0]
                if lang == 'ko':
                    page.locator('#family-language').select_option('ko')
                pilot['finish_onboarding'](page, 'Sam', 'River')
                page.locator('.agora-topic-host').get_by_role('textbox', name=text['topic_label']).fill(text['topic'])
                page.get_by_role('button', name=text['create_label']).click()
                page.get_by_role('button', name=text['start_label'], exact=True).click()
                page.locator('#recording-assent').check()
                page.locator('#start-recording').click()
                expect(page.locator('#live-tab-tip')).to_be_visible()
                assert page.locator('#live-tab-tip').evaluate('e=>e.scrollWidth<=e.clientWidth+1')
                until(page, drafting.is_set, timeout=45)
                cover.bring_to_front()
                engine = family.rehearsal.engine
                assert page.evaluate('document.hidden')
                until(page, lambda: engine.browser_hidden)
                release.set()
                until(page, lambda: any(r.get('delivery_status')=='BUFFERED' for r in engine.state.display_history))
                row = next(r for r in engine.state.display_history if r.get('delivery_status')=='BUFFERED')
                page.wait_for_timeout(6200)  # Exceed the ordinary five-second paint lease.
                assert row['rendered_at_ms'] is None and row['delivery_status']=='BUFFERED'
                assert family.rehearsal.phase=='live' and not engine.state.controls['paused']
                assert row['guidance']['message']==text['card']
                page.bring_to_front()
                lead = page.locator('#coaching .talking-point-lead').filter(has_text=text['card']).first
                expect(lead).to_be_visible(timeout=10000)
                until(page, lambda: row['rendered_at_ms'] is not None)
                expect(page.locator('#end')).to_be_visible()
                page.locator('#end').click()
                expect(page.locator('#session-review')).to_be_visible()
                print(f"{channel} {lang}: buffered unseen for over 6s; painted after return: {text['card']}", flush=True)
            finally:
                release.set()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('channel', choices=['chrome', 'msedge'])
    parser.add_argument('lang', choices=['en', 'ko'])
    options = parser.parse_args()
    check(options.channel, options.lang)
