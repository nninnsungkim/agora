"""Fault-inject a first family session in Windows Edge using local fixtures."""
import argparse
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
from tests.ui_onboarding import finish_onboarding, open_details


ROOT = Path(__file__).resolve().parents[1]
pilot = runpy.run_path(str(ROOT/'scripts/check-korean-pilot-ui.py'))
MIC = runpy.run_path(str(ROOT/'scripts/check-family-voice-ui.py'))['MIC'].replace('async start(){',
    "async start(){if(window.denyFixtureMicrophone)throw new DOMException('Denied', 'NotAllowedError');")
LABELS = {
    'en': dict(start='Start together', fallback='Start with transcription only', recording='Recording', paused='Paused',
               resume='Resume', offline='Connection lost. Recording is paused.',
               online='Select Resume to reconnect. The microphone is off.',
               permission='Allow microphone access in your browser, then select Resume.'),
    'ko': dict(start='함께 시작', fallback='받아쓰기만 시작하기', recording='녹음 중', paused='일시정지',
               resume='계속하기', offline='연결이 끊겨 녹음을 일시정지했어요.',
               online='마이크가 꺼져 있어요. 다시 연결하려면 ‘계속하기’를 눌러 주세요.',
               permission='브라우저에서 마이크 사용을 허용한 뒤 ‘계속하기’를 눌러 주세요.'),
}


def exercise(pw, directory, language):
    label = LABELS[language]
    with pilot['family_window'](pw,directory/(language+'.db'),width=900 if language=='ko' else 1440,microphone_fixture=MIC,
            parent_words='Show me the first fold.' if language=='en' else '첫 접기를 보여 줄래?',
            child_words='I folded one side up.' if language=='en' else '한쪽을 접어 세웠어.') as (page,family,provider,configs):
        stream_starts = []
        page.on('request', lambda request: stream_starts.append(request.url) if request.url.endswith('/stream/start') else None)
        page.locator('#family-language').select_option(language)
        finish_onboarding(page, 'Avery', 'Robin')
        page.locator('.agora-review-link').first.click()
        with patch.object(provider,'check_connection',return_value=dict(enabled=False,message='Fixture outage')):
            with page.expect_response('**/family/plans/save') as saved:
                page.get_by_role('button',name=label['start'],exact=True).click()
            expected = saved.value.json()['plan']['opening']
            expect(page.locator('#plan-opening')).to_have_text(expected)
            page.locator('#recording-assent').check()
            page.locator('#recording-coach').check()
            open_details(page.locator('#recording-extras'))
            page.locator('#recording-review').check()
            page.locator('#start-recording').click()
            expect(page.locator('#start-recording')).to_have_text(label['fallback'])
            assert family.rehearsal.engine is None and not stream_starts
            # The second click expressly selects transcription only.
            page.evaluate('window.denyFixtureMicrophone = true')
            page.get_by_role('button',name=label['fallback'],exact=True).click()
            expect(page.locator('#error')).to_have_text(label['permission'])
            expect(page.locator('#recording-indicator')).to_have_text(label['paused'])
            assert not stream_starts
        current = family.rehearsal.engine.state
        assert current.session_brief['opening'] == expected
        assert not current.live_guidance_requested and not family.rehearsal.review_allowed
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        page.evaluate('window.denyFixtureMicrophone = false')
        page.locator('#pause').click()
        expect(page.locator('#recording-indicator')).to_have_text(label['recording'])
        assert len(stream_starts) == 1
        assert family.rehearsal.engine.state.session_id == current.session_id

        # The browser loses access to the backend before either cleanup POST.
        page.context.set_offline(True)
        expect(page.locator('#recording-indicator')).to_have_text(label['paused'])
        expect(page.locator('#capture-error')).to_have_text(label['offline'])
        expect(page.locator('#pause')).to_have_text(label['resume'])
        assert family.rehearsal.phase == 'live'
        page.context.set_offline(False)
        expect(page.locator('#capture-error')).to_have_text(label['online'])
        expect(page.locator('#recording-indicator')).to_have_text(label['paused'])
        page.locator('#pause').click()
        expect(page.locator('#recording-indicator')).to_have_text(label['recording'])
        assert family.rehearsal.engine.state.session_id == current.session_id
        assert configs[-1]['language_hints'] == [language]

        # Losing the finalization response cannot turn the parent's End into a second click.
        page.route('**/recording/stream/finish',lambda route:route.abort())
        with page.expect_response('**/recording/control') as ended:
            page.locator('#end').click()
        assert ended.value.json()['ended'] is True
        expect(page.locator('.agora-review-link').first).to_be_visible()
        assert family.repo.session(family.family_id,current.session_id)['status'] == 'ENDED'
        return dict(language=language, no_audio_before_fallback=True, same_plan=True,
                    mic_permission_recovered=True, outage_paused=True,
                    explicit_resume_same_session=True, finish_failure_parent_end=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as folder, sync_playwright() as pw:
        checks = [exercise(pw,Path(folder),lang) for lang in LABELS]
    args.out.mkdir(parents=True,exist_ok=True)
    (args.out/'recovery.json').write_text(json.dumps(dict(cases=checks,paid_calls=0),indent=2),encoding='utf-8')
    print('English and Korean: optional-coach failure, offline pause, explicit resume, parent end passed in Edge.')
