"""Exercise the recording CTA and permissions in actual Edge, using only local fixtures."""
import argparse
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from playwright.sync_api import expect, sync_playwright
from tests.test_soniox_coaching import FixtureProvider
from tests.ui_onboarding import finish_onboarding, open_details


def check_mode(page, lang, coach, review):
    if lang == 'ko':
        label = '녹음 시작'
        mode = f'라이브 코칭 {"켜짐" if coach else "꺼짐"} · 회고 {"켜짐" if review else "꺼짐"}'
    else:
        label = 'Start recording'
        mode = f'Live coaching {"on" if coach else "off"} · Review {"on" if review else "off"}'
    button = page.get_by_role('button', name=label, exact=True)
    expect(button).to_have_accessible_description(mode)
    status = button.locator('#recording-start-mode')
    expect(status).to_have_text(mode)
    button.scroll_into_view_if_needed()
    expect(status).to_be_in_viewport(ratio=1)
    assert status.evaluate('(node) => node.scrollWidth <= node.clientWidth + 1')
    assert status.evaluate('(node) => getComputedStyle(node).color === getComputedStyle(node.parentElement).color')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
    return mode


def exercise(pw, directory, output, lang, *, managed):
    family_window = runpy.run_path(str(ROOT/'scripts/check-korean-pilot-ui.py'))['family_window']
    with family_window(pw, directory/f'{lang}-{managed}.db', width=390, guided_pilot=not managed,
                       provider_factory=FixtureProvider) as (page, family, _, _):
        page.locator('#family-language').select_option(lang)
        finish_onboarding(page)
        want_coach = lang == 'ko'
        if managed:
            open_details(page.locator('#family-recording-settings'))
            page.locator('#family-recording-coach').set_checked(want_coach)
            page.locator('#family-recording-review').set_checked(False)
            with page.expect_response('**/family/recording-preferences') as saved:
                page.locator('#family-recording-form button[type=submit]').click()
            assert saved.value.ok
        page.locator('.agora-review-link').first.click()
        page.get_by_role('button', name='함께 시작' if lang=='ko' else 'Start together', exact=True).click()
        start = page.locator('#start-recording')
        expect(start).to_be_visible()
        modes = []
        if managed:
            expect(page.locator('#recording-coach-option')).to_be_hidden()
            modes.append(check_mode(page, lang, want_coach, False))
        else:
            for coach, review in ((False,False), (True,False), (True,True), (False,True)):
                page.locator('#recording-coach').set_checked(coach)
                page.locator('#recording-review').set_checked(review)
                modes.append(check_mode(page, lang, coach, review))
            page.locator('#recording-coach').set_checked(want_coach)
            page.locator('#recording-review').set_checked(False)
            check_mode(page, lang, want_coach, False)
        screen = f'{lang}-{"household" if managed else "session"}.png'
        page.screenshot(path=str(output/screen))
        assert family.rehearsal.engine is None
        # Viewing choices, or even pressing Start, cannot supply recording assent.
        start.click()
        expect(page.locator('#recording-assent')).not_to_be_checked()
        assert not page.locator('#recording-form').evaluate('form=>form.checkValidity()')
        assert family.rehearsal.engine is None
        page.locator('#recording-assent').check()
        with page.expect_response('**/recording/start') as started:
            start.click()
        assert started.value.ok
        payload = started.value.request.post_data_json
        assert payload['adult_script_consent'] is True
        assert payload['share_recording_transcript'] is want_coach and payload['share_session_review'] is False
        assert family.rehearsal.engine.state.live_guidance_requested is want_coach
        expect(page.locator('#recording-indicator')).to_contain_text('녹음 중' if lang=='ko' else 'Recording')
        page.locator('#end').click()
        return dict(language=lang, width=390, saved_settings=managed, observed=modes,
                    start_shared_for_coaching=want_coach, start_shared_for_review=False, screenshot=screen)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    out = parser.parse_args().out
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        cases = [exercise(pw, Path(tmp), out, lang, managed=managed)
                 for lang in ('en','ko') for managed in (False,True)]
    (out/'recording-start.json').write_text(json.dumps(dict(paid_calls=0, cases=cases), ensure_ascii=False, indent=2), encoding='utf-8')
    print('Edge passed: two languages, saved and per-session choices, narrow-window status, assent and actual start permissions.')
