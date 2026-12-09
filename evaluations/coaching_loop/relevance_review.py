"""Show preserved insights and actual relevance decisions on the moving clock."""
import argparse
import json
from pathlib import Path

PAGE = r'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Little Agora · Insight relevance</title><style>
*{box-sizing:border-box}body{margin:0;background:#f4f3ec;color:#233b32;font:16px/1.5 system-ui}main{max-width:1200px;margin:auto;padding:32px 24px}h1{font-size:30px}h2{font-size:20px}h3{font-size:16px;margin-top:0}.muted{color:#63776b;font-size:14px}.notice{background:#e5ecdf;padding:15px;border-radius:9px;margin:20px 0}.bar{display:flex;gap:12px;align-items:center;flex-wrap:wrap}button,select{font:inherit;border:1px solid #bac8bb;border-radius:6px;background:#fffef9;padding:8px 12px;color:inherit;cursor:pointer}input{width:100%;accent-color:#27674d;margin:15px 0}.grid{display:grid;grid-template-columns:1fr 1fr;gap:22px}.panel{padding:20px;background:#fffef9;border:1px solid #d6ded0;border-radius:12px;min-width:0}.turn{padding:8px 0}.who{font-size:12px;color:#6b7f71;letter-spacing:.04em}.partial{font-style:italic;color:#718474}.insight{padding:15px;border-left:4px solid #397357;background:#edf2e7}.check{padding:14px 0;border-bottom:1px solid #dce3d7}.verdict{font-weight:600}.time{font-variant-numeric:tabular-nums;color:#607767;font-size:13px}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:380px;overflow:auto;font-size:12px}details{margin-top:24px}summary{cursor:pointer}footer{margin-top:24px;color:#607767;font-size:14px}@media(max-width:780px){.grid{grid-template-columns:1fr}main{padding:20px}}
</style><main><div class="muted">LITTLE AGORA · ACTUAL MODEL CHECKS</div><h1>Keep the insight. Check what changed.</h1>
<p>One preserved insight, with new words arriving during a smaller relevance check.</p>
<div class="notice">Six new paid checks. Initial insights are actual responses from the earlier run, replayed from its audit. New dialogue is fictional. No new advice was generated, and no card was displayed in these three cases.</div>
<div class="bar"><select id="case" aria-label="Conversation case"></select><button id="play">Play</button><button id="reset">Restart</button><button id="end">See result</button><span id="clock" class="time"></span></div>
<input id="scrub" aria-label="Conversation time" type="range" min="0" step="1"><p id="goal" class="muted"></p>
<div class="grid"><article class="panel"><h2>Conversation</h2><div id="transcript"></div></article><article class="panel"><h2>Preserved insight</h2><div class="muted">Unshown draft · unchanged words from the earlier model response</div><p id="insight" class="insight"></p><h3>Relevance checks</h3><div id="checks"></div><p id="outcome" class="muted"></p></article></div>
<details><summary>Actual input, output and decision audit</summary><pre id="audit"></pre></details>
<footer>KEEP does not bypass the Governor. An overtaken check cannot authorize display. WAIT retains the insight; DROP removes it. Timings are model-check durations, not microphone-to-screen latency. No human quality rating or child benefit is claimed.</footer>
</main><script>
const DATA=__DATA__,$=id=>document.getElementById(id),esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let idx=0,at=21000,play=false,last=0;const names=['Useful idea through an aside','Child independently takes over','A story character is not the child'];
$('case').innerHTML=names.map((s,i)=>`<option value="${i}">${s}</option>`).join('');
const end=()=>21000+DATA.runs[idx].elapsed_ms+100;
function render(){const r=DATA.runs[idx],rows=new Map(r.seed_transcript.map(t=>[t.turn_id,t]));for(const e of r.timeline)if(e.at_ms<=at)rows.set(e.event.turn_id,e.event);
$('transcript').innerHTML=[...rows.values()].map(t=>`<div class="turn ${t.event_type==='TRANSCRIPT_PARTIAL'?'partial':''}"><div class="who">${esc(t.speaker)}${t.event_type==='TRANSCRIPT_PARTIAL'?' · arriving':''}</div>${esc(t.text)}</div>`).join('');
$('checks').innerHTML=r.checks.filter(c=>c.started_at_ms<=at).map((c,i)=>{const done=c.completed_at_ms<=at,decision=r.decisions.find(d=>d.relevance_check?.checked_state_version===c.input.state_version&&d.decided_at_ms<=at),verdict=c.output?.verdict;
let disposition='';if(decision){disposition=decision.reason_codes.includes('STALE_STATE_INVALIDATED')?'New speech arrived during this check. Insight retained; display withheld.':decision.reason_codes.includes('RELEVANCE_WAIT')?'Insight retained. No card now.':decision.reason_codes.includes('RELEVANCE_DROP')?'Insight removed. No card.':decision.reason_codes.join(', ')}
return `<div class="check"><div class="verdict">Check ${i+1} · ${done?esc(verdict||'ERROR'):'In progress…'}</div><div class="time">Started +${((c.started_at_ms-21000)/1000).toFixed(2)} s${done?' · took '+((c.completed_at_ms-c.started_at_ms)/1000).toFixed(2)+' s':''}</div>${done?`<p>${esc(c.output?.reason||c.error)}</p><div class="muted">${esc(disposition)}</div>`:''}</div>`}).join('')||'<p class="muted">Check has not started.</p>';
$('outcome').textContent='No card displayed.';$('clock').textContent=((at-21000)/1000).toFixed(2)+' s';$('scrub').value=at-21000;$('play').textContent=play?'Pause':'Play'}
function load(){play=false;at=21000;const r=DATA.runs[idx];$('scrub').max=end()-21000;$('goal').textContent=r.hypothesis;$('insight').textContent=r.original_guidance.message;$('audit').textContent=JSON.stringify(r,null,2);render()}
$('case').onchange=()=>{idx=Number($('case').value);load()};$('play').onclick=()=>{play=!play;render()};$('reset').onclick=load;$('end').onclick=()=>{play=false;at=end();render()};$('scrub').oninput=()=>{play=false;at=21000+Number($('scrub').value);render()};
function tick(t){if(play){at=Math.min(end(),at+t-last);if(at>=end())play=false;render()}last=t;requestAnimationFrame(tick)}load();requestAnimationFrame(tick);
</script></html>'''


def build(path):
    path=Path(path)
    data=json.loads((path/'audit.json').read_text(encoding='utf-8'))
    assert data['paid_calls']==6 and len(data['runs'])==3 and all(not r['renders'] for r in data['runs'])
    (path/'review.html').write_text(PAGE.replace('__DATA__',json.dumps(data,ensure_ascii=False).replace('<','\u003c')),encoding='utf-8')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('path',type=Path)
    build(parser.parse_args().path)
