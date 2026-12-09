"""Exercise a project from idea to result in Edge without a microphone or model call."""
import argparse
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from tests.ui_onboarding import finish_onboarding

ROOT = Path(__file__).resolve().parents[1]
family_window = runpy.run_path(str(ROOT/'scripts/check-korean-pilot-ui.py'))['family_window']

labels = {
    'en': dict(projects='Projects', new='New project', goal='What do you want to make or find out?',
               finish='How will you know it is finished?', start='Start this project',
               add_milestone='Add a milestone', milestone='What are you working toward next?',
               date='Target date (optional)', focus='Something to practice (optional)',
               save_milestone='Save milestone', record='Record a version', options='Options for this try', body='What did your child try or make?',
               next='What does your child want to try next?', save='Save version', feedback='Add feedback to this version',
               advice='What did you notice? What might help next?', save_advice='Save feedback',
               kind='What happened?', related='Related milestone', reached='We reached this milestone',
               confirm='We checked the result against our goal', complete='Completed'),
    'ko': dict(projects='프로젝트', new='새 프로젝트', goal='어떤 걸 만들거나 알아보고 싶나요?',
               finish='어디까지 하면 완성인가요?', start='프로젝트 시작',
               add_milestone='중간 목표 추가', milestone='다음으로 어디까지 해 볼까요?',
               date='목표일 (선택)', focus='연습해 볼 것 (선택)', save_milestone='중간 목표 저장',
               record='이번 시도 기록하기', options='기록 옵션', body='아이는 뭘 해 봤고, 어떤 결과가 나왔나요?',
               next='아이가 다음에 해 보고 싶은 일은 뭔가요?', save='이번 기록 저장',
               feedback='이번 시도에 조언 남기기', advice='무엇이 눈에 띄었나요? 다음에 어떤 도움을 주면 좋을까요?',
               save_advice='조언 저장', kind='무엇을 했나요?', related='관련 중간 목표',
               reached='이 중간 목표를 달성했어요', confirm='결과가 처음 정한 기준에 맞는지 확인했어요', complete='완료'),
}


def check(out, language):
    name = labels[language]
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        with family_window(pw, Path(directory)/'project.sqlite3', guided_pilot=False, width=430) as (page, family, _, audio):
            if language == 'ko':
                page.locator('#family-language').select_option(language)
            finish_onboarding(page, 'Jamie', 'Robin')
            page.get_by_role('button', name=name['projects'], exact=True).click()
            workspace = page.locator('#projects')
            def toggle(key):
                workspace.get_by_text(name[key], exact=True).first.click()
            def fill(key, value):
                workspace.get_by_label(name[key], exact=True).first.fill(value)
            def submit(key, route):
                with page.expect_response('**/family/project/'+route) as response:
                    workspace.get_by_role('button', name=name[key], exact=True).first.click()
                assert response.value.ok, response.value.json()
                return response.value.json()

            toggle('new')
            fill('goal', 'Make a seed diary' if language == 'en' else '콩이 자라는 과정을 일기로 만들기')
            fill('finish', 'Show a new leaf and explain what helped it grow.' if language == 'en' else
                 '새 잎이 나온 모습을 보여 주고 무엇이 자라는 데 도움이 됐는지 설명한다.')
            project = submit('start', 'start')
            expect(workspace.get_by_role('heading', name=project['goal'])).to_be_visible()
            toggle('add_milestone')
            fill('milestone', 'Compare two windowsill spots' if language == 'en' else '창가 두 자리에서 자라는 모습 비교하기')
            fill('date', '2026-12-04')
            workspace.get_by_label(name['focus'], exact=True).select_option('CRITICAL_THINKING')
            milestone, = submit('save_milestone', 'note')['milestones']
            expect(workspace.locator('.agora-project-list').get_by_text(milestone['text'], exact=True)).to_be_visible()
            toggle('record')
            toggle('options')
            fill('body', 'The seed has roots but no leaf.' if language == 'en' else '콩에서 뿌리가 나왔는데 잎은 아직 없다.')
            fill('next', 'Try the other end of the sill.' if language == 'en' else '창가 반대쪽에도 콩을 하나 놓아 볼래.')
            workspace.get_by_label(name['related'], exact=True).select_option(milestone['id'])
            attempt, = submit('save', 'note')['steps']
            expect(workspace.locator('.agora-project-resume').get_by_text(attempt['evidence']['text'], exact=True)).to_be_visible()
            toggle('feedback')
            fill('advice', 'Give them the same amount of water.' if language == 'en' else '두 콩에 물을 같은 양만큼 줘 보자.')
            version, = submit('save_advice', 'note')['steps']
            advice, = version['feedback']
            expect(workspace.get_by_text(advice['text'], exact=True)).to_be_visible()
            page.reload()
            page.get_by_role('button', name=name['projects'], exact=True).click()
            expect(workspace.get_by_text(advice['text'], exact=True)).to_be_visible()
            toggle('record')
            toggle('options')
            workspace.get_by_label(name['kind'], exact=True).select_option('REVISION')
            fill('body', 'Same water. The sunnier seed opened its first leaf.' if language == 'en' else
                 '물을 똑같이 줬더니 햇빛을 더 받은 콩에서 첫 잎이 나왔다.')
            fill('next', 'Draw the leaf and tell Dad what we changed.' if language == 'en' else '잎을 그리고 아빠한테 뭘 바꿨는지 설명할래.')
            workspace.get_by_label(name['related'], exact=True).select_option(milestone['id'])
            workspace.get_by_label(name['reached'], exact=True).check()
            revised = submit('save', 'note')
            assert revised['milestones'][0]['met'] and revised['steps'][0]['feedback'][0]['id'] == advice['id']
            workspace.get_by_label(name['kind'], exact=True).select_option('RESULT')
            fill('body', 'Robin drew the leaf and explained why we compared two places.' if language == 'en' else
                 '로빈이 잎을 그리고 왜 자리를 두 곳으로 나눠 비교했는지 설명했다.')
            expect(workspace.get_by_role('button', name=name['save'], exact=True)).to_be_disabled()
            workspace.get_by_label(name['confirm'], exact=True).check()
            done = submit('save', 'note')
            expect(workspace.get_by_text(name['complete'], exact=True)).to_be_visible()
            assert done['status'] == 'COMPLETED' and len(done['steps']) == 3
            assert all(row['evidence']['basis'] == 'PARENT_RECORD' for row in done['steps'])
            assert not audio and family.rehearsal.engine is None
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
            assert workspace.locator('.agora-project-record').evaluate_all(
                "rows => rows.every(row => getComputedStyle(row).display === 'block')")
            page.screenshot(path=str(out/'finished-project.png'), full_page=True)
    (out/'result.json').write_text(json.dumps(dict(language=language, versions=3, milestone_reached=True,
        parent_feedback_preserved_after_reload=True, completed=True, audio_streams=0, paid_requests=0)), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--language', choices=labels, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    check(args.out, args.language)
    print('Project walkthrough passed:', args.language)
