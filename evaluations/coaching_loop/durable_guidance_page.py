"""Inspect actual delivery and retained/retired cards without collecting scores."""
import argparse
import json
from pathlib import Path

HTML = r'''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Little Agora · Guidance over a continuing conversation</title>
<style>
:root{font:16px/1.6 system-ui;color:#203b36;background:#f5f4ee}body{max-width:1200px;margin:40px auto;padding:0 24px}h1{font-size:30px;line-height:1.2}h2{font-size:20px}p{margin:.7em 0}.muted{color:#62726b;font-size:14px}.bar{display:flex;gap:18px;align-items:center;flex-wrap:wrap}select,button{font:inherit;padding:8px 14px;background:white;border:1px solid #c5d0c9;border-radius:8px}input[type=range]{width:100%}.grid{display:grid;grid-template-columns:1fr 1fr;gap:24px;margin:24px 0}.panel{background:white;border:1px solid #dce2da;border-radius:14px;padding:24px}.guide{font-size:21px;line-height:1.55}.turn{border-left:3px solid #d7e2da;padding-left:12px;margin:16px 0}.turn strong{font-size:13px}.log{max-height:460px;overflow:auto}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:13px}table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid #dce2da;text-align:left;padding:8px;vertical-align:top}.tag{background:#dfebe2;padding:4px 9px;border-radius:6px;font-size:13px}.empty{color:#687972;font-style:italic}@media(max-width:760px){.grid{grid-template-columns:1fr}body{margin:20px auto}.guide{font-size:19px}}
</style><body>
<p class="muted">LITTLE AGORA · ENGINEERING REVIEW</p>
<h1>Useful when you look back.</h1>
<p id="scope"></p><p class="muted">These conversations are fictional. Speech continued on its own schedule while the model worked. A screen sample or render confirmation is not evidence that a parent read or used the advice. No microphone or child outcome was tested.</p>
<div class="bar"><label>Conversation <select id="cases"></select></label><span id="stats" class="tag"></span></div>
<p id="clock"></p><input id="time" aria-label="Conversation time" type="range" min="0" max="100" step=".1" value="32">
<div class="grid"><section class="panel"><h2>Conversation so far</h2><div id="turns" class="log"></div></section><section class="panel"><h2>On the parent's screen</h2><p class="muted">One guide stays in place until it is retired or replaced.</p><div id="card" class="guide"></div><p id="card-meta" class="muted"></p><h2>What changed</h2><div id="changes" class="log"></div></section></div>
<section class="panel"><h2>Scheduled screen observations</h2><p class="muted">Exact text sampled from the customer browser. These are automated observations, not human glances.</p><div id="samples"></div></section>
<section class="panel"><h2>Every model request</h2><p class="muted">All actual outputs, including silence, errors and withheld drafts. No authored answer was supplied to the model.</p><div id="requests"></div></section>
<script id="data" type="application/json">__DATA__</script><script>
const data=JSON.parse(document.querySelector('#data').textContent),$=id=>document.getElementById(id);
const el=(tag,text,cls)=>{const n=document.createElement(tag);n.textContent=text;if(cls)n.className=cls;return n};
const seconds=(ms,anchor)=>((ms-anchor)/1000).toFixed(1)+'s';
data.runs.forEach((r,i)=>{const o=el('option',r.case_id);o.value=i;$('cases').append(o)});
$('scope').textContent=data.mode.includes('FIXTURE')?'Authored fixtures — this page does not demonstrate model quality.':`${data.model} · ${data.reasoning_effort} · ${data.paid_calls} real text-only requests · ${data.status}`;
if(data.scope_note)$('scope').textContent+=' '+data.scope_note;
function render(){
const r=data.runs[Number($('cases').value)],a=r.scheduled_opportunity_at_ms,t=Number($('time').value)*1000+a;
$('clock').textContent=`${Number($('time').value).toFixed(1)} seconds after ${r.timeline_origin||'the opening opportunity'}`;
$('stats').textContent=`${r.delivery_metrics?.length||0} rendered guides · ${r.retained||0} retained decisions`;
const turns=(r.final_transcript||[]).filter(x=>x.end_ms<=t);
$('turns').replaceChildren(...turns.map(x=>{const n=el('div','','turn');n.append(el('strong',x.speaker+' · '+seconds(x.end_ms,a)),el('p',x.text));return n}));
let current=null,confirmed=false;const events=(r.presentation_events||[]).filter(x=>x.at_ms!==null&&x.at_ms<=t);
for(const e of events){if(e.action==='REPLACE'){current=e.display_id;confirmed=false}if(e.action==='CLEAR'&&current===e.display_id){current=null;confirmed=false}if(e.action==='RENDER_CONFIRMED'&&current===e.display_id)confirmed=true}
const card=(r.displays||[]).find(x=>x.display_id===current);
$('card').textContent=card&&confirmed?card.guidance.message:card?'Awaiting browser confirmation.':'No guide displayed at this point.';
$('card').classList.toggle('empty',!confirmed);
$('card-meta').textContent=card&&confirmed?`First rendered ${seconds(card.rendered_at_ms,a)}. ${card.delivery_timing?.final_to_display_ms!=null?`Final transcript receipt → render confirmation: ${(card.delivery_timing.final_to_display_ms/1000).toFixed(3)}s (source ${card.delivery_timing.turn_id}). `:''}Same display ID until an explicit change.`:'';
$('changes').replaceChildren(...events.map(e=>el('p',`${seconds(e.at_ms,a)} · ${e.action}${e.reason?' · '+e.reason:''}`,'muted')));
}
function select(){
const r=data.runs[Number($('cases').value)],a=r.scheduled_opportunity_at_ms;
$('time').max=Math.ceil((r.elapsed_ms||100000)/1000);
$('samples').replaceChildren(...(r.screen_samples||[]).map(s=>{const n=el('div','','turn');n.append(el('strong',(s.actual_offset_ms/1000).toFixed(1)+'s'),el('p',s.visible_text||'No guide on screen.'));return n}));
$('requests').replaceChildren(...r.requests.map((q,i)=>{
 const d=document.createElement('details');d.append(el('summary',`${i+1}. ${q.task} · ${seconds(q.started_at_ms,a)} → ${seconds(q.completed_at_ms,a)}${q.error?' · '+q.error:''}`));
 if(q.response_origin)d.append(el('p',q.response_origin.replaceAll('_',' '),'tag'));
 if(q.output?.guidance){
  d.open=true;
  const delivered=(r.displays||[]).find(c=>c.rendered_at_ms!=null&&c.guidance?.message===q.output.guidance.message);
  d.append(el('p',delivered?'This exact text reached the screen.':'Generated draft — did not reach the parent screen.','muted'),el('pre',q.output.guidance.message,'guide'));
  if(delivered?.delivery_timing?.final_to_display_ms!=null)d.append(el('p',`Full final-transcript-receipt-to-render delay: ${(delivered.delivery_timing.final_to_display_ms/1000).toFixed(3)}s · source ${delivered.delivery_timing.turn_id}.`,'muted'));
 }
 const raw=document.createElement('details');raw.append(el('summary','Full structured response'),el('pre',JSON.stringify(q.output,null,2)));d.append(raw);return d;
}));render();
}
$('cases').onchange=select;$('time').oninput=render;select();
</script></body></html>'''


def build(folder):
    folder=Path(folder)
    data=json.loads((folder/'audit.json').read_text(encoding='utf-8'))
    html=HTML.replace('__DATA__',json.dumps(data,ensure_ascii=False).replace('<','\\u003c'))
    path=folder/'review.html';path.write_text(html,encoding='utf-8');return path


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('folder',type=Path)
    print(build(p.parse_args().folder))
