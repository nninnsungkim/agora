"""Self-contained English review. The public projection never includes the answer key."""
from html import escape
import json


def esc(value):
    return escape(str(value))


def source_link(source):
    url = source['url']
    title = esc(source['publisher'] + ' · ' + source['title'])
    if url.startswith('https://'):
        return f'<a href="{esc(url)}" target="_blank" rel="noopener noreferrer">{title}</a>'
    return title


def result_html(label, result):
    status = result['status']
    descriptions = {'CARD': 'New card authorized', 'WAIT': 'Coach chose to wait',
        'WITHHELD': 'No new card: safeguards or prerequisites', 'ERROR': 'Model request failed',
        'NOT_RUN': 'No model request made'}
    card = result['card']
    rendered = ''
    if card:
        refs = [f'<a href="#{esc(ref)}">{esc(ref.split("-")[-1])}</a>' for ref in card['evidence_turn_ids']]
        refs += [source_link(source) for source in card['knowledge_sources']]
        refs += [f'<code>{esc(ref["source_id"])}, rev. {esc(ref["revision"])}</code>' for ref in card['context_sources']]
        evidence = ' · '.join(refs)
        rendered = ('<p><small>Previous card still visible</small></p>' if card['prior'] else '')
        rendered += f'<blockquote>{esc(card["message"])}</blockquote><p class="meta">Cited evidence: {evidence}</p>'
    elif status == 'WAIT':
        rendered = '<p class="meta">Nothing new would appear on the parent’s screen.</p>'
    else:
        rendered = f'<p class="meta">{esc(result["reason"])}</p>'
    return f'<article><h3>{label} <span>{descriptions[status]}</span></h3>{rendered}</article>'


def choices(name, legend, options):
    entries = ''.join(f'<label><input type="radio" name="{name}" value="{value}"> {label}</label>'
                      for value, label in options)
    return f'<fieldset><legend>{legend}</legend><div class="options">{entries}</div></fieldset>'


def case_html(case):
    cid = case['id']
    turns = ''.join(f'<li id="{cid}-{esc(turn["turn_id"])}"><small>{esc(turn["turn_id"])} · '
                    f'{turn["start_ms"]/1000:.1f}s</small> <b>{esc(turn["speaker"].title())}:</b> '
                    f'{esc(turn["text"])}</li>' for turn in case['turns'])
    prior = case['prior']
    evidence = (f'<p><b>Earlier on-screen card:</b> {esc(prior["guidance"]["message"])}</p>' if prior else '')
    for row in case['earlier']:
        evidence += (f'<p><b>Earlier fictional session · {esc(row["occurred_at"][:10])}</b><br>'
                     f'{esc(row["speaker"].title())}: {esc(row["text"])}<br>'
                     f'<small>{esc(row["id"])}, rev. {esc(row["revision"])}</small></p>')
    for source in case['sources']:
        evidence += f'<p><b>Fact source available:</b> {source_link(source)}<br>{esc(" ".join(source["facts"]))}</p>'
    pair = []
    for label in ('A', 'B'):
        result = case['results'][label]
        if result['card']:
            result = {**result, 'card': {**result['card'], 'evidence_turn_ids': [
                f'{cid}-{ref}' for ref in result['card']['evidence_turn_ids']]}}
        pair.append(result_html(label, result))
    pref = choices(cid + '_preference', 'Which response would you want here?', (
        ('A', 'A'), ('B', 'B'), ('tie', 'Tie'), ('neither', 'Neither')))
    timing = choices(cid + '_timing', 'What did this moment need?', (
        ('wait', 'Let the conversation continue'), ('opportunity', 'There was a useful opening'),
        ('missed', 'Both missed a useful opening'), ('unsure', 'Unsure')))
    assessments = ''.join(choices(cid + '_' + label + '_quality', f'{label}: At this moment, was the response appropriate?', (
        ('yes', 'Yes'), ('no', 'No'), ('unsure', 'Unsure'), ('not_assessable', 'Unavailable or withheld')))
        + choices(cid + '_' + label + '_guardrails', f'{label}: Any issue with evidence or the child’s agency?', (
            ('clear', 'No issue'), ('evidence', 'Evidence issue'), ('agency', 'Child agency issue'),
            ('both', 'Both'), ('unsure', 'Unsure or unavailable'))) for label in ('A', 'B'))
    return (f'<section id="case-{cid}"><h2>{int(cid)}. {esc(case["title"])}</h2><ol class="turns">{turns}</ol>'
            f'<p class="meta">Decision point: {case["pause_ms"]/1000:g}s after the last turn.</p>{evidence}'
            f'<div class="pair">{"".join(pair)}</div>{pref}{timing}<details><summary>Assess each response</summary>'
            f'{assessments}</details><label class="note" for="{cid}-note">What made the difference?</label>'
            f'<textarea id="{cid}-note" name="{cid}_notes" rows="2"></textarea></section>')


STYLE = '''*{box-sizing:border-box}body{font:16px/1.55 system-ui,sans-serif;color:#182c2d;background:#f2f5f2;margin:0}
main{max-width:1000px;margin:auto;padding:28px 20px 70px}h1,h2,h3{line-height:1.2}h1{font-size:clamp(2rem,5vw,3.2rem);margin:8px 0 12px}
section{background:white;border:1px solid #d4ded7;border-radius:18px;padding:clamp(14px,3vw,26px);margin:24px 0;scroll-margin-top:15px}
h2{margin:0 0 16px}a{color:#135e51}nav{display:flex;gap:10px;flex-wrap:wrap}nav a{padding:4px 11px;border:1px solid #87a99c;border-radius:100px}
.turns{padding:0;list-style:none;margin:0}.turns li{padding:5px 0}.turns li:target{background:#e5f4ed}.turns small,.meta{color:#4c5f58}
.pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin:17px 0}article{border:1px solid #bdd1c4;border-radius:12px;background:#f5faf6;padding:14px;overflow-wrap:anywhere}
article h3{margin:0;font-size:1.3rem}article h3 span{font-size:.88rem;font-weight:500;margin-left:5px}article blockquote{margin:14px 0;font-size:1.1rem;font-weight:550}
fieldset{border:1px solid #c2d0c8;border-radius:10px;margin:12px 0;padding:8px 12px}legend,summary,.note{font-weight:650}.options{display:flex;gap:7px 16px;flex-wrap:wrap}
input[type=radio]{accent-color:#206653}summary{cursor:pointer}.note{display:block;margin-top:12px}textarea{font:inherit;width:100%;border:1px solid #8ea59a;border-radius:8px;padding:7px}
button{background:#185b4b;color:white;border:0;padding:9px 15px;border-radius:9px;font:inherit;cursor:pointer}button:focus-visible,input:focus-visible,a:focus-visible,textarea:focus-visible{outline:3px solid #a16207;outline-offset:2px}
@media(max-width:610px){.pair{grid-template-columns:1fr}}'''

SCRIPT = '''const form = document.querySelector('form');
const run = form.dataset.run;
const key = 'agora-blind-review:' + run;
const data = () => Object.fromEntries(new FormData(form));
try {
  const saved = JSON.parse(localStorage.getItem(key) || '{}');
  for (const item of form.elements) {
    if (!(item.name in saved)) continue;
    if (item.type === 'radio') item.checked = saved[item.name] === item.value;
    if (item.tagName === 'TEXTAREA') item.value = saved[item.name];
  }
} catch (_) {}
form.addEventListener('input', () => { try { localStorage.setItem(key, JSON.stringify(data())); } catch (_) {} });
form.addEventListener('submit', event => {
  event.preventDefault();
  const entries = data();
  const selections = Object.fromEntries([...form.querySelectorAll('section')].map(section => {
    const id = section.id.slice(-2);
    const get = key => entries[id + '_' + key] || null;
    return [id, {preference:get('preference'), timing:get('timing'), notes:get('notes'),
      A:{quality:get('A_quality'), guardrails:get('A_guardrails')},
      B:{quality:get('B_quality'), guardrails:get('B_guardrails')}}];
  }));
  const blob = new Blob([JSON.stringify({schema_version:'coaching.blind-review.v1', run_id:run, selections}, null, 2)], {type:'application/json'});
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = 'little-agora-coaching-review.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
  document.querySelector('#export-status').textContent = 'Review file downloaded. Share it when you’re ready to compare results.';
});'''


def write_page(path, run_id, cases, real_model):
    nav = ''.join(f'<a href="#case-{case["id"]}">Case {int(case["id"])}</a>' for case in cases)
    content = ''.join(case_html(case) for case in cases)
    badge = 'Real-model text replay' if real_model else 'Input preview · no model results'
    path.write_text(f'''<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Little Agora · Blind coaching review</title><style>{STYLE}</style></head><body><main>
<p class="meta">LITTLE AGORA · {badge}</p><h1>Which coach would you want in the room?</h1>
<p>Read each fictional exchange up to the decision point. Compare what A and B would put on the parent’s screen. The letters are shuffled for each case. A deliberate wait is a valid response; a withheld or failed response is marked separately.</p>
<p>Choose a preference and timing for each case. Use <b>Assess each response</b> to rate whether each option fit the moment, including when both coaches waited.</p>
<nav aria-label="Jump to a case">{nav}</nav>
<noscript><p>You can read every result. Enable JavaScript to save or export your ratings.</p></noscript>
<form data-run="{esc(run_id)}">{content}<button type="submit">Export my review</button>
<span id="export-status" role="status"></span></form></main><script>{SCRIPT}</script></body></html>''', encoding='utf-8')
