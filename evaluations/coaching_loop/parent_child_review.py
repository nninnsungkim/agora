"""Human review of literal published sources and separately recorded delivery."""
import argparse
import html
import json
from pathlib import Path

from .parent_child_sources import OUTPUT


def build(out, runs=()):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    audits={}
    for directory in runs:
        audit=json.loads((Path(directory)/'audit.json').read_text(encoding='utf-8'))
        audits[audit['runs'][0]['case_id']]=(Path(directory),audit)
    sections=[]
    for path in sorted(OUTPUT.glob('*.json')):
        case=json.loads(path.read_text(encoding='utf-8'))
        source=case['source']
        turns=''.join('<tr><td>'+str(i)+'<br><small>'+f"{t['start_ms']/1000:.1f}–{t['end_ms']/1000:.1f}s"+'</small></td><td>'+html.escape(t['role'])+'</td><td>'+html.escape(t['text'])+'</td></tr>'
                      for i,t in enumerate(case['source_turns'],1))
        cards='<p class="note">실제 모델 실행 전입니다. 코칭 응답이나 표시 결과를 만들어 넣지 않았습니다.</p>'
        if case['id'] in audits:
            directory,audit=audits[case['id']]
            run=audit['runs'][0]
            items=[]
            for card in run.get('delivery_metrics',[]):
                latest=[e for e in run['events'] if e.get('event_type')=='TRANSCRIPT_FINAL'
                        and e.get('received_at_ms',10**15)<=run['scheduled_opportunity_at_ms']+round(card['at_s']*1000)]
                turn=latest[-1]['turn_id'] if latest else 'none'
                receipt=card['source_final_receipt_to_render_ms']
                timing='미확인' if receipt is None else f'{receipt/1000:.3f}초'
                items.append('<article><b>재생 '+f"{card['at_s']:.3f}"+'초 · 당시 확정 발언 '+html.escape(turn)+
                    '</b><p class="card">'+html.escape(card['message'])+'</p><p class="note">해당 요청의 마지막 확정 입력→render ACK '+timing+
                    ' · 생성 중 후속 확정 발언 '+str(card['new_finals_during_generation'])+'개 · 실제 음성 지연 아님</p></article>')
            cards=''.join(items) or '<p>실제 실행에서 표시된 카드가 없습니다. WAIT·검증 실패·오류는 audit에서 구분합니다.</p>'
            cards='<p class="note">'+html.escape(audit['mode'])+' · '+html.escape(audit['status'])+' · 요청 '+str(audit['paid_calls'])+'회</p>'+cards
            material=run.get('actual_prepared_material') or []
            if material:
                prepared=''.join('<article><b>'+html.escape(option['distinction'])+'</b><p>'+
                    html.escape(option.get('compare') or option.get('move',''))+'</p><p class="note">'+
                    html.escape(option.get('leave_to_child',''))+'</p></article>' for option in material)
                cards+='<details><summary>미리 준비한 탐구 자료 보기 · 표시된 카드 아님</summary><p class="note">실제 코치가 선택하거나 사용하지 않을 수 있는 소재입니다. 입력 전달과 실제 활용은 구분합니다.</p>'+prepared+'</details>'
            lifecycle=[]
            labels={'REPLACE':'발행·교체 승인','RENDER_CONFIRMED':'화면 표시 ACK',
                    'RETAIN':'유지 판단','CLEAR':'제거 승인','REMOVE':'제거 승인','RETIRE':'제거 승인'}
            for event in run.get('presentation_events',[]):
                at=(event['at_ms']-run['scheduled_opportunity_at_ms'])/1000
                lifecycle.append('<tr><td>'+f'{at:.3f}s'+'</td><td>'+
                    html.escape(labels.get(event['action'],event['action']))+'</td><td>'+
                    html.escape(str(event.get('display_id','')).rsplit('_',1)[-1])+'</td><td>'+
                    html.escape(event.get('reason',''))+'</td></tr>')
            if lifecycle:
                cards+='<details open><summary>유지·교체 타임라인</summary><p class="note">화면 표시 ACK와 서버의 유지·제거 판단을 구분합니다. 유지 판단은 부모의 읽기나 교육 효과를 뜻하지 않습니다.</p><table><thead><tr><th>재생 시각</th><th>사건</th><th>카드</th><th>기록된 이유</th></tr></thead><tbody>'+''.join(lifecycle)+'</tbody></table></details>'
            shown={card['message'] for card in run.get('delivery_metrics',[])}
            drafts=[]
            for request in run['requests']:
                message=((request.get('output') or {}).get('guidance') or {}).get('message')
                if request['task']=='COACHING' and message and message not in shown:
                    at=(request['started_at_ms']-run['scheduled_opportunity_at_ms'])/1000
                    drafts.append('<article><b>표시되지 않은 실제 초안 · 요청 시작 '+f'{at:.3f}'+'초</b><p class="card">'+html.escape(message)+
                        '</p><p class="note">부모 화면에 전달된 카드가 아닙니다. 새 통찰의 생성과 실제 전달을 구분하기 위한 진단 기록입니다.</p></article>')
            if drafts:cards+='<details><summary>표시되지 않은 실제 초안 보기</summary>'+''.join(drafts)+'</details>'
        sections.append('<section><h2>'+html.escape(case['topic'])+'</h2><p>'+html.escape(source['citation'])+
            '</p><p><a href="'+html.escape(source['url'],quote=True)+'">출판 원문</a> · <a href="'+html.escape(source['license_url'],quote=True)+
            '">이용 조건</a> · '+str(len(case['source_turns']))+'발언 · '+html.escape(source['child_age'])+'</p><p class="note">'+
            html.escape(source['excerpt'])+' '+html.escape(source['language'])+'</p><div class="columns"><div><h3>출판된 대화 그대로</h3><p class="note">발언을 새로 만들거나 번역·문법 정정하지 않았습니다. 원래 타임스탬프가 없어 실제 소요 시간은 알 수 없습니다.</p><table><thead><tr><th># / 추정 시각</th><th>원래 화자</th><th>원문</th></tr></thead><tbody>'+turns+
            '</tbody></table></div><div><h3>실제 표시된 코칭</h3>'+cards+'</div></div></section>')
    page='''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Little Agora · 실제 부모–아이 원문 검토</title>
<style>body{font:15px/1.65 Arial,sans-serif;color:#202124;background:#f8fafd;margin:0}main{max-width:1300px;margin:auto;padding:36px 28px}h1{font-size:29px;font-weight:500}h2{font-size:23px;font-weight:500}h3{font-size:17px}section{padding:24px;background:white;border:1px solid #dfe3eb;border-radius:20px;margin:28px 0}.columns{display:grid;grid-template-columns:1.15fr 1fr;gap:30px}table{border-collapse:collapse;width:100%;font-size:14px}td,th{border-bottom:1px solid #e8eaed;text-align:left;vertical-align:top;padding:9px}th{color:#5f6368}.note{font-size:13px;color:#5f6368}a{color:#0b57d0}.card{white-space:pre-wrap;background:#eaf1fb;padding:18px;border-radius:16px}article{margin:24px 0}@media(max-width:850px){.columns{grid-template-columns:1fr}main{padding:20px 12px}}</style>
<main><p>Little Agora · Source & delivery review</p><h1>실제 부모–아이 대화로 검토하기</h1><p>짧은 공개 자료의 진단입니다. 실제 10분 세션이나 가족의 학습 효과를 검증한 것으로 해석하지 않습니다. 재생 시간은 추정이며, 화면 표시 시각은 실제 브라우저에서 측정합니다.</p>'''+''.join(sections)+'</main></html>'
    page=page.replace('</style>', '.columns>div:last-child{position:sticky;top:16px;align-self:start;max-height:calc(100vh - 32px);overflow:auto}@media(max-width:850px){.columns>div:last-child{position:static;max-height:none;overflow:visible}}</style>',1)
    page=page.replace('</style>', 'td,th{overflow-wrap:anywhere}.columns>div:last-child table{table-layout:fixed}</style>',1)
    path=out/'source-review.html'
    path.write_text(page,encoding='utf-8')
    return path


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--run',type=Path,action='append',default=[])
    args=parser.parse_args()
    print(build(args.out,args.run))
