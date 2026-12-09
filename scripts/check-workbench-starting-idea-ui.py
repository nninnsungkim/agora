"""Exercise the child composer and concurrent parent edits in Edge with a local provider."""
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright


fixtures = runpy.run_path(str(Path(__file__).with_name('check-workbench-reminders-ui.py')))


def run():
    clock = ['2026-12-05T15:00:00+00:00']
    with TemporaryDirectory() as folder, sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='msedge', headless=True)
        for language in ('en', 'ko'):
            calls = []
            database = Path(folder) / (language + '.db')
            with fixtures['workbench'](database, clock, calls) as (repo, url, grant):
                repo.set_language('workbench-reminders', language)
                context = browser.new_context(viewport={'width':390, 'height':840})
                page = context.new_page()
                korean = language == 'ko'
                offer = '버튼으로 짧은 빗소리를 만들까?' if korean else 'Build a button that plays a rain sound?'
                own = '고양이가 두드리는 북을 만들래.' if korean else 'Make a drum that plays when my cat taps it.'
                secret = 'I want to give them time to experiment.'

                def share(line, version):
                    response = context.request.post(url + '/onboarding/save', headers={'X-Agora-Key':'a'*32},
                        data={'version':version, 'child_id':'maya', 'observation':'Yesterday we drew a ticket.',
                              'parent_wish':secret, 'remember':False, 'shared_idea':line})
                    assert response.ok, response.text()
                    return response.json()['version']

                version = share(offer, 0)
                fixtures['go'](page, url, grant, clock[0])
                starting = page.locator('[data-starting-idea]')
                expect(starting.get_by_text(offer, exact=True)).to_be_visible()
                expect(page.get_by_text(secret, exact=True)).to_have_count(0)
                box = page.get_by_role('textbox', name='뭘 만들고 싶어?' if korean else 'What would you like to make?')
                send = page.get_by_role('button', name='보내기' if korean else 'Send', exact=True)
                choose = page.get_by_role('button', name='이 아이디어로 써 보기' if korean else 'Use this idea')
                expect(box).to_be_empty()
                expect(send).to_be_disabled()
                choose.click()
                expect(box).to_have_value(offer)
                if korean:
                    # Parent removes the idea while the child is writing. Their revised words stay local.
                    box.fill(own)
                    share('', version)
                    page.evaluate("window.dispatchEvent(new Event('focus'))")
                    keep = page.get_by_role('button', name='내 말로 계속할래')
                    expect(keep).to_be_visible()
                    expect(send).to_be_disabled()
                    expect(box).to_have_value(own)
                    keep.click()
                else:
                    # With an untouched copy, a withdrawn offer also disappears from the input.
                    share('', version)
                    page.evaluate("window.dispatchEvent(new Event('focus'))")
                    expect(box).to_be_empty()
                    box.fill(own)
                assert not calls
                send.click()
                expect(page.locator('.workbench-chat').get_by_text(own, exact=True)).to_be_visible()
                expect(page.get_by_role('button', name='실행해 보기' if korean else 'Try it')).to_be_visible()
                assert [text for _, text in calls] == [own]
                page.get_by_role('button', name='새 프로젝트' if korean else 'New project', exact=True).click()
                expect(starting).to_have_count(0)
                expect(box).to_be_empty()
                fixtures['narrow'](page)
                context.close()
            with fixtures['workbench'](database, clock, calls) as (_, url, grant):
                context = browser.new_context(viewport={'width':390, 'height':840})
                page = context.new_page()
                fixtures['go'](page, url, grant, clock[0])
                expect(page.locator('.workbench-chat').get_by_text(own, exact=True)).to_be_visible()
                expect(page.locator('[data-starting-idea]')).to_have_count(0)
                fixtures['narrow'](page)
                assert len(calls) == 1
                context.close()
        browser.close()
    print('PASS: English/Korean stale-copy and edited-draft handling, explicit send, restart, 390px, local fixture.')


if __name__ == '__main__':
    run()
