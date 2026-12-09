"""Offline parent timing review. No product code, network requests or inferred ratings."""
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import quote, urlsplit

from .lunch_source import SOURCE as LUNCH_ORIGINAL


ROOT = Path(__file__).resolve().parents[2]


def _safe_source(value):
    parsed = urlsplit(value)
    if parsed.scheme in ('https', 'http') and parsed.hostname and not (parsed.username or parsed.password):
        return value
    return None


def write_review(out, cases, comparisons):
    """Emit a shareable report. Restricted family transcript text stays in its source file."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    sheet = (ROOT / 'web/review.html').read_text(encoding='utf-8').split('<style>', 1)[1].split('</style>', 1)[0]
    rows = comparisons['rows']
    items, sessions = [], []
    for case in cases:
        cid = case['id']
        restricted = cid.split('-')[0] == 'lunch' or 'redistribution' in str(case.get('rights', '')).lower()
        local = quote(Path(os.path.relpath(LUNCH_ORIGINAL, out)).as_posix(), safe='/') if restricted else None
        credit = case.get('attribution', '')
        license_url = case.get('license_url') or ('https://creativecommons.org/licenses/by/4.0/' if
                                                  case.get('license') == 'CC-BY-4.0' else None)
        origin = case.get('candidate_origin', 'ARCHIVED_REAL_MODEL')
        label = {'ARCHIVED_REAL_MODEL':'저장된 모델 응답', 'FRESH_MODEL_CHECKPOINT':'이번 모델 응답',
                 'FRESH_CONTINUOUS':'실제 연속 재생 · 새 카드 없음',
                 'AUTHORED_TIMING_PROBE':'작성한 비교 문구'}.get(origin, origin)
        sessions.append(dict(id=cid, title=case['title']+' · '+label, source=_safe_source(case['source']),
                             attribution=', '.join(credit) if isinstance(credit, list) else credit,
                             license=_safe_source(license_url) if license_url else None,
                             authored=case.get('candidate_origin') == 'AUTHORED_TIMING_PROBE',
                             local=local, end=case['end_ms'], restricted=restricted,
                             turns=[dict(id=t['id'], at=t['at_ms'], role=t['role'],
                                         text='' if restricted else t['text']) for t in case['turns']]))
        for card in case['cards']:
            matching = [r for r in rows if r['case'] == cid and r['id'] == card['id']]
            matching.sort(key=lambda r: hashlib.sha256(json.dumps(
                [cid, card['id'], r['arm']], ensure_ascii=False).encode()).digest())
            items.append(dict(case=cid, id=card['id'], text=card['text'], paint=card['at_ms'],
                              evidence=card['evidence_ids'], arms=[dict(arm=r['arm'], at=r.get('first_visible_ms', r['offered_ms']),
                              glance=r.get('glance_ms'), status=r['status']) for r in matching]))
    if len({(i['case'], i['id']) for i in items}) != len(items):
        raise ValueError('Duplicate review item')
    packet = dict(sessions=sessions, items=items)
    raw = json.dumps(packet, ensure_ascii=False, sort_keys=True)
    packet['package_id'] = hashlib.sha256(raw.encode()).hexdigest()
    # JSON embedded in an inert script still needs a safe HTML tokenizer boundary.
    data = json.dumps(packet, ensure_ascii=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    html = _HTML.replace('/* BASE_STYLE */', sheet).replace('/* REVIEW_DATA */', data)
    path = out / 'parent-review.html'
    path.write_text(html, encoding='utf-8')
    return path


_HTML = r'''<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'none'; base-uri 'none'; form-action 'none'">
<title>부모 검토 · 코칭을 언제 볼까</title><style>/* BASE_STYLE */
body{color-scheme:light} .pair{display:grid;grid-template-columns:1fr 1fr;gap:1em}
fieldset{min-width:0;border:1px solid ButtonBorder;border-radius:.4em;padding:1em} legend{font-weight:650}
select{width:100%} .evidence{font-weight:600} .wording{white-space:pre-wrap}
@media(max-width:50em){.pair{grid-template-columns:1fr}} :focus-visible{outline:3px solid Highlight}
</style></head><body><main><header><h1>이 코칭을 언제 보고 싶으세요?</h1>
<p>같은 말이라도 내가 미리 읽기 좋은 때와 아이에게 꺼내기 좋은 때가 다를 수 있어요. 두 시점을 따로 고르세요.</p></header>
<section><label>검토자 별칭 <input id="alias" maxlength="48" placeholder="예: 하루"></label>
<label>검토 관점 <select id="role"><option value="">선택</option><option value="PARENT">부모</option><option value="EDUCATOR">교육자</option><option value="OTHER">기타</option></select></label>
<label>대화 고르기 <select id="session"></select></label>
<nav class="toolbar"><button id="prev">이전 코칭</button><strong id="position"></strong><button id="next">다음 코칭</button>
<button id="export">검토 결과 내보내기</button></nav><p id="status" role="status"></p></section>
<section id="source"><h2 id="case-title"></h2><a id="link" target="_blank" rel="noopener noreferrer">출처 보기</a>
<a id="local" target="_blank" rel="noopener noreferrer">이 PC의 급식 대화 원문 열기</a><p id="credit" class="muted"></p>
<a id="license" target="_blank" rel="noopener noreferrer">이용 조건 · CC BY 4.0</a><p id="restricted" class="muted"></p>
<details><summary>처음부터 끝까지 보기</summary><ol id="all"></ol></details></section>
<section><h2>안내가 없어서 아쉬웠던 순간</h2><p>대화 전체에서 놓친 도움이 있다면 가장 먼저 떠오르는 한 곳을 골라 주세요.</p>
<label>발화 <select id="missing"></select></label><label>그때 어떤 도움이 있었으면 했나요? <input id="missing-note" maxlength="700"></label>
<button id="save-missing">이 판단 저장</button></section>
<section id="empty" hidden>이 대화에는 검토할 후보 문구가 없습니다.</section>
<article id="card" hidden><section><h2>검토할 코칭 문구</h2><p id="guidance" class="guidance wording" lang="en"></p><p id="after" class="muted"></p>
<h2>문구가 준비될 때까지의 대화</h2><ol id="near"></ol></section>
<section><h2>유용한 시간대</h2><p>화면에 뜬 시간을 보기 전에 먼저 골라 보세요. 시작과 끝이 같은 발화여도 됩니다.</p><section class="pair" id="windows"></section>
<details id="compare"><summary>두 표시 시점 비교</summary><p>시각은 전사를 재생한 화면에 문구가 처음 나타난 때입니다. 부모가 실제로 읽은 시각은 측정하지 않았습니다.</p><section id="ab" class="pair"></section>
<label>선호하는 표시 시점 <select id="prefer"><option value="">판단 보류</option><option>A</option><option>B</option><option value="TIE">둘 다 괜찮음</option><option value="NEITHER">둘 다 불필요</option></select></label></details>
<label>메모 <textarea id="note" maxlength="2000" placeholder="이미 부모가 물었거나 아이가 혼자 해보고 있었나요?"></textarea></label>
<button id="save">이 코칭의 판단 저장</button></section></article>
<p class="muted">저장한 판단은 이 브라우저에 남습니다. 내보낸 JSON에는 판단과 근거 발화 번호가 들어갑니다. 원문 대화는 포함하지 않습니다.</p>
</main><script type="application/json" id="data">/* REVIEW_DATA */</script><script>
'use strict';
const d=JSON.parse(document.querySelector('#data').textContent);
const $=id=>document.getElementById(id), make=(tag,text)=>{const e=document.createElement(tag);e.textContent=text;return e;};
const clock=ms=>{if(!Number.isFinite(ms))return '표시되지 않음';const s=Math.floor(ms/1000);return Math.floor(s/60)+':'+String(s%60).padStart(2,'0')+'.'+String(Math.round(ms)%1000).padStart(3,'0');};
const option=(parent,val,label)=>{const o=make('option',label);o.value=val;parent.append(o);};
const sides=[['read','부모가 읽기 좋은 때'],['ask','아이에게 꺼내기 좋은 때']];
const rootKey='little-agora-glance:'+d.package_id, key=a=>rootKey+':reviewer:'+a;
let index=0, ratings={}, missing={}, current, session, group=[];
function notice(s){$('status').textContent=s;}
function load(alias){try{const r=JSON.parse(localStorage.getItem(key(alias))||'{}');ratings=r.ratings||{};missing=r.missing||{};$('role').value=r.role||'';}catch{ratings={};missing={};notice('브라우저 저장소를 사용할 수 없습니다. 내보내기로 보관하세요.');}}
function saveLocal(alias){try{localStorage.setItem(key(alias),JSON.stringify({role:$('role').value,ratings,missing}));localStorage.setItem(rootKey+':current',alias);return true;}catch{return false;}}
function itemKey(){return JSON.stringify([current.case,current.id]);}
function turnLine(t){const li=make('li',clock(t.at)+' · '+t.id+' · '+({PARENT:'부모',CHILD:'아이'}[t.role]||t.role)+(t.text?' — '+t.text:''));if(current?.evidence?.includes(t.id))li.className='evidence';return li;}
function windowForm(id,title,prior){
 const f=make('fieldset','');f.append(make('legend',title));
 function select(name,label,list){const l=make('label',label),s=make('select','');s.id=id+'-'+name;l.append(s);f.append(l);for(const [v,w] of list)option(s,v,w);return s;}
 const mode=select('mode','의견',[['','미평가'],['WINDOW','시간대 지정'],['NEVER','이 대화에서는 필요 없음'],['UNSURE','판단하기 어려움']]);
 const opts=[['','발화 선택'],['START','0:00 · 대화 시작'],...session.turns.map(t=>[t.id,clock(t.at)+' · '+t.id+' · '+({PARENT:'부모',CHILD:'아이'}[t.role]||t.role)]),['END',clock(session.end)+' · 대화 끝']];
 const from=select('from','이때부터',opts), to=select('to','이때까지',opts);mode.value=prior?.mode||'';from.value=prior?.from||'';to.value=prior?.to||'';
 function enabled(){from.disabled=to.disabled=mode.value!=='WINDOW';}mode.onchange=enabled;enabled();return f;
}
function show(){
 session=d.sessions.find(s=>s.id===$('session').value);group=d.items.filter(i=>i.case===session.id);current=group[index];$('card').hidden=!current;$('empty').hidden=!!current;
 $('case-title').textContent=session.title;$('link').hidden=!session.source;if(session.source)$('link').href=session.source;
 $('credit').textContent=session.attribution;$('license').hidden=!session.license;if(session.license)$('license').href=session.license;
 $('local').hidden=!session.local;if(session.local)$('local').setAttribute('href',session.local);
 $('restricted').textContent=(session.restricted?'이 화면에는 원문의 시각과 발화 번호만 싣습니다. 굵은 번호가 코칭의 근거입니다.':'굵은 글씨가 코칭의 근거 발화입니다. 시각은 재생 기준입니다.')+
    (session.authored?' 이 문구는 표시 시점 비교를 위해 작성한 예시입니다.':'');
 $('missing').replaceChildren();option($('missing'),'','미평가');option($('missing'),'NONE','놓친 도움 없음');option($('missing'),'UNSURE','판단하기 어려움');
 session.turns.forEach(t=>option($('missing'),t.id,clock(t.at)+' · '+t.id+' · '+({PARENT:'부모',CHILD:'아이'}[t.role]||t.role)));
 $('missing').value=missing[session.id]?.turn||'';$('missing-note').value=missing[session.id]?.note||'';
 $('all').replaceChildren(...session.turns.map(turnLine));$('position').textContent=group.length?(index+1)+' / '+group.length:'0 / 0';$('prev').disabled=index===0;$('next').disabled=index+1>=group.length; if(!current)return;
 $('guidance').textContent=current.text;$('compare').open=false;
 $('after').textContent=current.paint>session.end?'이 문구는 원문이 끝난 뒤에야 준비됐습니다. 대화 중 화면에는 뜨지 않았습니다.':'';
 const available=session.turns.filter(t=>t.at<=current.paint);
 const nearby=available.filter((t,i)=>current.evidence.includes(t.id)||i>=available.length-3);
 $('near').replaceChildren(...nearby.map(turnLine));
 const r=ratings[itemKey()]||{};$('windows').replaceChildren(...sides.map(([id,title])=>windowForm(id,title,r[id])));
 $('prefer').value=r.preference||'';$('note').value=r.note||'';$('ab').replaceChildren();
 current.arms.forEach((a,i)=>{const tag=String.fromCharCode(65+i),block=make('fieldset','');block.append(make('legend',tag+' · '+clock(a.at)));
   const l=make('label','이 표시 시점은 '),s=make('select','');s.id='timing-'+i;
   for(const [k,v] of [['','미평가'],['EARLY','너무 일찍 뜸'],['ACCEPTABLE','적절함'],['LATE','너무 늦게 뜸'],['UNNECESSARY','불필요'],['MISSED','필요한데 못 봄']])option(s,k,v);
   s.value=r.timing?.[i]||'';l.append(s);block.append(l);
   const visible={FULL:'전문이 보임',ABSENT:'화면에 없음',CLIPPED:'일부만 보임',FOLDED:'일부가 접힘',CENSORED:'원문이 먼저 끝남'};
   block.append(make('p','문구가 준비되고 30초 후 · '+(visible[a.status]||a.status)));
   if(Number.isFinite(a.glance)&&a.glance<=session.end){const list=make('ol','');block.append(make('p','그때의 대화 '+clock(a.glance)));session.turns.filter(t=>t.at<=a.glance).slice(-2).forEach(t=>list.append(turnLine(t)));block.append(list);}
   $('ab').append(block);});if(!current.arms.length)$('ab').textContent='이 문구에 대응하는 표시 비교가 없습니다.';
 $('prefer').disabled=current.arms.length!==2;
}
function capture(){
 const alias=$('alias').value.trim();if(!alias){notice('저장할 별칭을 입력하세요.');$('alias').focus();return false;}
 const lost=$('missing').value,memo=$('missing-note').value.trim();if(memo&&!lost){notice('메모와 연결할 발화를 골라 주세요.');return false;}
 if(lost)missing[session.id]={turn:lost,note:memo};else delete missing[session.id];
 if(!current){const ok=saveLocal(alias);notice(ok?'이 브라우저에 저장했습니다.':'내보내기로 저장하세요.');return true;}
 const previous=ratings[itemKey()],r={case:current.case,id:current.id};let touched=false;
 for(const [side] of sides){const m=$(side+'-mode').value,f=$(side+'-from'),l=$(side+'-to');if(m==='WINDOW'&&(!f.value||!l.value||f.selectedIndex>l.selectedIndex)){notice('유용한 구간의 시작과 끝을 순서대로 골라 주세요.');return false;}
 r[side]={mode:m||null,from:m==='WINDOW'?f.value:null,to:m==='WINDOW'?l.value:null};if(m)touched=true;}
 r.preference=$('prefer').value||null;r.note=$('note').value.trim();r.timing=current.arms.map((a,i)=>$('timing-'+i).value||null);
 if(touched||r.preference||r.note||r.timing.some(Boolean)){r.labels=current.arms.map(a=>a.arm);ratings[itemKey()]=r;}else if(previous) delete ratings[itemKey()];
 const ok=saveLocal(alias);notice(ok?'이 브라우저에 저장했습니다.':'브라우저에서 보관할 수 없습니다. 내보내기로 저장하세요.');return true;
}
function nav(n){if($('alias').value.trim()&&!capture())return;index+=n;show();}
d.sessions.forEach(s=>option($('session'),s.id,s.title));try{$('alias').value=localStorage.getItem(rootKey+':current')||'';}catch{}
load($('alias').value.trim());$('alias').onchange=()=>{load($('alias').value.trim());show();};$('role').onchange=()=>{const a=$('alias').value.trim();if(a)saveLocal(a);};
$('session').onchange=()=>{if($('alias').value.trim()&&!capture()){$('session').value=session.id;return;}index=0;show();};
$('prev').onclick=()=>nav(-1);$('next').onclick=()=>nav(1);$('save').onclick=capture;$('save-missing').onclick=capture;
$('export').onclick=()=>{if(!capture())return;const v={schema:'agora.parent-glance-review.v1',package_id:d.package_id,reviewer:$('alias').value.trim(),role:$('role').value||null,ratings:Object.values(ratings),unprompted:missing};
const u=URL.createObjectURL(new Blob([JSON.stringify(v,null,2)],{type:'application/json'})),a=document.createElement('a');a.href=u;a.download='little-agora-parent-timing-review.json';a.click();setTimeout(()=>URL.revokeObjectURL(u),30000);};
show();
</script></body></html>'''
