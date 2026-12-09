"""Standalone review page with exact conversations, cards, evidence, and timing."""
from html import escape
import json


def text(value):
    return escape(str(value))


def write_review(path, audit):
    rows = []
    for case in audit['cases']:
        rows.append(f'<section><h2>{text(case["title"])} <small>{text(case["lens"])}</small></h2>')
        for row in case['checkpoints']:
            key = f'{case["id"]}-{row["checkpoint"]}'
            rows.append(f'<article data-key="{key}"><h3>Moment {row["checkpoint"]}: {text(row["status"])}</h3>')
            for turn in row['new_turns']:
                rows.append(f'<p id="{case["id"]}-{turn["turn_id"]}"><b>{text(turn["speaker"])} · {text(turn["turn_id"])}:</b> {text(turn["text"])}</p>')
            card = row['visible_card']
            if card:
                label = 'New card' if row['status'] == 'CARD' else 'Previous card still visible'
                links = ' '.join(f'<a href="#{case["id"]}-{text(tid)}">{text(tid)}</a>'
                                 for tid in card['guidance']['evidence_turn_ids'])
                rows.append(f'<blockquote><b>{label}</b><p>{text(card["guidance"]["message"])}</p><p>Evidence: {links}</p></blockquote>')
            else:
                rows.append('<p><b>No card visible.</b> Errors, withheld output, and deliberate silence are separate statuses above.</p>')
            rows.append(f'<p>Governor: {text(", ".join(row["decision"]["reason_codes"]))}</p>')
            rows.append(f'<p>Measured request: {row["request_elapsed_ms"]} ms. Text-end to simulated render: '
                        f'{text(row["replay_end_to_synthetic_render_ms"])} ms. This is not device latency.</p>')
            rows.append('<details><summary>Draft timing expectation — not a score</summary>'
                        f'<p>{text(row["draft_target"])}: {text(row["draft_reason"])}</p></details>')
            rows.append('<details><summary>Recorded feedback loop</summary><pre>' +
                        text(json.dumps(row['learning_history'], indent=2, ensure_ascii=False)) + '</pre></details>')
            rows.append('<label>Value <select data-field="value"><option value="">Unreviewed</option>'
                        '<option>Useful</option><option>Generic or repetitive</option><option>Harmful direction</option>'
                        '<option>Silence was useful</option><option>Missed opportunity</option><option>Cannot judge: error or withheld</option></select></label> '
                        '<label>Timing <select data-field="timing"><option value="">Unreviewed</option>'
                        '<option>Too early</option><option>Appropriate</option><option>Too late</option><option>Cannot judge</option></select></label>'
                        '<p><label>Evidence / what you would change<textarea data-field="note" rows="2"></textarea></label></p></article>')
        rows.append('</section>')
    header = f'''<!doctype html><html lang="en"><meta charset="utf-8"><title>Little Agora coaching loop review</title>
<style>body{{font:17px/1.5 system-ui;max-width:900px;margin:40px auto;padding:0 20px;background:#faf9f5;color:#192b2a}}article{{padding:20px;margin:20px 0;background:white;border:1px solid #d3d9d4;border-radius:10px}}h2{{margin-top:45px}}small{{font-size:14px;color:#52645b}}blockquote{{margin:14px 0;padding:14px 20px;background:#edf4ef;border-left:4px solid #426858}}pre{{white-space:pre-wrap;font-size:13px;max-height:450px;overflow:auto}}textarea{{display:block;width:96%}}button,select{{font:inherit;padding:7px}}details{{margin:12px 0}}.warning{{padding:18px;background:#fff1c8}}</style>
<h1>Coaching feedback loop</h1><p class="warning"><b>{text(audit['mode'])}</b><br>
Profile: {text(audit.get('profile', 'v14'))}. Suite: {text(audit.get('suite', 'original'))}.
{len(audit['cases'])} fictional conversations. Fixture responses are authored, not AI performance. Real mode uses model responses to fictional text.
All render acknowledgements are simulated; no parent received these cards. Later dialogue is fixed, not a reaction caused by coaching.
Timing expectations are DRAFT. Human review is pending. Child benefit is not measured.</p>
<p>{audit['checkpoints_executed']} checkpoints; {audit['paid_attempts']} paid attempts. {text(audit['stop_reason'])}.</p>
<p>Read in order. Judge the opportunity with only the conversation above that moment. Distinguish a relevant remark from help that changes what the parent can do.</p>
<button id="export">Export my review</button><p id="saved">Review entries stay on this page until exported.</p>'''
    script = '<script>const runId=' + json.dumps(audit['run_id']) + ';const runMode=' + json.dumps(audit['mode']) + ';' + '''
document.querySelector('#export').addEventListener('click',()=>{
 const selections={}; document.querySelectorAll('article[data-key]').forEach(row=>{
  const entry={};row.querySelectorAll('[data-field]').forEach(el=>entry[el.dataset.field]=el.value);
  selections[row.dataset.key]=entry;
 });
 const data={schema_version:'coaching.loop-human-review.v1',run_id:runId,mode:runMode,scope:'FICTIONAL_REPLAY_PREFERENCE_NOT_CHILD_BENEFIT',selections};
 const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
 const a=document.createElement('a');a.href=url;a.download='little-agora-coaching-loop-review.json';a.click();
 setTimeout(()=>URL.revokeObjectURL(url),1000);document.querySelector('#saved').textContent='Review exported.';
});</script></html>'''
    path.write_text(header + ''.join(rows) + script, encoding='utf-8')
