"""Exercise the planned inquiry screen and its selective updates in Windows Edge.

Uses the shipping Windows UI, in-memory provider fixtures, and an authored
route decision on a finalized turn. Measures delivery and layout only.
"""
import argparse
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
from tests.ui_onboarding import finish_onboarding, open_details

from src.ede.inquiry_routes import apply_updates
from src.session_preparation import opening_guide
from tests.test_soniox_coaching import FixtureProvider
from tests.test_soniox_live import Socket

layout = runpy.run_path(str(Path(__file__).with_name('check-pilot-layout.py')))


class ScreenProvider(FixtureProvider):
    def request(self, packet, *, task, **options):
        if task == 'SESSION_REVIEW':
            return dict(state_version=packet['state_version'], child_moment=None,
                        keep_doing=None, try_next_time=None, revisit=None)
        return super().request(packet, task=task, **options)


def check(pw, database, language, output):
    korean = language == 'ko'
    topic = '달의 모양은 왜 달라질까?' if korean else 'Why does the Moon change shape?'
    with layout['family_window'](pw, database, provider_factory=ScreenProvider) as (page, family, provider, _):
        family.rehearsal.reasoner.delivery_interval_ms = 20_000
        # Use just this conversation's controlled transcript during layout checks.
        family.rehearsal.transcribe.connector = lambda *args, **kwargs: Socket()
        if korean:
            page.locator('#family-language').select_option('ko')
        finish_onboarding(page, 'Robin', 'Cameron')
        expect(page.locator('.agora-review-link').first).to_be_visible()
        child = family.companion.child_id
        choice = family.rehearsal.session_starters.use_topic(dict(prompt=topic), child_id=child, language=language)
        saved = family.plans.save(dict(child_id=child, starter=dict(id=choice['item']['id'])))['plan']
        page.reload()
        page.locator('.agora-saved-plans').get_by_role('button', name=saved['title'], exact=True).click()
        page.get_by_role('button',name='함께 시작' if korean else 'Start together',exact=True).click()
        page.locator('#recording-assent').check()
        page.locator('#recording-coach').check()
        open_details(page.locator('#recording-extras'))
        page.locator('#recording-review').check()
        with patch('src.coaching_jobs.CoachingJobs.pump', lambda *_: None):
            page.locator('#start-recording').click()
            first_words = page.locator('.lc-first-words .lc-opening-lead')
            planned_opening = opening_guide(saved['brief'])['opening']
            expect(first_words).to_have_text(planned_opening)
            expect(first_words).to_be_visible()
            tracks = page.locator('.inquiry-track')
            expect(tracks).to_have_count(2)
            question, action = saved['brief']['inquiry_routes']
            if question['opening'].strip() == planned_opening.strip():
                expect(tracks.first).to_be_hidden()
            else:
                expect(tracks.first).to_contain_text(question['opening'])
            expect(tracks.last).to_contain_text(action['opening'])
            wiki = page.locator('.lc-knowledge')
            expect(wiki.locator('a').first).to_have_attribute('href', 'https://science.nasa.gov/moon/moon-phases/')
            assert page.locator('#conversation-transcript').evaluate('node => !node.open')
            for width, height in [(360,740),(768,720),(1440,810)]:
                page.set_viewport_size(dict(width=width, height=height))
                page.evaluate('window.scrollTo(0,0)')
                geometry = page.evaluate(layout['GEOMETRY'])
                assert not geometry['problems'] and geometry['pageOverflow'] <= 2, (language, width, geometry)
                end = page.locator('#end').bounding_box()
                assert end and end['x']+end['width'] <= width and end['y']+end['height'] < height
                if width == 1440:
                    plan = page.locator('.lc-session-plan').bounding_box()
                    assert plan['x'] > tracks.last.bounding_box()['x']
                    assert wiki.bounding_box()['y'] >= plan['y'] + plan['height']
                    if output:
                        page.screenshot(path=str(output/f'{language}-inquiry-wide.png'))
                elif width == 360:
                    assert wiki.bounding_box()['y'] >= tracks.last.bounding_box()['y'] + tracks.last.bounding_box()['height']
            page.evaluate("window.__unchanged = document.querySelector('[data-kind=ACTION] .inquiry-track-current')")
            engine = family.rehearsal.engine
            with engine.lock:
                now = max(family.rehearsal.now(), engine.state.latest_turn()['end_ms']+100 if engine.state.latest_turn() else 100)
                engine.push(dict(turn_id='screen-test-child', speaker='CHILD', speaker_id='screen-child',
                    text='여기서는 밝은 쪽이 반만 보여.' if korean else 'From here I can only see half the bright side.',
                    event_type='TRANSCRIPT_FINAL', start_ms=now-10, end_ms=now, received_at_ms=now,
                    asr_confidence=1, speaker_confidence=1, source='SCREEN_FIXTURE', input_kind='SYNTHETIC_TEXT'))
                basis = engine.state.snapshot(now)
                step = next(r['step_id'] for r in basis['inquiry_routes'] if r['kind']=='QUESTION')
                assert apply_updates(engine.state, basis, [dict(display_id=step, action='ADVANCE',
                                     evidence_turn_ids=['screen-test-child'])], now)
            expect(tracks.first.locator('.inquiry-track-current')).to_have_text(question['next'])
            expect(first_words).to_have_text(planned_opening)
            expect(tracks.first).not_to_contain_text(question['opening'])
            assert page.evaluate("window.__unchanged === document.querySelector('[data-kind=ACTION] .inquiry-track-current')")
            expect(tracks.last).to_contain_text(action['opening'])
            with engine.lock:
                later = max(now+1000, family.rehearsal.now())
                engine.push(dict(turn_id='eclipse-question', speaker='CHILD', speaker_id='screen-child',
                    text='월식은 왜 매달 일어나지 않아?' if korean else 'Why isn’t there a lunar eclipse every month?',
                    event_type='TRANSCRIPT_FINAL', start_ms=later-50, end_ms=later, received_at_ms=later,
                    asr_confidence=1, speaker_confidence=1, source='SCREEN_FIXTURE', input_kind='SYNTHETIC_TEXT'))
            expect(wiki.locator('a').first).to_have_attribute('href', 'https://science.nasa.gov/moon/eclipses/')
            expect(wiki.locator('a[href$="/moon-phases/"]')).to_have_count(0)
            with engine.lock:
                basis = engine.state.snapshot(later)
                steps = [dict(display_id=route['step_id'], action='OUTDATED',
                              evidence_turn_ids=['eclipse-question']) for route in basis['inquiry_routes']]
                assert len(apply_updates(engine.state, basis, steps, later)) == 2
            expect(page.locator('.lc-listening-cue')).to_be_visible()
            expect(page.locator('.inquiry-track:not([hidden])')).to_have_count(0)
            assert not engine.closed
            page.locator('#end').click()
            expect(page.locator('#session-review')).to_be_visible()
        print(f'{language}: three viewport sizes, both tracks, NASA source, selective advance, parent end.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as folder, sync_playwright() as pw:
        for lang in ('en', 'ko'):
            check(pw, Path(folder)/(lang+'.db'), lang, args.out)
