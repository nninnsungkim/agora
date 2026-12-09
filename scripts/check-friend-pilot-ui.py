"""Walk the shipping Windows family flow in Edge, with local speech and text fixtures."""
import argparse
from contextlib import ExitStack, nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urljoin

ROOT = Path(__file__).resolve().parents[1]
PACKAGED = '--from-package' in sys.argv
APP_ROOT = Path(sys.executable).resolve().parents[1] if PACKAGED else ROOT
if PACKAGED:
    if not sys.flags.isolated or not (APP_ROOT/'runtime/python314._pth').is_file() or APP_ROOT == ROOT:
        raise RuntimeError('Launch with the Python runtime from the freshly extracted pilot ZIP.')
    sys.path.extend([str(ROOT), str(ROOT/'.local/web-python')])
else:
    sys.path.insert(0, str(ROOT))
import src  # Bind the application package before importing any developer test fixtures.
if Path(src.__file__).resolve().parent.parent != APP_ROOT:
    raise RuntimeError('The wrong application package is on the import path.')
from playwright.sync_api import expect, sync_playwright
from tests.ui_onboarding import finish_onboarding, open_details
from tests.test_session_preparation import BackgroundSessionPreparationTests
from tests.test_soniox_coaching import FixtureProvider

window = runpy.run_path(str(ROOT / 'scripts/check-korean-pilot-ui.py'))['family_window']


def application_provenance(page, *, remote=False):
    from src import iphone_experiment
    from src.ede import governor, context
    from src import soniox_live
    import sqlalchemy, websockets
    imports = {}
    for module in (iphone_experiment, governor, context, soniox_live):
        filename = Path(module.__file__).resolve()
        imports[module.__name__] = filename.relative_to(APP_ROOT).as_posix()
    if PACKAGED:
        for module in (sqlalchemy, websockets):
            assert Path(module.__file__).resolve().is_relative_to(APP_ROOT/'runtime/vendor')
    loaded = [Path(module.__file__).resolve() for name, module in sys.modules.copy().items()
              if name.startswith('src.') and getattr(module, '__file__', None)]
    assert all(filename.is_relative_to(APP_ROOT) for filename in loaded)
    files = list(imports.values())
    for asset in ('web/library.js', 'iphone-experiment/live.mjs', 'web/companion-dist/companion.js',
                  'web/companion-dist/live-coach.js'):
        url = urljoin(page.url, '/'+Path(asset).name)
        if remote:
            digest = page.evaluate("""async url => {
                const response = await fetch(url);
                if (!response.ok) throw Error(response.status);
                const digest = await crypto.subtle.digest('SHA-256', await response.arrayBuffer());
                return [...new Uint8Array(digest)].map(n=>n.toString(16).padStart(2,'0')).join('');
            }""", url)
            assert digest == sha256((APP_ROOT/asset).read_bytes()).hexdigest(), asset
        else:
            response = page.request.get(url)
            assert response.ok and response.body() == (APP_ROOT/asset).read_bytes(), asset
        files.append(asset)
    return dict(embedded_runtime=PACKAGED, python=sys.version.split()[0], application_imports=imports,
                imported_application_modules=len(loaded),
                sha256={file:sha256((APP_ROOT/file).read_bytes()).hexdigest() for file in files})

EN = dict(topic='Why does a shadow move?', title='A moving shadow', edited='One shadow in five minutes',
          opening='How could we move the shadow without moving our hands?', edit='Five minutes, please.',
          parent='Where did the edge go?', child='It moved when I moved the light.',
          card='What would you keep still for the next try?', revisit='Can we move just the shadow’s tip?',
          topic_label='Your topic', create_label='Create a plan', edit_label='Change this plan',
          apply_label='Update plan', save_label='Save for later', start_label='Start together',
          end_label='End conversation', review_label='See how it went')
KO = dict(topic='그림자는 왜 움직여?', title='움직이는 그림자', edited='5분 동안 그림자 옮기기',
          opening='손을 그대로 두고 그림자만 옮길 수 있을까?', edit='5분만 할게.',
          parent='그림자 끝이 어디로 갔지?', child='불빛을 옮기니까 같이 움직였어.',
          card='다시 해 볼 때 뭐 하나는 그대로 두면 좋을까?', revisit='그림자 끝만 옮길 수 있을까?',
          topic_label='대화 주제', create_label='계획 만들기', edit_label='어떻게 바꿀까요?',
          apply_label='이렇게 바꾸기', save_label='계획 저장', start_label='함께 시작',
          end_label='대화 끝내기', review_label='대화 돌아보기')

LONG_LINES = {
    'en': dict(opening='Move the lamp a little closer to the wall, then a little farther away. '
                       'What happens to the shadow if we keep the toy exactly where it is?',
               card='Let’s leave the toy right here and move just the lamp. '
                    'Before we try it, where do you think the edge of the shadow will land?',
               revisit='Can we move just the tip of the shadow without making the whole shadow bigger? '
                       'Try it with the toy in the same spot and see what changes.'),
    'ko': dict(opening='전등을 벽 가까이 옮겼다가 조금 멀리 옮겨 보자. 장난감은 제자리에 두면 그림자가 어떻게 달라질까? '
                       '장난감 대신 손을 놓아도 같은 일이 생기는지 한번 맞혀 볼래?',
               card='장난감은 지금 자리에 두고 전등만 옮겨 보자. 옮기기 전에 그림자 끝이 어디까지 갈지 한번 짚어 볼래? '
                    '그 자리에 작은 종이를 붙여 두면, 해 보고 나서 얼마나 맞았는지 같이 볼 수 있겠다.',
               revisit='그림자 전체를 키우지 않고 끝부분만 옮길 수 있을까? 장난감은 그대로 두고 전등을 천천히 움직여 보자. '
                       '벽에 붙인 종이 위치를 기준으로 그림자가 어느 쪽으로 움직였는지 비교해도 좋겠어요.'),
}


def check_reading(locator, wording, language):
    measurement = locator.evaluate("""async (node, {wording, language}) => {
        const family = 'Pretendard Variable';
        await document.fonts.load('500 18px "' + family + '"', wording);
        const style = getComputedStyle(node);
        const range = document.createRange();
        range.selectNodeContents(node);
        const rects = [...range.getClientRects()].filter(rect => rect.width > 0);
        const bounds = node.getBoundingClientRect();
        return {font: style.fontFamily, loaded: [...document.fonts].some(
                    face => face.family.includes(family) && face.status === 'loaded'),
                wordBreak: style.wordBreak, lines: new Set(rects.map(rect => Math.round(rect.top))).size,
                clipped: rects.some(rect => rect.left < bounds.left - 2 || rect.right > bounds.right + 2),
                documentWidth: document.documentElement.scrollWidth, viewportWidth: innerWidth};
    }""", {'wording': wording, 'language': language})
    assert 'Pretendard Variable' in measurement['font'] and measurement['loaded'], measurement
    assert measurement['wordBreak'] == ('keep-all' if language == 'ko' else 'normal'), measurement
    assert measurement['lines'] >= 2 and not measurement['clipped'], measurement
    assert measurement['documentWidth'] <= measurement['viewportWidth'] + 1, measurement
    return measurement


class LocalProvider(FixtureProvider):
    supports_role_attribution = True

    def __init__(self, language, text):
        super().__init__()
        self.language, self.text, self.tasks = language, text, []

    def request(self, packet, *, task, **kwargs):
        self.tasks.append(task)
        if task in ('SESSION_CREATION', 'SESSION_REVIEW', 'COACHING'):
            assert packet.get('language', 'en') == self.language, (task, packet.get('language'))
        text = self.text
        if task == 'SESSION_CREATION':
            previous = packet.get('previous_invitation')
            if previous:
                assert previous['title'] == text['title']
            return dict(candidates=[dict(title=text['edited'] if previous else text['title'],
                opening=text['opening'], educational_opportunity=text['opening'],
                session_guide=dict(minutes=5 if previous else 12, materials=[], explore=text['opening'],
                                   wrap_up=text['revisit']))])
        if task == 'PRESESSION_PREPARATION':
            material = BackgroundSessionPreparationTests.fixture()
            for item, approach in zip(material['investigations'], ('FOLLOW', 'CHANGE', 'CHECK')):
                item.update(approach=approach, title=approach, when_to_use=text['opening'],
                            small_hint=text['card'], extension=None, cue_phrases=[], covered_phrases=[])
            return material
        if task == 'SPEAKER_ATTRIBUTION':
            return dict(state_version=packet['state_version'], speaker_assignments=[
                dict(turn_id=t['turn_id'], speaker_id=t['speaker_id'], confidence='HIGH',
                     role='PARENT' if t['speaker_id'].endswith(':0') else 'CHILD')
                for t in packet['session_evidence'] if t['speaker'] in ('OTHER', 'UNKNOWN', None)])
        if task == 'SESSION_REVIEW':
            source = next(t for t in packet['transcript'] if t['usable_evidence'] and t['text']==text['child'])
            observation = ('불빛을 옮겨 보고 그림자도 같이 움직인다는 걸 알아챘어요.' if self.language == 'ko'
                           else 'Your child noticed the shadow move when the light moved.')
            return dict(state_version=packet['state_version'], keep_doing=None, try_next_time=None,
                        child_moment=dict(message=observation, skill='CRITICAL_THINKING',
                                          evidence_turn_ids=[source['turn_id']]),
                        revisit=dict(message=text['revisit'], evidence_turn_ids=[source['turn_id']]))
        if task == 'COACHING':
            instruction = kwargs['prompt']
            assert ('부모가 지금 아이에게 입으로 건넬 말을' if self.language == 'ko'
                    else 'as words a parent could say to their child right now') in instruction
            response = super().request(packet, task=task, **kwargs) if 'guidance_stack' in packet else self.reason(packet)
            if response['guidance']:
                response['guidance']['message'] = text['card']
            if 'prepared_investigation_id' in kwargs['output_schema']['properties']:
                response['prepared_investigation_id'] = None
            return response
        return super().request(packet, task=task, **kwargs)


def walkthrough(pw, out, language, *, remote_tunnel=None, width=1440, long_lines=False,
                measure_glance=False, verify_follow_up=False, local_tls=None, invite_code_entry=False,
                existing_family=False):
    text = KO if language == 'ko' else EN
    if long_lines:
        text = {**text, **LONG_LINES[language]}
    measurements = {}
    options = dict(guided_pilot=False, provider_factory=lambda:LocalProvider(language, text),
                   parent_words=text['parent'], child_words=text['child'], remote_tunnel=remote_tunnel,
                   width=width, spoken_delivery=True, local_tls=local_tls, invite_code_entry=invite_code_entry)
    invited = bool(remote_tunnel or local_tls)
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as directory, ExitStack() as keep:
        db = Path(directory)/'family.db'
        initial = window(pw, db, **options)
        if invited:
            connected = keep.enter_context(initial)
            initial = nullcontext(connected)
        with initial as (page, family, provider, _):
            expect(page.locator('#family-language')).to_have_value('en')
            if language == 'ko':
                page.locator('#family-language').select_option(language)
            if existing_family:
                family.onboard(dict(context_consent_active=True, parent_name='Jamie', child_name='Robin'))
                page.reload()
            else:
                finish_onboarding(page, 'Jamie', 'Robin')
            expect(page.locator('.agora-review-link')).to_have_count(3)
            home = page.locator('.agora-topic-host')
            home.get_by_role('textbox', name=text['topic_label']).fill(text['topic'])
            with page.expect_response('**/companion/reply') as generated:
                home.get_by_role('button', name=text['create_label']).click()
            assert generated.value.ok
            initial_plan = generated.value.json()['starting_choice']
            expect(page.locator('#plan-title')).to_have_text(text['title'])
            child_id = family.companion.child_id
            assert family.plans.listing({'child_id':child_id})['plans'] == [initial_plan]
            back = page.get_by_role('button', name='추천으로 돌아가기' if language == 'ko' else 'Back to ideas', exact=True)
            back.click()
            page.locator('.agora-review-link').first.click()
            expect(page.locator('#plan-title')).not_to_have_text(text['title'])
            back.click()
            shelf = page.get_by_role('region', name='내 계획' if language == 'ko' else 'My plans')
            expect(shelf).to_be_visible()
            page.screenshot(path=str(out/'my-plans.png'))
            with page.expect_response('**/family/plans/open') as reopened:
                shelf.get_by_role('button', name=text['title'], exact=True).click()
            assert reopened.value.json()['plan'] == initial_plan
            if verify_follow_up:
                lead_sections = page.locator('.agora-plan-detail > section')
                expect(lead_sections.get_by_text(text['opening'], exact=True)).to_have_count(1)
            open_details(page.locator('.agora-plan-editor'))
            page.get_by_role('textbox', name=text['edit_label'], exact=True).fill(text['edit'])
            page.get_by_role('button', name=text['apply_label'], exact=True).click()
            expect(page.locator('#plan-title')).to_have_text(text['edited'])
            with page.expect_response('**/family/plans/save') as response:
                page.get_by_role('button', name='수정 사항 저장' if language == 'ko' else 'Save changes', exact=True).click()
            plan = response.value.json()['plan']
            assert plan['brief']['session_guide']['minutes'] == 5
            assert plan['plan_id'] == initial_plan['plan_id'] and plan['version'] == 2
            assert provider.tasks.count('SESSION_CREATION') == 2
            if long_lines:
                plan_copy = page.locator('.agora-plan-detail').get_by_text(text['opening'], exact=True).first
                measurements['plan'] = check_reading(plan_copy, text['opening'], language)
            page.screenshot(path=str(out/'plan.png'))
        if invited:
            assert page.reload().ok
            resumed = nullcontext(connected)
        else:
            resumed = window(pw, db, **options)
        with resumed as (page, family, provider, configs):
            expect(page.locator('#family-language')).to_have_value(language)
            with page.expect_response('**/family/plans/open') as opened:
                page.locator('.agora-saved-plans').get_by_role('button', name=plan['title'], exact=True).click()
            assert opened.value.json()['plan'] == plan
            page.get_by_role('button', name=text['start_label'], exact=True).click()
            expect(page.locator('#plan-title:visible, #companion-recording-title:visible')).to_have_text(plan['title'])
            assert family.rehearsal.engine is None
            expect(page.locator('#first-recording-preview')).to_be_visible()
            if existing_family:
                expect(page.locator('#start-recording')).to_be_hidden()
                expect(page.locator('#choose-recording-settings')).to_be_visible()
                page.locator('#enable-recording-features').click()
            expect(page.locator('#choose-recording-settings')).to_be_hidden()
            expect(page.locator('#recording-coach-option')).to_be_hidden()
            expect(page.locator('#recording-review-option')).to_be_hidden()
            expect(page.locator('#recording-coach')).to_be_checked()
            expect(page.locator('#recording-review')).to_be_checked()
            page.screenshot(path=str(out/'ready.png'))
            expect(page.locator('#recording-assent')).not_to_be_checked()
            page.locator('#recording-assent').check()
            page.locator('#start-recording').click()
            first_words = page.locator('.lc-first-words .lc-opening-lead')
            expect(first_words).to_have_text(text['opening'])
            expect(first_words).to_be_visible()
            expect(page.locator('#conversation-transcript')).not_to_have_attribute('open', '')
            if long_lines:
                measurements['first_words'] = check_reading(first_words, text['opening'], language)
            page.screenshot(path=str(out/'first-words.png'))
            expect(page.locator('#turns')).to_contain_text(text['child'], timeout=25_000)
            expect(page.locator('#input-level-text')).to_have_text('마이크 작동 중' if language == 'ko' else 'Microphone active')
            lead = page.locator('#coaching .talking-point-lead').filter(has_text=text['card']).first
            expect(lead).to_be_visible(timeout=45_000)
            expect(first_words).to_have_text(text['opening'])
            expect(page.locator('.lc-plan-clock')).to_contain_text('/ 5')
            expect(page.locator('.lc-session-plan')).to_contain_text(text['revisit'])
            state = family.rehearsal.engine.state
            assert state.session_brief['saved_plan'] == plan['brief']['saved_plan']
            roles = {turn['text']:turn['speaker'] for turn in state.turns.values()}
            assert roles[text['child']] == 'CHILD' and roles[text['parent']] == 'PARENT'
            assert configs and configs[-1]['language_hints'] == [language]
            session_id = state.session_id
            if long_lines:
                card = page.locator('#coaching').get_by_text(text['card'], exact=True).first
                measurements['live'] = check_reading(card, text['card'], language)
            page.screenshot(path=str(out/'live.png'))
            if measure_glance:
                display_id = lead.evaluate("node => node.closest('.talking-point').dataset.displayId")
                page.wait_for_timeout(30_500)
            expect(page.get_by_role('button', name=text['end_label'], exact=True)).to_be_visible()
            review_path = '**/session/review'
            if verify_follow_up:
                page.route(review_path, lambda route: route.abort())
            page.locator('#end').click()
            expect(page.locator('#session-review')).to_be_visible()
            assert family.repo.session(family.family_id, session_id)['status'] == 'ENDED'
            review_button = page.get_by_role('button', name=text['review_label'], exact=True)
            if verify_follow_up:
                expect(page.locator('#session-review-status')).to_have_text(
                    '회고를 불러오지 못했어요. 연결을 확인한 뒤 다시 눌러 주세요.' if language == 'ko'
                    else 'Couldn’t load the review. Check your connection and try again.')
                expect(review_button).to_be_enabled()
                page.unroute(review_path)
                review_button.click()
            review = page.locator('#session-review-content')
            expect(review).to_contain_text(text['revisit'], timeout=15_000)
            expect(review).to_contain_text('비판적 사고' if language == 'ko' else 'Critical thinking')
            review.locator('summary').first.click()
            expect(review.locator('blockquote').first).to_contain_text(text['child'])
            if long_lines:
                observations = review.get_by_text(text['revisit'], exact=True).first
                measurements['review'] = check_reading(observations, text['revisit'], language)
            if measure_glance:
                with page.expect_download() as download:
                    page.locator('#save-reviewed-recording').click()
                saved = json.loads(download.value.path().read_text(encoding='utf-8'))
                glance = next(item for item in saved['browser_display_measurements'] if item['display_id'] == display_id)
                assert glance['lead_visibility_at_first_paint']=='FULL', glance
                assert glance['glance_30s']['status']=='FULL', glance
                assert 30_000 <= glance['glance_30s']['observed_after_ms'] <= 32_000, glance
                measurements['glance'] = glance
            page.screenshot(path=str(out/'review.png'))
            extra = {}
            if verify_follow_up:
                with page.expect_response('**/session/review/plan') as response:
                    review.get_by_role('button', name='이어서 할 대화 계획하기' if language == 'ko'
                                       else 'Plan a follow-up').click()
                choice = response.value.json()['choice']
                expect(page.locator('#plan-title')).to_have_text(choice['title'])
                expect(page.locator('.agora-plan-detail').get_by_text(choice['opening'], exact=True).first).to_be_visible()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
                with page.expect_response('**/family/plans/save') as response:
                    page.get_by_role('button', name=text['save_label'], exact=True).click()
                follow_up = response.value.json()['plan']
                evidence = [family.repo.source(family.family_id, item['source_id']) for item in follow_up['source_refs']]
                assert [item['text'] for item in evidence] == [text['child']]
                assert evidence[0]['session_id'] == session_id
                assert provider.tasks.count('SESSION_REVIEW') == 1
                page.reload()
                with page.expect_response('**/family/plans/open') as response:
                    page.locator('.agora-saved-plans').get_by_role('button', name=follow_up['title'], exact=True).click()
                assert response.value.json()['plan'] == follow_up
                page.screenshot(path=str(out/'follow-up.png'))
                page.get_by_role('button', name=text['start_label'], exact=True).click()
                expect(page.locator('#plan-opening:visible, #companion-recording-opening:visible')).to_have_text(follow_up['opening'])
                page.locator('#recording-assent').check()
                page.locator('#start-recording').click()
                expect(page.locator('#recording-indicator')).to_have_text('녹음 중' if language == 'ko' else 'Recording')
                next_session = family.rehearsal.engine.state
                assert next_session.session_id != session_id
                assert next_session.session_brief['saved_plan'] == follow_up['brief']['saved_plan']
                assert any(item['id'] == evidence[0]['id'] for item in next_session.historical_evidence)
                with page.expect_response('**/recording/control') as response:
                    page.locator('#end').click()
                assert response.value.json()['ended'] is True
                extra.update(review_connection_retried=True, source_linked_follow_up_reopened=True,
                             follow_up_started_with_original_evidence=True, follow_up_question=follow_up['opening'])
            else:
                from src.family.compiler import prepare_output
                from src.family.repository import ref

                repo, family_id = family.repo, family.family_id
                job = repo.claim_job(family_id)
                assert job['scope'] == 'session:' + session_id
                inputs = repo.job_input(job)
                child_quote = next(row for row in inputs['sources'] if row['text'] == text['child'])
                summary = ('불빛과 그림자가 어떻게 함께 움직이는지 살펴봤어요.' if language == 'ko'
                           else 'They explored how the shadow moved with the light.')
                claim = dict(subject_id=None, entity_id=session_id, kind='SESSION_SUMMARY', text=summary,
                             basis='OBSERVED', source_refs=[ref(child_quote)], valid_from=None, valid_to=None)
                output = prepare_output(dict(entities=[], claims=[claim], links=[], supersedes=[]), inputs,
                                        family_id + ':' + job['scope'])
                repo.publish(job, output, 'AUTHORED_SUMMARY_FIXTURE_NOT_AI')
                page.locator('#close-session-review').click()
                page.locator('[data-view="history"]').click()
                page.locator('#refresh').click()
                journal = page.locator('.session-journal')
                expect(journal).to_have_count(1)
                expect(journal.locator('.session-journal-summary')).to_have_text(summary)
                expect(journal.locator('blockquote')).to_contain_text(text['child'])
                expect(journal.locator('summary')).to_be_visible()
                expect(journal.get_by_role('button')).to_have_count(0)
                journal.locator('summary').click()
                expect(journal.get_by_role('button')).to_have_count(2)
                page.screenshot(path=str(out/'journal.png'))
            assert not any(p.suffix.lower() in {'.pcm','.wav','.mp3','.ogg','.webm'} for p in db.parent.rglob('*'))
            return dict(language=language, fresh_household=True, recommendations=3,
                        provenance=application_provenance(page, remote=invited),
                        created_and_edited=True, saved_version=plan['version'], reopened_exact_plan=True,
                        server_restarted=not invited,
                        width=width, reading=measurements,
                        before_assent_audio_streams=0, soniox_language=configs[-1]['language_hints'],
                        child_final=text['child'], fixture_roles_matched=True, visible_card=text['card'], parent_ended=True,
                        review=text['revisit'], review_evidence=text['child'], no_raw_audio_files=True,
                        created_plan_survived_browsing=True, single_per_session_check=True,
                        existing_family_setup=existing_family, tasks_after_restart=provider.tasks, **extra)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--language', choices=('en','ko'), required=True)
    parser.add_argument('--from-package', action='store_true', help='Require the extracted pilot Python runtime, application and web assets.')
    transport = parser.add_mutually_exclusive_group()
    transport.add_argument('--remote', action='store_true', help='Use a public HTTPS tunnel for the single-use invite.')
    transport.add_argument('--local-tls', nargs=2, metavar=('CERT', 'KEY'), help='Use a local HTTPS invite with a test certificate.')
    parser.add_argument('--width', type=int, default=1440)
    parser.add_argument('--long-lines', action='store_true')
    parser.add_argument('--measure-glance', action='store_true')
    parser.add_argument('--verify-follow-up', action='store_true')
    parser.add_argument('--invite-code', action='store_true', help='Open and reload the clean link before entering the separate code.')
    parser.add_argument('--existing-family', action='store_true', help='Start as a household with no recording choices on file.')
    args=parser.parse_args()
    if args.invite_code and not (args.remote or args.local_tls):
        parser.error('--invite-code requires an HTTPS invitation')
    remote_tunnel = runpy.run_path(str(ROOT/'scripts/start-friend-web-pilot.py'))['tunnel'] if args.remote else None
    with patch.dict(os.environ, {'OPENAI_API_KEY':'offline-not-a-key', 'SONIOX_API_KEY':''}), sync_playwright() as pw:
        report=walkthrough(pw, args.out, args.language, remote_tunnel=remote_tunnel,
                           width=args.width, long_lines=args.long_lines, measure_glance=args.measure_glance,
                           verify_follow_up=args.verify_follow_up, local_tls=args.local_tls, invite_code_entry=args.invite_code,
                           existing_family=args.existing_family)
    invited = bool(args.remote or args.local_tls)
    report.update(browser='Microsoft Edge on Windows', household_and_audio='fictional',
                  model_and_recognition='authored responses', paid_requests=0, real_microphone=False,
                  app_entry='/library?companion=1&pilot=1' if invited else '/library?companion=1',
                  https_invite=invited, invite_code_entry=args.invite_code, public_tunnel=args.remote, guided_pilot=False)
    (args.out/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Passed:',args.language,'first use through parent-ended, source-linked review.')
