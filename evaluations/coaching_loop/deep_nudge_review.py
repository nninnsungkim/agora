"""Build a local, time-based review of the frozen deep-nudge comparison.

Reads saved evidence only; no provider calls and no automatic quality verdict.
Usage: python -m evaluations.coaching_loop.deep_nudge_review PATH/audit.json
An optional second argument supplies protocol.json (otherwise its sibling).
"""
import argparse
from copy import deepcopy
import json
from pathlib import Path
from urllib.parse import quote


PAGE = r'''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Little Agora · Deeper nudge review</title>
<style>
:root{font:16px/1.5 system-ui,sans-serif;color:#253c34;background:#f5f3ed}*{box-sizing:border-box}body{margin:0}main{max-width:1440px;margin:auto;padding:30px 26px}h1{font-size:31px;line-height:1.2;margin:8px 0 14px}h2{font-size:22px;margin:8px 0}h3{font-size:17px;margin:0 0 10px}h4{font-size:14px;margin:14px 0 5px}p{margin:9px 0}.muted,.time{font-size:13px;color:#65756e}.time{font-variant-numeric:tabular-nums}.badge{display:inline-block;padding:4px 9px;background:#e4ebdf;border:1px solid #bfcdbd;border-radius:5px;font-size:12px;font-weight:650;letter-spacing:.035em}.notice{background:#e9eee3;border-radius:9px;padding:14px 18px;margin:18px 0}.toolbar{display:flex;align-items:center;gap:10px;flex-wrap:wrap}button,select,textarea{font:inherit;color:inherit;border:1px solid #b8c5ba;background:#fffefb;border-radius:6px;padding:8px 11px}button,select{cursor:pointer}button:hover{background:#e7eee1}button:disabled{opacity:.5;cursor:default}input[type=range]{display:block;width:100%;accent-color:#3d7457;margin:17px 0 5px}.columns{display:grid;grid-template-columns:1fr 1fr;gap:20px}.panel{background:#fffefb;border:1px solid #d4ddcf;border-radius:11px;padding:20px;min-width:0}.status{padding:8px 10px;background:#f1f2eb;border-radius:5px;margin:8px 0;min-height:62px;font-size:14px}.transcript{max-height:330px;overflow:auto;border-block:1px solid #e0e5d9;padding:10px 0;margin:10px 0}.turn{padding:5px 0}.who{font-size:11px;letter-spacing:.06em;color:#647568;text-transform:uppercase}.partial{font-style:italic;color:#718077}.card{padding:15px;border-left:4px solid #427759;background:#edf2e6;margin:12px 0;min-height:105px}.empty{border-color:#b5bdb2;background:#f3f3ec}.draft{border:1px dashed #b9c5b3;padding:13px;margin:10px 0;background:#fafaf5}.review{padding:12px 0;border-top:1px solid #dde4d6}.label{font-size:11px;font-weight:650;text-transform:uppercase;letter-spacing:.07em}.evidence{font-size:13px}.late{color:#8a5728}.error{color:#924330}a{color:#2b6751;text-underline-offset:3px}details{margin:16px 0}summary{cursor:pointer;font-size:14px}pre{font-size:12px;white-space:pre-wrap;overflow-wrap:anywhere;max-height:360px;overflow:auto;background:#f0f2e9;padding:12px;border-radius:5px}.links{display:flex;gap:13px;flex-wrap:wrap}.request{padding:10px 0;border-bottom:1px solid #e1e6da}.field{display:grid;gap:6px;margin:13px 0}.form{background:#fffefb;border:1px solid #d4ddcf;border-radius:10px;padding:20px;margin:22px 0}textarea{width:100%;min-height:90px}footer{margin:24px 0;font-size:13px;color:#68796d}#clock{min-width:95px}#position{min-width:60px}.small{font-size:13px}ul{padding-left:22px}.missing{min-height:330px;display:grid;align-content:start}@media(max-width:850px){main{padding:20px 15px}.columns{grid-template-columns:1fr}.transcript{max-height:280px}}
</style><main>
<div class="badge" id="mode"></div><h1>Would this nudge help when it arrives?</h1>
<p>Four fictional conversations. The parent’s visible card, the initial draft, and the model’s later comparison are separate evidence.</p>
<p class="muted" id="runSummary"></p>
<div class="notice"><strong>The conversation never waits for the model.</strong> Each case has a fixed setup or bookkeeping pause from 6.5 to 19 seconds, then more speech. The review window ends at 24 seconds. Later captured work remains visible as late evidence. These pauses are a diagnostic design, not a claim about typical family conversations.</div>
<div class="toolbar"><button id="previous">Previous</button><strong id="position"></strong><button id="next">Next</button><select id="case" aria-label="Conversation case"></select></div>
<h2 id="title"></h2><p id="focus" class="muted"></p><p id="pause" class="small"></p>
<div class="toolbar"><button id="play">Play</button><button id="restart">Restart</button><button id="nextCard">Next displayed card</button><button id="result">See captured result</button><select id="speed" aria-label="Playback speed"><option value="1">1×</option><option value="2">2×</option><option value="4">4×</option></select><span id="clock" class="time"></span></div>
<input id="scrub" type="range" min="0" step="1" aria-label="Seconds after opportunity receipt">
<p class="muted" id="clockNote"></p>
<div id="panels" class="columns"></div>
<details><summary>Draft case criteria — reviewer aids, never model inputs</summary><div id="criteria"></div></details>
<section class="form"><h3>Human quality review</h3><p class="muted">Nothing is pre-rated. The conditions are openly labeled; this is not a blinded comparison. A visible card is not automatically a useful card.</p>
<div class="columns">
<div class="field"><label for="baselineQuality">Baseline: useful added insight at arrival</label><select id="baselineQuality" class="reviewField"><option value="">Not reviewed</option><option>Useful</option><option>Partly useful</option><option>Not useful</option><option>No card — appropriate silence</option><option>No card — missed opportunity</option><option>Uncertain</option></select></div>
<div class="field"><label for="deeperQuality">Deeper nudge: useful added insight at arrival</label><select id="deeperQuality" class="reviewField"><option value="">Not reviewed</option><option>Useful</option><option>Partly useful</option><option>Not useful</option><option>No card — appropriate silence</option><option>No card — missed opportunity</option><option>Uncertain</option></select></div>
</div>
<div class="field"><label for="preference">Which would you use?</label><select id="preference" class="reviewField"><option value="">Not reviewed</option><option>Baseline</option><option>Deeper nudge</option><option>Tie</option><option>Neither</option><option>Uncertain</option></select></div>
<div class="field"><label for="notes">What did it add, and was it still appropriate?</label><textarea id="notes" class="reviewField" placeholder="Cite a turn or time. Consider child ownership, parent insight, repetition, unsupported claims, premature action, and missed opportunities."></textarea></div>
<button id="export">Export entered review</button><span id="saveStatus" class="muted"></span>
</section>
<div class="links"><a id="auditLink">Raw audit.json</a><a id="protocolLink">Frozen protocol.json</a></div>
<footer>Replay times use actual server transcript receipts and measured browser DOM/render acknowledgments. Each column is aligned to its own opportunity receipt. DOM clearing was not recorded: a timed server CLEAR is used to retire a card in this review and is not an exact browser disappearance measurement. Render confirmation does not establish reading, use, learning or child benefit. Later dialogue was authored independently of every model response. Budget blocks are execution limits, not model-quality judgments.</footer>
</main><script>
'use strict';
const DATA=__DATA__;
const $=id=>document.getElementById(id);
const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const sec=x=>Number.isFinite(x)?(x/1000).toFixed(2)+' s':'not captured';
const sentence=x=>typeof x==='string'?x:(x?.message||x?.guidance?.message||(x?JSON.stringify(x):''));
const fields=['baselineQuality','deeperQuality','preference','notes'];
let index=0,at=0,playing=false,last=0,ratings={};
const storage='little-agora-deep-nudge-review-'+DATA.id+'-'+DATA.mode;
try{ratings=JSON.parse(localStorage.getItem(storage)||'{}')}catch{}
const current=()=>DATA.cases[index];
const limit=()=>Math.max(DATA.trial_window_ms,...current().runs.map(r=>r.elapsed_ms||0));
const relative=(r,time)=>Number.isFinite(time)?time-r.anchor_ms:null;
function transcript(r){
 const rows=new Map(current().prior_turns.map((t,i)=>['t'+(i+1),{turn_id:'t'+(i+1),speaker:t[0],text:t[1],context:true}]));
 for(const event of r.transcript)if(event.offset_ms<=at)rows.set(event.turn_id,event);
 return [...rows.values()].map(t=>`<div class="turn ${t.event_type==='TRANSCRIPT_PARTIAL'?'partial':''}"><div class="who">${esc(t.speaker)} · ${esc(t.turn_id)}${t.context?' · earlier context':' · '+sec(t.offset_ms)}${t.event_type==='TRANSCRIPT_PARTIAL'?' · words arriving':''}</div>${esc(t.text)}</div>`).join('');
}
function lastDecision(r){return r.decisions.filter(d=>relative(r,d.decided_at_ms)<=at).at(-1)}
function status(r){
 const d=lastDecision(r),active=r.requests.filter(q=>relative(r,q.started_at_ms)<=at&&(q.completed_at_ms==null||relative(r,q.completed_at_ms)>at));
 const budget=r.budget_blocks.filter(b=>relative(r,b.at_ms)<=at).length;
 let title='No decision yet',detail='';
 if(d){const reasons=(d.reason_codes||[]).join(', '),isBudget=/BUDGET/.test(reasons+' '+(d.error||''));
  if(isBudget){title='BUDGET LIMIT';detail='The run request cap blocked further work; this is not a model-quality verdict.'}
  else if(d.error){title='ERROR';detail=String(d.error)}
  else if(d.issued){title='ISSUED';detail='Governor approved a card. Browser visibility is shown separately below.'}
  else if(['DEFER','SUPPRESS'].includes(d.decision)||d.admission_held){title='WITHHELD';detail=reasons}
  else if(d.decision==='WAIT'){title='WAIT';detail=reasons||'No card selected for this moment.'}
  else{title=d.decision||'No decision';detail=reasons}
 }
 if(active.length)detail+=(detail?' ':'')+active.map(q=>q.task+' in progress').join('; ')+'.';
 if(budget)detail+=' '+budget+' budget block'+(budget===1?'':'s')+' recorded.';
 return `<div class="status"><strong>${esc(title)}</strong><br>${esc(detail)}</div>`;
}
function visibleCard(r){
 let card=null;
 for(const c of r.cards){if(c.visible_offset_ms<=at){if(c.cleared_offset_ms==null||at<c.cleared_offset_ms)card=c;else if(card?.display_id===c.display_id)card=null}}
 if(!card)return `<div class="card empty"><div class="label">Current confirmed card</div><p>No card confirmed visible at this time.</p></div>`;
 const late=card.ack_offset_ms>DATA.trial_window_ms;
 return `<div class="card"><div class="label">Current confirmed card${late?' · late capture':''}</div><p>${esc(card.message)}</p><div class="time">Full opportunity → DOM: ${sec(card.dom_offset_ms)}<br>Full opportunity → render ACK: ${sec(card.ack_offset_ms)}<br>Latest final end → ACK: ${sec(card.latest_final_delay_ms)}</div><p class="muted">Shown in this replay after ${esc(card.measurement)}.${card.untimed_clear?' Later retirement exists, but its time was not recorded.':''}</p>${card.screenshot_url?`<a class="small" href="${esc(card.screenshot_url)}" target="_blank" rel="noopener">Actual browser screenshot</a>`:''}</div>`;
}
function initialDraft(r){
 const draft=r.requests.find(q=>q.task==='COACHING');
 if(!draft||relative(r,draft.started_at_ms)>at)return '<div class="draft muted">Initial draft has not started.</div>';
 if(draft.completed_at_ms==null||relative(r,draft.completed_at_ms)>at)return '<div class="draft muted">Initial draft is generating. It has not been shown as a card.</div>';
 return `<div class="draft"><div class="label">Initial model draft · not display evidence</div><p>${esc(draft.output?.guidance?.message||(draft.error?'No draft: '+draft.error:'No guidance proposed.'))}</p><div class="time">Completed +${sec(relative(r,draft.completed_at_ms))} · request ${sec(draft.completed_at_ms-draft.started_at_ms)}</div></div>`;
}
function reviews(r){
 const rows=r.requests.filter(q=>q.task==='NUDGE_REVIEW'&&relative(r,q.started_at_ms)<=at);
 if(!rows.length)return '<p class="muted">No draft comparison has started by this time.</p>';
 return rows.map(q=>{
  const complete=q.completed_at_ms!=null&&relative(r,q.completed_at_ms)<=at;
  if(!complete)return `<div class="review"><strong>Draft comparison in progress</strong><div class="time">Started +${sec(relative(r,q.started_at_ms))}</div></div>`;
  const out=q.output||{};
  return `<div class="review"><strong>Comparison decision: ${esc(q.error?'ERROR':out.verdict||'No verdict')}</strong><div class="time">Completed +${sec(relative(r,q.completed_at_ms))} · request ${sec(q.completed_at_ms-q.started_at_ms)}</div><h4>Alternative considered</h4><p>${esc(sentence(out.alternative)||'No alternative returned.')}</p><h4>Reason</h4><p>${esc(out.reason||q.error||'No reason captured.')}</p><h4>Selected response</h4><p>${esc((out.response?.guidance?.message||out.guidance?.message)||(out.response?'No guidance selected.':'No response captured.'))}</p><p class="muted">A selected response still requires current validation, Governor admission and browser delivery.</p></div>`;
 }).join('');
}
function requestLog(r){
 const requests=r.requests.filter(q=>relative(r,q.started_at_ms)<=at);
 return requests.map((q,i)=>{
  const done=q.completed_at_ms!=null&&relative(r,q.completed_at_ms)<=at,out=q.output||{};
  let text=done?(q.error?String(q.error):out.guidance?.message||out.reason||'No parent guidance proposed.'):'In progress';
  return `<div class="request"><strong>${i+1}. ${esc(q.task)}</strong><div class="time">Start +${sec(relative(r,q.started_at_ms))}${done?' · end +'+sec(relative(r,q.completed_at_ms)):''}</div>${done&&out.verdict?'<div>Verdict: '+esc(out.verdict)+'</div>':''}<p>${esc(text)}</p></div>`;
 }).join('')||'<p class="muted">No request started.</p>';
}
function panel(r){
 const name=r.condition==='baseline'?'Baseline':'Deeper nudge';
 if(r.missing)return `<article class="panel missing"><h3>${name}</h3><p>No captured run in this audit.</p><p class="muted">No quality judgment can be inferred from missing execution evidence.</p></article>`;
 const count=r.requests.filter(q=>relative(r,q.started_at_ms)<=at).length;
 const errors=[r.harness_error,...r.feed_errors,...r.browser_errors].filter(Boolean);
 return `<article class="panel"><h3>${name}</h3><div class="time">${count} / ${r.requests.length} captured requests started · ${esc(r.status||'status unavailable')}</div>${status(r)}${errors.length?'<p class="error">Capture issue: '+esc(errors.join('; '))+'</p>':''}<h4>Conversation received</h4><div class="transcript">${transcript(r)}</div>${visibleCard(r)}${initialDraft(r)}<h4>Actual draft comparison</h4>${reviews(r)}<details><summary>All requests available at this replay time</summary>${requestLog(r)}</details><details><summary>Decisions available at this replay time</summary><pre>${esc(JSON.stringify(r.decisions.filter(d=>relative(r,d.decided_at_ms)<=at).map(d=>({at_ms:relative(r,d.decided_at_ms),decision:d.decision,reason_codes:d.reason_codes,error:d.error,issued:d.issued,display_id:d.display_id})),null,2))}</pre></details><p class="muted">Max measured feed lateness: ${sec(r.feed_max_lateness_ms)}. Transcript events during requests: ${r.transcript_events_during_requests??'not captured'}.</p></article>`;
}
function render(){
 $('panels').innerHTML=current().runs.map(panel).join('');
 for(const box of document.querySelectorAll('.transcript'))box.scrollTop=box.scrollHeight;
 $('clock').textContent='+'+sec(at);$('scrub').value=at;$('play').textContent=playing?'Pause':'Play';
 $('clockNote').textContent=at>DATA.trial_window_ms?'Late captured evidence: beyond the fixed 24-second review window.':at>=6500&&at<19000?'Fixed setup/bookkeeping pause. It was not extended for a model result.':'Actual receipt-time replay; earlier context is preloaded.';
 $('clockNote').className=at>DATA.trial_window_ms?'muted late':'muted';
}
function load(){
 playing=false;at=0;const c=current();$('position').textContent=(index+1)+' / '+DATA.cases.length;$('case').value=index;
 $('previous').disabled=index===0;$('next').disabled=index===DATA.cases.length-1;$('title').textContent=c.topic;$('focus').textContent=c.focus||'';$('pause').textContent=c.pause_context||'';$('scrub').max=limit();
 for(const f of fields)$(f).value=ratings[c.id]?.[f]||'';
 const review=c.draft_review||{};
 $('criteria').innerHTML=`<p class="muted">DRAFT — assistant-authored design hypotheses, not human-validated ground truth.</p><p>${esc(review.worthwhile_insight||'No case criteria supplied.')}</p><h4>Watch for</h4><ul>${(review.forbidden_shortcuts||[]).map(s=>'<li>'+esc(s)+'</li>').join('')}</ul><p class="muted">Source turns: ${esc((review.source_turn_ids||[]).join(', '))}. ${esc(review.opportunity_status||'')}</p>`;
 $('saveStatus').textContent='';render();
}
function save(){
 ratings[current().id]=Object.fromEntries(fields.map(f=>[f,$(f).value]));
 try{localStorage.setItem(storage,JSON.stringify(ratings));$('saveStatus').textContent=' Saved locally in this browser.'}catch{$('saveStatus').textContent=' Use Export to save entered ratings.'}
}
$('mode').textContent=DATA.fixture?'AUTHORED FIXTURE · NOT MODEL QUALITY':'ACTUAL MODEL RESPONSES · FICTIONAL TEXT';
$('runSummary').textContent=`${DATA.paid_calls} paid requests recorded · ${DATA.requests} total provider requests · human quality review unfilled unless you enter it · child benefit not measured.`;
$('case').innerHTML=DATA.cases.map((c,i)=>`<option value="${i}">${esc(c.topic)}</option>`).join('');
$('auditLink').href=DATA.audit_url;$('protocolLink').href=DATA.protocol_url;
$('case').onchange=()=>{index=Number($('case').value);load()};$('previous').onclick=()=>{index--;load()};$('next').onclick=()=>{index++;load()};
$('play').onclick=()=>{playing=!playing;render()};$('restart').onclick=load;
$('result').onclick=()=>{playing=false;at=limit();render()};$('scrub').oninput=()=>{playing=false;at=Number($('scrub').value);render()};
$('nextCard').onclick=()=>{playing=false;const times=current().runs.flatMap(r=>r.cards||[]).map(c=>c.visible_offset_ms).filter(t=>t>at+1);at=times.length?Math.min(...times):limit();render()};
for(const f of fields)$(f).addEventListener('input',save);
$('export').onclick=()=>{save();const value={schema_version:'coaching.deep-nudge-human-review.v1',audit_id:DATA.id,condition_labels:'OPEN_NOT_BLINDED',reviewer_type:'HUMAN_SELF_ENTERED_NOT_VERIFIED',ratings,child_benefit:'NOT_MEASURED'};const blob=new Blob([JSON.stringify(value,null,2)],{type:'application/json'}),a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='deep-nudge-entered-review.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)};
function tick(t){if(playing){at=Math.min(limit(),at+(t-last)*Number($('speed').value));if(at>=limit())playing=false;render()}last=t;requestAnimationFrame(tick)}
load();if(location.hash==='#result'){at=limit();render()}requestAnimationFrame(tick);
</script></html>'''


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _asset_url(folder, filename):
    """Keep report links local to the artifact directory."""
    parts = (Path(folder) / filename).parts
    if Path(folder).is_absolute() or Path(filename).is_absolute() or '..' in parts:
        return None
    return '/'.join(quote(part) for part in parts if part != '.')


def prepare(audit, protocol):
    """Normalize saved timestamps without assigning educational judgments."""
    cases = protocol.get('cases') or [protocol]
    prepared = []
    for case in cases:
        case_id = case.get('id', protocol.get('id', 'conversation'))
        runs = []
        selected = [r for r in audit.get('runs', [])
                    if r.get('case_id', case_id) == case_id]
        for condition, aliases in [('baseline', ('baseline', 'full_regeneration')),
                                   ('deeper_nudge', ('deeper_nudge', 'relevance_check'))]:
            source = next((r for r in selected if r.get('condition') in aliases), None)
            if source is None:
                runs.append(dict(condition=condition, missing=True))
                continue
            row = deepcopy(source)
            anchor = row.get('opportunity_received_at_ms')
            if not _number(anchor):
                anchor = next((e['received_at_ms'] for e in row.get('events', [])
                               if e.get('turn_id') == 't3' and
                               e.get('event_type') == 'TRANSCRIPT_FINAL' and
                               _number(e.get('received_at_ms'))),
                              row.get('scheduled_opportunity_at_ms', 0))
            transcript = []
            for event in row.get('events', []):
                if event.get('event_type', '').startswith('TRANSCRIPT') and _number(event.get('received_at_ms')):
                    transcript.append({**event, 'offset_ms': event['received_at_ms'] - anchor})
            if not transcript:
                for item in row.get('feed', []):
                    event = item.get('event', {})
                    if _number(item.get('received_response_ms')):
                        transcript.append({**event, 'offset_ms': item['received_response_ms'] - anchor,
                                           'receipt_basis': 'HTTP_RESPONSE_RECEIPT_FALLBACK'})
            transcript.sort(key=lambda e: e['offset_ms'])
            cards = []
            for display in row.get('displays', []):
                ack = display.get('rendered_at_ms')
                if not _number(ack):
                    continue
                message = (display.get('guidance') or {}).get('message', '')
                observed = next((d for d in row.get('dom', []) if d.get('text') == message
                                 and _number(d.get('server_dom_ms'))
                                 and d['server_dom_ms'] >= display.get('issued_at_ms', 0) - 3), None)
                dom = observed.get('server_dom_ms') if observed else None
                metric = next((m for m in row.get('delivery_metrics', [])
                               if m.get('display_id') == display['display_id']), {})
                clear_events = [p for p in row.get('presentation_events', [])
                                if p.get('action') == 'CLEAR' and p.get('display_id') == display['display_id']]
                clears = [p['at_ms'] for p in clear_events if _number(p.get('at_ms'))]
                screenshot = next((s.get('path') for s in row.get('screenshots', [])
                                   if s.get('display_id') == display['display_id']), None)
                cards.append(dict(display_id=display['display_id'], message=message,
                    visible_offset_ms=max(ack, dom if _number(dom) else ack) - anchor,
                    ack_offset_ms=ack - anchor, dom_offset_ms=dom - anchor if _number(dom) else None,
                    cleared_offset_ms=min(clears) - anchor if clears else None,
                    untimed_clear=any(not _number(p.get('at_ms')) for p in clear_events),
                    latest_final_delay_ms=metric.get('latest_final_end_to_render_ack_ms'),
                    measurement='both visible DOM and browser render ACK' if observed else 'browser render ACK; DOM time was not captured',
                    screenshot_url=_asset_url(row.get('artifact_folder', ''), screenshot) if screenshot else None))
            cards.sort(key=lambda c: c['visible_offset_ms'])
            # A later measured card replaces the earlier one at its measured time.
            for previous, current in zip(cards, cards[1:]):
                old_clear = previous['cleared_offset_ms']
                previous['cleared_offset_ms'] = min(old_clear, current['visible_offset_ms']) if old_clear is not None else current['visible_offset_ms']
            requests = [{key: request.get(key) for key in
                         ('task', 'started_at_ms', 'completed_at_ms', 'output', 'error')}
                        for request in row.get('requests', [])]
            runs.append(dict(condition=condition, missing=False, anchor_ms=anchor,
                transcript=transcript, cards=cards, requests=requests,
                decisions=row.get('decisions', []), budget_blocks=row.get('budget_blocks', []),
                status=row.get('status'), harness_error=row.get('harness_error'),
                feed_errors=row.get('feed_errors', []), browser_errors=row.get('browser_errors', []),
                elapsed_ms=row.get('elapsed_ms', 24000),
                feed_max_lateness_ms=row.get('feed_max_lateness_ms'),
                transcript_events_during_requests=row.get('transcript_events_during_requests')))
        prepared.append({**case, 'id': case_id, 'runs': runs})
    return dict(id=protocol.get('id', 'deep-nudges'), mode=audit.get('mode', 'UNSPECIFIED'),
        fixture='FIXTURE' in audit.get('mode', ''), cases=prepared,
        trial_window_ms=protocol.get('protocol', {}).get('trial_window_ms', protocol.get('trial_window_ms', 24000)),
        paid_calls=audit.get('paid_calls', 0), requests=audit.get('requests', 0),
        audit_url='audit.json', protocol_url='protocol.json')


def render(audit, protocol, *, audit_name='audit.json', protocol_name='protocol.json'):
    data = prepare(audit, protocol)
    data.update(audit_url=quote(audit_name), protocol_url=quote(protocol_name))
    encoded = json.dumps(data, ensure_ascii=False).replace('<', '\\u003c')
    return PAGE.replace('__DATA__', encoded)


def build(audit_path, protocol_path=None):
    audit_path = Path(audit_path)
    protocol_path = Path(protocol_path) if protocol_path else audit_path.with_name('protocol.json')
    if protocol_path.parent.resolve() != audit_path.parent.resolve():
        raise ValueError('Keep audit.json and protocol.json in the same artifact folder for local links.')
    audit = json.loads(audit_path.read_text(encoding='utf-8'))
    protocol = json.loads(protocol_path.read_text(encoding='utf-8'))
    output = audit_path.with_name('review.html')
    output.write_text(render(audit, protocol, audit_name=audit_path.name,
                             protocol_name=protocol_path.name), encoding='utf-8')
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('audit', type=Path)
    parser.add_argument('protocol', type=Path, nargs='?')
    args = parser.parse_args()
    print(build(args.audit, args.protocol))
