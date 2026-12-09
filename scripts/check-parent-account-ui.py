"""Exercise both languages of the parent account UI on an isolated loopback gateway."""
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from src.beta_gateway import create_beta_server


def narrow(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "Form overflows a narrow window"


def lifecycle(browser, origin, korean):
    email = ('ko' if korean else 'en') + '@example.invalid'
    password, replacement = token_urlsafe(), token_urlsafe()
    context = browser.new_context(viewport={'width': 360, 'height': 760})
    page = context.new_page()
    page.goto(origin)
    if korean:
        page.get_by_role('button', name='한국어').click()
    button = lambda english, ko: page.get_by_role('button', name=ko if korean else english, exact=True)
    button('Create a parent account', '부모 계정 만들기').click()
    page.locator('[name=email]').fill(email)
    page.locator('[name=password]').fill(password)
    button('Create account', '계정 만들기').click()
    code = page.locator('code')
    expect(code).to_be_visible()
    original = code.inner_text()
    assert original and len(original) >= 20
    narrow(page)
    button('I saved the code. Open Agora', '코드를 보관했어요 · 가족 공간 열기').click()
    expect(page.get_by_role('heading', name='우리 가족 공간 만들기' if korean else 'Set up your family space')).to_be_visible()
    narrow(page)
    page.locator('#parent-account').click()
    button('Sign out of this device', '이 기기에서 로그아웃').click()
    button('Forgot password?', '비밀번호를 잊으셨나요?').click()
    page.locator('[name=email]').fill(email)
    page.locator('[name=recovery-code]').fill(original)
    page.locator('[name=password]').fill(replacement)
    button('Set new password', '비밀번호 바꾸기').click()
    expect(code).to_be_visible()
    assert code.inner_text() != original
    narrow(page)
    button('I saved the code. Open Agora', '코드를 보관했어요 · 가족 공간 열기').click()
    page.locator('#parent-account').click()
    other = context.new_page()
    other.goto(origin)
    expect(other.locator('#parent-account')).to_be_visible()
    page.once('dialog', lambda dialog: dialog.accept())
    button('Sign out of all devices', '모든 기기에서 로그아웃').click()
    expect(other).to_have_url(origin + '/account' + ('#ko' if korean else ''))
    page.locator('[name=email]').fill(email)
    page.locator('[name=password]').fill(password)
    button('Sign in', '로그인').click()
    expect(page.get_by_role('alert')).to_be_visible()
    page.locator('[name=password]').fill(replacement)
    button('Sign in', '로그인').click()
    expect(page.locator('#parent-account')).to_be_visible()
    stored = page.evaluate("JSON.stringify([Object.entries(localStorage),Object.entries(sessionStorage)])")
    assert all(value not in stored for value in (email, password, replacement, original))
    context.close()


def unexpected_provider(*_args):
    raise AssertionError("Account setup opened a family provider")


def run():
    with TemporaryDirectory() as directory, sync_playwright() as playwright:
        with create_beta_server('127.0.0.1', 0, Path(directory), open_household=unexpected_provider,
                                account_mode=True, allow_local_origin=True) as server:
            origin = f'http://localhost:{server.server_port}'
            server.set_origin(origin)
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with playwright.chromium.launch(channel='msedge', headless=True) as browser:
                    for korean in (False, True):
                        lifecycle(browser, origin, korean)
            finally:
                server.shutdown()
                thread.join()
    print('PASS: English and Korean account registration, recovery, sign-in, multi-tab logout and 360px layout.')


if __name__ == '__main__':
    run()
