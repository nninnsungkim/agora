"""Build a local review of actual responses on the continuing-dialogue clock."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import random


HTML = r'''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Little Agora · Moving conversation review</title>
<style>
:root{font:16px/1.5 system-ui;color:#21372f;background:#f5f3ec}*{box-sizing:border-box}body{margin:0}main{max-width:1320px;margin:auto;padding:30px 28px}h1{font-size:30px;margin:5px 0}h2{font-size:21px;margin:8px 0}h3{font-size:16px;margin:0 0 10px}.eyebrow{letter-spacing:.12em;font-size:12px;text-transform:uppercase;color:#49685b}.muted{color:#65746d;font-size:14px}.notice{padding:13px 18px;background:#e8ede4;border-radius:10px;margin:18px 0}.toolbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap}button,select,textarea{font:inherit;color:inherit;border:1px solid #b9c6bc;background:white;border-radius:7px;padding:8px 12px}button{cursor:pointer}button:hover{background:#e6ece3}button:disabled{opacity:.45;cursor:default}#clock{font-variant-numeric:tabular-nums;min-width:95px}input[type=range]{width:100%;accent-color:#28634e;margin:18px 0}.columns{display:grid;grid-template-columns:1fr 1fr;gap:20px}.panel{background:#fffef9;border:1px solid #d5ded4;border-radius:12px;padding:20px;min-width:0}.transcript{height:330px;overflow:auto;border-top:1px solid #e1e5dd;margin:12px 0;padding-top:10px}.turn{padding:6px 0}.speaker{font-size:12px;letter-spacing:.06em;color:#5a7064;text-transform:uppercase}.partial{color:#677b70;font-style:italic}.card{min-height:112px;padding:15px;border-left:4px solid #3b775e;background:#edf2e8;border-radius:5px}.card p{margin:6px 0}.status{font-size:13px;min-height:40px;color:#576b60}.evaluation{margin-top:22px;padding:20px;background:white;border-radius:10px}.field{display:grid;gap:5px;margin:12px 0}textarea{width:100%;min-height:75px}details{margin:18px 0}summary{cursor:pointer}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px;max-height:400px;overflow:auto}footer{margin:30px 0;font-size:13px;color:#65746d}#cards{min-height:80px}.timing{font-size:12px;color:#5c6b60}.selected{background:#dce7d8}@media(max-width:800px){main{padding:18px}.columns{grid-template-columns:1fr}.transcript{height:250px}}
</style><main>
<div class="eyebrow">Little Agora · Evidence review</div><h1>Would this still help when it arrives?</h1>
<p class="muted">Actual model responses. Fictional dialogue advances during requests. No recorded speech or measured family benefit.</p>
<div class="notice">Cards appear at the measured Governor issuance + simulated render acknowledgment. A withheld draft is never shown as delivered advice. The 50 ms display step is a test simulation.</div>
<div class="toolbar"><button id="prev">Previous</button><strong id="position"></strong><button id="next">Next</button><span id="saved" class="muted"></span></div>
<h2 id="title"></h2><p id="focus" class="muted"></p>
<div class="toolbar"><button id="play">Play</button><button id="reset">Restart</button><button id="nextCard">Next card</button><select id="speed" aria-label="Playback speed"><option value="1">1×</option><option value="2">2×</option><option value="4">4×</option></select><span id="clock"></span></div>
<input id="scrub" aria-label="Conversation time" type="range" min="0" step="1" value="0">
<div class="columns" id="columns"></div>
<section class="evaluation"><h3>Review what was actually displayed</h3>
<div class="field"><label for="preference">Which would you use?</label><select id="preference"><option value="">Not reviewed</option><option>A</option><option>B</option><option>Tie</option><option>Neither</option></select></div>
<div class="columns"><div class="field"><label for="timingA">A: timing and silence</label><select id="timingA"></select></div><div class="field"><label for="timingB">B: timing and silence</label><select id="timingB"></select></div></div>
<div class="field"><label for="notes">What helped, repeated the conversation, or arrived too late?</label><textarea id="notes" placeholder="Refer to a card or a moment on the clock."></textarea></div>
<button id="export">Export review</button></section>
<details><summary>Inspect held drafts and actual request evidence</summary><p class="muted">These drafts were not necessarily delivered. Reviewing them is different from judging the parent's experience.</p><pre id="audit"></pre></details>
<details><summary>Reveal condition labels</summary><p id="labels"></p></details>
<footer>Same model, prompt, evidence, Governor and word schedule. Only analysis reuse changes. One run per condition: differences may reflect model variance. Review is stored in this browser until exported.</footer>
</main><script>
const DATA=__DATA__;
const $=id=>document.getElementById(id), fields=['preference','timingA','timingB','notes'];
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let index=0,at=20000,playing=false,last=0;
const storage='little-agora-moving-review-'+DATA.id;
let ratings={};try{ratings=JSON.parse(localStorage.getItem(storage)||'{}')}catch{}
for(const id of ['timingA','timingB'])$(id).innerHTML=['Not reviewed','Well timed','Too early','Too late','Silence was right','Missed an opportunity','Mixed'].map((s,i)=>`<option value="${i?s:''}">${s}</option>`).join('');
function bounds(){return 250+Math.max(...DATA.cases[index].runs.map(r=>20000+r.elapsed_ms))}
function panel(run,label){
 const rows=new Map(DATA.cases[index].seed.map((t,i)=>['t'+(i+1),{speaker:t[0],text:t[1],event_type:'TRANSCRIPT_FINAL'}]));
 for(const item of run.timeline)if(item.at_ms<=at&&item.kind==='TRANSCRIPT')rows.set(item.event.turn_id,item.event);
 const transcript=[...rows.values()].map(t=>`<div class="turn ${t.event_type==='TRANSCRIPT_PARTIAL'?'partial':''}"><div class="speaker">${esc(t.speaker)}${t.event_type==='TRANSCRIPT_PARTIAL'?' · arriving':''}</div>${esc(t.text)}</div>`).join('');
 const requests=run.requests.filter(r=>r.started_at_ms<=at),inflight=requests.find(r=>r.completed_at_ms>at);
 const decisions=run.timeline.filter(e=>e.kind==='DECISION'&&e.at_ms<=at),decision=decisions.at(-1);
 const cards=run.renders.filter(r=>r.at_ms<=at&&r.card),card=cards.at(-1);
 const message=card?.card?.guidance?.message||card?.card?.message;
 const status=inflight?'Understanding the conversation…':decision?`${decision.decision}: ${decision.reason_codes.join(', ')}`:'Waiting for a completed turn';
 return `<article class="panel"><h3>Coach ${label}</h3><div class="status">${esc(status)}<br>${requests.length} model request${requests.length===1?'':'s'} started</div><div class="transcript">${transcript}</div><div class="card"><span class="eyebrow">${card?'Displayed card':'No card displayed'}</span>${card?`<p>${esc(message||JSON.stringify(card.card))}</p><div class="timing">At ${((card.at_ms-20000)/1000).toFixed(2)} s · ${(card.turn_end_to_simulated_render_ms/1000).toFixed(2)} s after latest turn ended</div>`:'<p>The parent can stay with the conversation.</p>'}</div><div class="timing">${run.speech_events_during_requests} transcript events arrived while a request was in flight.</div></article>`;
}
function render(){const c=DATA.cases[index];$('columns').innerHTML=c.runs.map((r,i)=>panel(r,'AB'[i])).join('');for(const box of document.querySelectorAll('.transcript'))box.scrollTop=box.scrollHeight;$('clock').textContent=((at-20000)/1000).toFixed(2)+' s';$('scrub').value=at-20000;$('play').textContent=playing?'Pause':'Play'}
function load(){playing=false;at=20000;const c=DATA.cases[index];$('position').textContent=`${index+1} / ${DATA.cases.length}`;$('prev').disabled=index===0;$('next').disabled=index===DATA.cases.length-1;$('title').textContent=c.title;$('focus').textContent=c.focus;$('scrub').max=bounds()-20000;for(const field of fields)$(field).value=ratings[c.id]?.[field]||'';$('labels').textContent=c.runs.map((r,i)=>'AB'[i]+': '+r.condition).join(' · ');$('audit').textContent=JSON.stringify(c.runs.map((r,i)=>({label:'AB'[i],requests:r.requests,decisions:r.decisions,renders:r.renders})),null,2);render()}
function save(){ratings[DATA.cases[index].id]=Object.fromEntries(fields.map(f=>[f,$(f).value]));try{localStorage.setItem(storage,JSON.stringify(ratings));$('saved').textContent='Review saved in this browser'}catch{$('saved').textContent='Use Export review to save your ratings'}}
fields.forEach(f=>$(f).addEventListener('input',save));
$('prev').onclick=()=>{index--;load()};$('next').onclick=()=>{index++;load()};$('play').onclick=()=>{playing=!playing;render()};$('reset').onclick=load;
$('scrub').oninput=()=>{playing=false;at=20000+Number($('scrub').value);render()};
$('nextCard').onclick=()=>{playing=false;const times=DATA.cases[index].runs.flatMap(r=>r.renders.map(c=>c.at_ms)).filter(t=>t>at+1);at=times.length?Math.min(...times):bounds();render()};
$('export').onclick=()=>{save();const blob=new Blob([JSON.stringify({schema_version:'coaching.moving-human-review.v1',audit_id:DATA.id,ratings,label_mapping:Object.fromEntries(DATA.cases.map(c=>[c.id,c.runs.map((r,i)=>({label:'AB'[i],condition:r.condition}))]))},null,2)],{type:'application/json'});const link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download='little-agora-moving-coaching-review.json';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000)};
function tick(t){if(playing){at=Math.min(bounds(),at+(t-last)*Number($('speed').value));if(at>=bounds())playing=false;render()}last=t;requestAnimationFrame(tick)}load();requestAnimationFrame(tick);
</script></html>'''


def build(directory):
    directory=Path(directory)
    audit=json.loads((directory/'audit.json').read_text(encoding='utf-8'))
    cases=json.loads((directory/'cases.json').read_text(encoding='utf-8'))
    rng=random.Random(13112026)
    data=dict(id='moving-20261113',cases=[])
    for case in cases:
        runs=[deepcopy(r) for r in audit['runs'] if r['case_id']==case['id']]
        if len(runs)!=2 or any('elapsed_ms' not in r for r in runs):continue
        rng.shuffle(runs)
        data['cases'].append({**case,'runs':runs})
    if not data['cases']:raise ValueError('No complete comparison pairs')
    encoded=json.dumps(data,ensure_ascii=False).replace('<','\u003c')
    (directory/'review.html').write_text(HTML.replace('__DATA__',encoded),encoding='utf-8')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    build(parser.parse_args().directory)
