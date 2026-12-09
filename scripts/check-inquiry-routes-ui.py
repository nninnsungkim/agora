"""Save, reopen, and follow a two-route plan in Edge with local provider fixtures."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import argparse
import json
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from playwright.sync_api import expect, sync_playwright
from tests.ui_onboarding import finish_onboarding, open_details

pilot = runpy.run_path(str(ROOT / 'scripts/check-korean-pilot-ui.py'))
WEIGHTS = dict(curiosity=0, creativity=70, critical_thinking=0, persistence=30)
PARENT = '반달을 다른 방법으로 어떻게 보여 줄까?'
CHILD = '공이 없어도 돼. 종이를 접어서 다르게 보여 줄 수 있어.'
PLAN = dict(title='반달을 보여 주는 두 가지 방법', opening=PARENT,
    educational_opportunity='같은 달을 다른 방법으로 표현해 봐요.',
    session_guide=dict(minutes=12, materials=['종이'], explore='보는 자리를 바꿔 보세요.', wrap_up='아이가 만든 예를 다시 보세요.'),
    inquiry_routes=[
        dict(kind='QUESTION', opening=PARENT, when='아이가 다른 도구를 떠올리면',
             next='네 그림만 보고도 내가 어느 자리에서 봤는지 알아맞힐 수 있을까?', skip_when='아이가 자기 질문을 따라가면'),
        dict(kind='ACTION', opening='종이 한 장으로 반달을 만들어 볼까?', when='접기가 어려워지면',
             next='한 군데만 같이 잡아 줄까?', skip_when='종이를 내려놓고 싶어 하면'),
    ])


def exercise(out):
    out.mkdir(parents=True, exist_ok=True)
    result = dict(kind='AUTHORED_PROVIDER_AND_SONIOX_TOKENS', paid_requests=0)
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        db = Path(directory) / 'pilot.sqlite'
        with pilot['family_window'](pw, db) as (page, family, provider, _):
            page.locator('#family-language').select_option('ko')
            finish_onboarding(page, '도윤', '유나')
            home = page.locator('.agora-topic-host')
            open_details(page.locator('.agora-planning-settings'))
            home.locator('.agora-coaching-focus summary').click()
            home.get_by_role('button', name='창의성 70% · 끈기 30%').click()
            def generate(packet, *, task, **opts):
                assert task == 'SESSION_CREATION'
                assert packet['plan_preferences']['coaching_weights'] == WEIGHTS
                assert 'inquiry_routes' in opts['output_schema']['properties']['candidates']['items']['properties']
                return dict(candidates=[PLAN])
            with patch.object(family.rehearsal.session_starters.provider, 'request', side_effect=generate) as calls:
                home.get_by_role('textbox', name='대화 주제').fill('달의 모양')
                with page.expect_response('**/companion/reply') as generated:
                    home.get_by_role('button', name='계획 만들기').click()
                plan = generated.value.json()['starting_choice']
                assert plan['version'] == 1 and plan['brief']['plan_preferences']['coaching_weights'] == WEIGHTS
                detail = page.locator('.agora-plan-detail')
                detail.locator('details:has(.agora-route-preview) summary').click()
                expect(detail.get_by_text(PLAN['inquiry_routes'][1]['opening'], exact=True)).to_be_visible()
                open_details(page.locator('.agora-plan-editor'))
                detail.locator('.agora-coaching-focus summary').click()
                detail.get_by_label('창의성 (%)', exact=True).fill('71')
                expect(detail.get_by_role('button', name='경로에 반영', exact=True)).to_be_disabled()
                detail.get_by_label('창의성 (%)', exact=True).fill('30')
                detail.get_by_label('끈기 (%)', exact=True).fill('70')
                with page.expect_response('**/family/plans/revise') as edit:
                    detail.get_by_role('button', name='경로에 반영', exact=True).click()
                edited = edit.value.json()['choices'][0]['brief']
                assert edited['plan_preferences']['coaching_weights']['persistence'] == 70
                assert edited['inquiry_routes'][0]['next'] != PLAN['inquiry_routes'][0]['next']
                detail.get_by_role('button', name='마지막 수정 되돌리기').click()
                expect(detail.locator('.agora-coaching-focus summary')).to_contain_text('창의성 70%')
                expect(detail.get_by_text('저장한 버전 1', exact=True)).to_be_visible()
                assert calls.call_count == 1
            assert plan['brief']['background_facts'][0]['publisher'] == 'NASA'
            expanded = detail.locator('.agora-coaching-focus[open] summary')
            if expanded.is_visible():
                expanded.click()
            page.evaluate('window.scrollTo(0,0)')
            page.screenshot(path=str(out/'plan.png'))
        with pilot['family_window'](pw, db) as (page, family, provider, configs):
            family.rehearsal.reasoner.delivery_interval_ms = 20_000
            expect(page.locator('html')).to_have_attribute('lang','ko')
            with page.expect_response('**/family/plans/open') as reopened:
                page.locator('.agora-saved-plans').get_by_role('button', name=plan['title']).click()
            assert reopened.value.json()['plan'] == plan
            page.get_by_role('button', name='함께 시작', exact=True).click()
            page.locator('#recording-assent').check()
            page.locator('#recording-coach').check()
            open_details(page.locator('#recording-extras'))
            page.locator('#recording-review').check()
            base_request = provider.request
            judgments = []
            def respond(packet, *, task, **kwargs):
                if task == 'SESSION_REVIEW':
                    final = next(turn for turn in packet['transcript'] if turn['usable_evidence'] and turn['text'] == CHILD)
                    return dict(state_version=packet['state_version'],keep_doing=None,try_next_time=None,
                                revisit=dict(message=PLAN['inquiry_routes'][0]['next'],evidence_turn_ids=[final['turn_id']]))
                answer = base_request(packet, task=task, **kwargs)
                if task == 'COACHING' and not answer.get('speaker_assignments') and packet.get('inquiry_routes'):
                    turn = next((t for t in packet['session_evidence'] if t['speaker']=='CHILD' and t['text'].strip()==CHILD), None)
                    route = next((r for r in packet['inquiry_routes'] if r['kind']=='QUESTION' and r['current']==PARENT), None)
                    if turn and route:
                        answer.update(guidance=None, learning_update=None, stack_updates=[
                            dict(action='ADVANCE', display_id=route['step_id'], evidence_turn_ids=[turn['turn_id']])])
                        judgments.append(route['step_id'])
                return answer
            globals_ = pilot['Stream'].send.__globals__
            with patch.dict(globals_, {'PARENT':PARENT, 'CHILD':CHILD}), patch.object(provider, 'request', side_effect=respond):
                page.set_viewport_size({'width':1600,'height':900})
                page.locator('#start-recording').click()
                first_words = page.locator('.lc-first-words .lc-opening-lead')
                expect(first_words).to_have_text(PARENT)
                expect(page.locator('.lc-first-words')).to_be_visible()
                question = page.locator('.inquiry-track[data-kind="QUESTION"] .inquiry-track-current')
                action = page.locator('.inquiry-track[data-kind="ACTION"] .inquiry-track-current')
                expect(question).to_be_hidden()
                expect(action).to_have_text(PLAN['inquiry_routes'][1]['opening'])
                expect(page.locator('#conversation-transcript')).not_to_have_attribute('open', '')
                expect(page.get_by_role('button', name='대화 끝내기', exact=True)).to_be_visible()
                expect(page.locator('#coaching').get_by_text(PLAN['inquiry_routes'][0]['next'], exact=True)).to_have_count(0)
                expect(page.locator('#coaching').get_by_text(PLAN['inquiry_routes'][1]['next'], exact=True)).to_have_count(0)
                wiki = page.locator('.lc-knowledge')
                expect(wiki.get_by_role('link', name='NASA', exact=False)).to_have_attribute('href', 'https://science.nasa.gov/moon/moon-phases/')
                page.screenshot(path=str(out/'first-words.png'))
                expect(question).to_have_text(PLAN['inquiry_routes'][0]['next'], timeout=35000)
                expect(first_words).to_have_text(PARENT)
                expect(action).to_have_text(PLAN['inquiry_routes'][1]['opening'])
                expect(page.locator('#end')).to_be_visible()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
                page.screenshot(path=str(out/'live.png'))
                assert judgments and configs[0]['language_hints'] == ['ko']
                assert family.rehearsal.engine.state.session_brief['saved_plan'] == plan['brief']['saved_plan']
                assert family.rehearsal.engine.state.display_history == []
                page.locator('#end').click()
                expect(page.locator('#session-review')).to_be_visible()
                expect(page.locator('#session-review').get_by_text(PLAN['inquiry_routes'][0]['next'],exact=True)).to_be_visible()
            result.update(plan_id=plan['plan_id'], version=plan['version'], same_after_restart=True,
                applied_and_undid_edit=True, generated_plan_requests=1, optional_focus=WEIGHTS,
                question_before=PARENT, question_after=PLAN['inquiry_routes'][0]['next'],
                unchanged_activity=PLAN['inquiry_routes'][1]['opening'], source=plan['brief']['background_facts'][0]['url'],
                speech=CHILD, parent_ended=True, entered_review=True)
    (out/'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print('Two-route plan, restart, sourced wiki, selective advancement, and parent end passed in Edge.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    exercise(parser.parse_args().out)
