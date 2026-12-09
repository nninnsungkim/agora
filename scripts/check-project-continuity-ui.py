"""Verify a three-day live-to-project flow in Edge with authored ASR and model responses."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
from tests.ui_onboarding import finish_onboarding

from src.ede.contracts import empty_attentive_guidance
from tests.test_soniox_coaching import FixtureProvider


ROOT = Path(__file__).resolve().parents[1]
family_window = runpy.run_path(str(ROOT/'scripts/check-korean-pilot-ui.py'))['family_window']
PARENT = '음, 옆방에서 초인종 못 들을 때가 있잖아. 우리도 뭐 하나 만들어 볼까?'
CHILD = '문 열리면 소리 나게 해 보고 싶어. 책상에 실이랑 종이컵 있잖아.'
GOAL = '문이 열리면 소리가 나는 장치 만들기'
FINISH = '부엌에서도 문이 열리는 소리를 세 번 들을 수 있다.'
FIRST = '실을 느슨하게 달았더니 문을 조금 열 때는 컵이 안 움직였다.'
FEEDBACK = '소리가 작았던 게 아니라 컵이 움직이기 시작하는 때가 늦었어. 문을 조금만 열고 보자.'
CHOICE = '실 길이만 바꿔서 문을 얼마나 열 때 컵이 흔들리는지 비교해 봐.'
QUESTION = '컵이 더 빨리 흔들리려면 실 길이를 어떻게 바꿔 볼래?'
REVISION = '실을 짧게 매니까 문을 살짝 열어도 컵이 움직였다. 부엌에서는 소리가 잘 안 들렸다.'
OWN = '실 길이는 그대로 두고 컵이 부딪히는 곳을 바꿀래.'
RESULT = '컵이 문틀에 부딪히게 옮겼다. 아빠가 부엌에서 문 여는 소리를 세 번 다 들었다.'


class Provider(FixtureProvider):
    supports_role_attribution = True

    def __init__(self):
        super().__init__()
        self.project_packets = []

    def request(self, packet, *, task, **options):
        if task == 'SPEAKER_ATTRIBUTION':
            result = dict(state_version=packet['state_version'], speaker_assignments=[
                dict(turn_id=turn['turn_id'], speaker_id=turn['speaker_id'], role=role, confidence='HIGH')
                for turn, role in zip(packet['session_evidence'], ('PARENT', 'CHILD'))])
            if 'opening_question' in options['output_schema']['properties']:
                result['opening_question'] = None
            return result
        if task == 'COACHING':
            empty = empty_attentive_guidance(packet)
            return {key: empty.get(key) if key != 'speaker_assignments' else []
                    for key in options['output_schema']['required']}
        if task != 'PROJECT_DIRECTIONS':
            return super().request(packet, task=task, **options)
        assert packet['language'] == 'ko' and 'Korean' in options['prompt']
        assert packet['goal'] == GOAL and packet['finish_when'] == FINISH
        attempt, = packet['attempts']
        feedback, = attempt['parent_feedback']
        assert attempt['text'] == FIRST and feedback['text'] == FEEDBACK
        self.project_packets.append(deepcopy(packet))
        return dict(options=[
            dict(title='컵이 언제 움직일까?', action=CHOICE, question=QUESTION,
                 evidence_ids=[attempt['id'], feedback['id']]),
            dict(title='실을 거는 곳 바꾸기', action='실 길이는 두고 문고리 가까이 묶어 본 뒤 얼마나 당겨지는지 봐.',
                 question='실을 더 위에 묶으면 컵은 어떻게 움직일 것 같아?', evidence_ids=[attempt['id']]),
        ])


def submit(page, scope, label, route):
    with page.expect_response('**/family/project/'+route) as response:
        scope.get_by_role('button', name=label, exact=True).click()
    assert response.value.ok, response.value.json()
    return response.value.json()


def open_projects(page):
    page.get_by_role('button', name='프로젝트', exact=True).click()
    workspace = page.locator('#projects')
    expect(workspace.get_by_role('heading', name=GOAL)).to_be_visible()
    return workspace


def open_record(workspace):
    form = workspace.locator('details:has(> summary:text-is("이번 시도 기록하기"))')
    if form.get_attribute('open') is None:
        form.locator(':scope > summary').click()
    return form


def walk(out):
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        path = Path(directory)/'family.db'
        config = dict(width=1280, provider_factory=Provider, parent_words=PARENT, child_words=CHILD)
        with family_window(pw, path, **config) as (page, family, provider, speech):
            page.locator('#family-language').select_option('ko')
            finish_onboarding(page, '수진', '다인')
            page.locator('.agora-review-link').first.click()
            page.get_by_role('button', name='함께 시작', exact=True).click()
            page.locator('#recording-assent').check()
            page.locator('#recording-coach').check()
            page.locator('#start-recording').click()
            panel = page.locator('#live-project')
            expect(panel).to_be_visible(timeout=22000)
            panel.locator('summary').click()
            select = panel.locator('select')
            select.select_option(label=CHILD)
            assert select.locator('option').all_text_contents() == ['아이 발언 선택', CHILD]
            panel.locator('input').fill(GOAL)
            panel.locator('textarea').fill(FINISH)
            with patch('src.family.inquiry.now', return_value='2026-11-23T18:00:00+00:00'):
                project = submit(page, panel, '프로젝트로 저장', 'from-conversation')
            assert project['origin_evidence'][0]['text'] == CHILD
            assert project['session_ids'] == [project['origin_session_id']]
            expect(panel.get_by_role('status')).to_have_text('프로젝트에 저장했어요. 대화는 계속할 수 있어요.')
            expect(page.locator('#end')).to_be_visible()
            assert family.rehearsal.phase == 'live' and speech and not provider.project_packets
            page.screenshot(path=str(out/'live-handoff.png'), full_page=True)
            page.locator('#end').click()
            workspace = open_projects(page)
            workspace.get_by_text('이 아이디어가 나온 말', exact=True).click()
            expect(workspace.locator('blockquote')).to_contain_text(CHILD)
            form = open_record(workspace)
            form.get_by_label('아이는 뭘 해 봤고, 어떤 결과가 나왔나요?', exact=True).fill(FIRST)
            with patch('src.family.inquiry.now', return_value='2026-11-23T18:30:00+00:00'):
                version, = submit(page, form, '이번 기록 저장', 'note')['steps']
            workspace.get_by_text('이번 시도에 조언 남기기', exact=True).click()
            workspace.get_by_label('무엇이 눈에 띄었나요? 다음에 어떤 도움을 주면 좋을까요?', exact=True).fill(FEEDBACK)
            with patch('src.family.inquiry.now', return_value='2026-11-23T18:32:00+00:00'):
                updated = submit(page, workspace, '조언 저장', 'note')
            assert updated['steps'][0]['id'] == version['id']
            assert updated['next_step'] is None

        with family_window(pw, path, **config) as (page, _, provider, speech):
            workspace = open_projects(page)
            expect(workspace.get_by_text(FEEDBACK, exact=True)).to_be_visible()
            expect(workspace.get_by_text('써본 사람의 반응 남기기', exact=True)).to_have_count(0)
            expect(workspace.locator('.agora-project-option')).to_have_count(0)
            assert not provider.project_packets
            options = submit(page, workspace, '막혔을 때 도움받기', 'directions')['options']
            assert len(provider.project_packets) == 1 and len(options) == 2
            expect(workspace.get_by_text(QUESTION, exact=True)).to_be_visible()
            assert workspace.get_by_text('아이가 고른 다음 시도', exact=True).count() == 0
            page.screenshot(path=str(out/'two-directions.png'), full_page=True)
            selected = workspace.locator('.agora-project-option').filter(has_text=options[0]['title'])
            with patch('src.family.inquiry.now', return_value='2026-11-24T18:04:00+00:00'):
                picked = submit(page, selected, '아이가 이걸 골랐어요', 'choose-direction')
            assert picked['next_step'] == CHOICE and len(picked['steps']) == 1
            page.reload()
            workspace = open_projects(page)
            expect(workspace.get_by_text(CHOICE, exact=False).first).to_be_visible()
            form = open_record(workspace)
            form.get_by_text('기록 옵션', exact=True).click()
            form.get_by_label('무엇을 했나요?', exact=True).select_option('REVISION')
            form.get_by_label('아이는 뭘 해 봤고, 어떤 결과가 나왔나요?', exact=True).fill(REVISION)
            with patch('src.family.inquiry.now', return_value='2026-11-24T18:30:00+00:00'):
                revised = submit(page, form, '이번 기록 저장', 'note')
            assert revised['steps'][0]['chosen_direction'] == CHOICE and revised['next_step'] is None
            workspace.get_by_text('아이가 낸 아이디어 적기', exact=True).click()
            workspace.get_by_label('아이는 뭘 해보고 싶어 하나요?', exact=True).fill(OWN)
            with patch('src.family.inquiry.now', return_value='2026-11-24T18:31:00+00:00'):
                own = submit(page, workspace, '아이가 고른 방향 저장', 'choose-direction')
            assert own['next_step'] == OWN and len(provider.project_packets) == 1 and not speech

        with family_window(pw, path, **config) as (page, _, provider, speech):
            workspace = open_projects(page)
            expect(workspace.get_by_text(OWN, exact=False).first).to_be_visible()
            form = open_record(workspace)
            form.get_by_text('기록 옵션', exact=True).click()
            form.get_by_label('무엇을 했나요?', exact=True).select_option('RESULT')
            form.get_by_label('아이는 뭘 해 봤고, 어떤 결과가 나왔나요?', exact=True).fill(RESULT)
            expect(form.get_by_role('button', name='이번 기록 저장')).to_be_disabled()
            form.get_by_label('결과가 처음 정한 기준에 맞는지 확인했어요', exact=True).check()
            with patch('src.family.inquiry.now', return_value='2026-11-25T18:30:00+00:00'):
                done = submit(page, form, '이번 기록 저장', 'note')
            expect(workspace.get_by_text('완료', exact=True)).to_be_visible()
            assert done['status'] == 'COMPLETED' and len(done['steps']) == 3
            assert len({step['evidence']['occurred_at'][:10] for step in done['steps']}) == 3
            assert not provider.project_packets and not speech
            page.screenshot(path=str(out/'finished.png'), full_page=True)
    (out/'result.json').write_text(json.dumps(dict(mode='AUTHORED_ASR_AND_MODEL_FIXTURES',
        paid_requests=0, simulated_days=3, origins=done['origin_evidence'], options=options,
        final_project=done), ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    walk(parser.parse_args().out)
    print('Live conversation to completed project passed in Edge.')
