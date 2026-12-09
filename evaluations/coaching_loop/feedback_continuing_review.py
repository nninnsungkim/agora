"""Local evidence page; reads saved results only, never calls an API."""
import argparse
import html
import json
from pathlib import Path

from .feedback_cases import CASES as INITIAL
from .feedback_continuations import CASES


def build(out):
    out = Path(out)
    esc = lambda value: html.escape(str(value))
    stages = [('baseline','수정 전'),('fixed','미평가 작업·출력 순서 수정'),
              ('independent-fix','조언과 관찰의 범위 명료화')]
    runs = {}
    for folder,label in stages:
        path = out/folder/'result.json'
        if path.exists():
            runs[folder] = (label,json.loads(path.read_text(encoding='utf-8')))
    sections=[]
    for case in CASES:
        initial=next(c for c in INITIAL if c['id']==case['id'])
        opening=''.join('<p><b>'+esc(tid)+' · '+esc(role)+'</b><br>'+esc(text)+'</p>'
                        for tid,role,_,_,text in initial['followup'])
        source=''.join('<tr><td>'+esc(tid)+'<br>'+f'{start/1000:.1f}–{end/1000:.1f}s'+'</td><td>'+
                       esc(role)+'</td><td>'+esc(text)+'</td></tr>'
                       for tid,role,start,end,text in case['turns'])
        phases=[]
        for folder,(label,result) in runs.items():
            row=next((r for r in result['rows'] if r['case_id']==case['id']),None)
            if row is None:
                continue
            checkpoints=[]
            seen=set()
            for item in row['rows']:
                raw=item.get('raw_review')
                observed=[]
                for review in item.get('target_reviews',[]):
                    identity=(tuple(review['parent_use_turn_ids']),tuple(review['child_response_turn_ids']))
                    if identity in seen:
                        continue
                    seen.add(identity)
                    observed.append('<blockquote>'+esc(review['observation'])+'</blockquote><p class="note">부모 '+
                        esc(review['parent_use_turn_ids'])+' · 아이 '+esc(review['child_response_turn_ids'])+
                        ' · '+esc(review['parent_uptake'])+' / '+esc(review['child_response'])+
                        '<br>causal_effect: '+esc(review['causal_effect'])+'</p>')
                error=item.get('candidate_error') or item.get('decision_error')
                rawtext=('<p class="error">새 평가 응답 없음: '+esc(error)+'</p>' if error else
                    '<p>원래 review=null</p>' if raw is None else
                    '<details><summary>원래 모델 평가</summary><pre>'+esc(json.dumps(raw,ensure_ascii=False,indent=2))+'</pre></details>')
                state=('새 후속 관찰 저장' if observed else '기존 관찰 유지' if item.get('target_any_review') else '목표 기회 미기록')
                if error and item.get('target_any_review'):
                    state='기존 관찰 보존 · 이번 요청의 새 판정 아님'
                checks=' · '.join((esc(item.get('status')), '요청 '+f"{item['checkpoint_ms']/1000:.3f}s",
                    '판정 반영 '+f"{item.get('committed_at_ms',item['checkpoint_ms'])/1000:.3f}s"))
                checkpoints.append('<article><h4>'+checks+'</h4><p><b>'+state+'</b> · 원래 c1 인용 '+
                    ('있음' if item.get('original_c1_recorded') else '없음')+'</p>'+''.join(observed)+rawtext+
                    ('<p>격리 '+esc(item['metadata_issues'])+'</p>' if item.get('metadata_issues') else '')+'</article>')
            phases.append('<section class="phase"><h3>'+label+'</h3><p class="note">'+esc(row.get('status'))+
                ' · 원래 기회 '+esc(row['provenance']['target_opportunity_id'])+'</p>'+''.join(checkpoints)+'</section>')
        sections.append('<section><h2>'+esc(case['id'])+'</h2><div class="columns"><div><h3>처음 누락됐던 발언</h3>'+opening+
            '<details><summary>그 뒤 계속 입력한 원문 보기</summary><p class="note">아래 후속 발언은 작성한 가상 대화입니다. 모델 출력에 따라 바꾸지 않았습니다.</p><table>'+source+'</table></details></div><div>'+''.join(phases)+'</div></div></section>')
    page='''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Little Agora · 연속 대화 후속 관찰</title>
<style>body{font:15px/1.65 Arial,sans-serif;color:#202124;background:#f8fafd;margin:0}main{max-width:1250px;margin:auto;padding:32px 24px}h1{font-size:28px;font-weight:500}h2{font-size:22px;overflow-wrap:anywhere}h3{font-size:18px}h4{font-size:13px;font-weight:500;color:#5f6368}section{border:1px solid #dfe3eb;border-radius:18px;background:white;padding:24px;margin:24px 0}.phase{margin:0 0 20px;padding:18px}.columns{display:grid;grid-template-columns:1fr 1.25fr;gap:28px}article{border-top:1px solid #e8eaed;padding:8px 0}blockquote{margin:10px 0;padding:14px 16px;background:#eaf1fb;border-radius:12px;white-space:pre-wrap}.note{font-size:13px;color:#5f6368}table{border-collapse:collapse;font-size:13px}td{padding:9px;border-bottom:1px solid #e8eaed;vertical-align:top}p,pre{overflow-wrap:anywhere}pre{white-space:pre-wrap;font-size:12px}@media(max-width:820px){.columns{grid-template-columns:1fr}main{padding:20px 12px}}</style>
<main><p>Little Agora · 실제 모델 / 제어된 전사 스트리밍</p><h1>대화가 계속되면 빠진 관찰을 나중에 기록하는가?</h1><p>처음 누락됐던 실제 응답 상태를 복원한 뒤, 새 후속 발언을 단어·확정 이벤트로 계속 입력했습니다. 초기 응답은 새 생성이 아니며 후속 모델 응답만 새 호출입니다. 원래 기회 기록과 원래 c1 인용을 따로 표시합니다.</p><p class="note">공개 원문 도입에 작성한 후속 대화를 붙인 진단입니다. 실제 가족의 읽음·활용·학습 효과나 음성 성능 시험이 아닙니다. 화면 카드 전달 시간이 아니라 서버의 관찰 저장 시각입니다. null 후속 평가를 UNKNOWN 판정으로 세지 않습니다.</p>'''+''.join(sections)+'</main></html>'
    target=out/'review.html'
    target.write_text(page,encoding='utf-8')
    return target


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    print(build(parser.parse_args().out))
