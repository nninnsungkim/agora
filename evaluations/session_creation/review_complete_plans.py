"""Build an offline, bilingual blind review of saved planning responses."""
import argparse
import hashlib
from html import escape
import json
from pathlib import Path
import re

from evaluations.coaching_quality.review import STYLE


def label(en, ko):
    return f'<span lang="en">{escape(en)}</span><span lang="ko">{escape(ko)}</span>'


def literal(value):
    return '<pre>' + escape(json.dumps(value, ensure_ascii=False, indent=2)) + '</pre>'


def package(folder):
    groups = {}
    for path in sorted(folder.glob('*.json')):
        match = re.fullmatch(r'([a-z0-9-]+)-([ABC])', path.stem)
        if match:
            name, arm = match.groups()
            entry = json.loads(path.read_text(encoding='utf-8'))
            if entry['case'] != name or entry.get('arm', arm) != arm:
                raise ValueError(f'Filename and recorded condition disagree: {path.name}')
            groups.setdefault(name, {})[arm] = entry
    if not groups:
        raise ValueError('No comparison records found.')
    key, cases = {}, {}
    for name, arms in groups.items():
        if set(arms) != set('ABC'):
            raise ValueError(f'{name}: incomplete comparison')
        by_slot = sorted(arms, key=lambda arm: hashlib.sha256(f'agora-plan-v1/{name}/{arm}'.encode()).digest())
        run_inputs = [(r['request'], r['language'], r.get('packet', {}).get('previous_invitation')) for r in arms.values()]
        if any(row != run_inputs[0] for row in run_inputs):
            raise ValueError(f'{name}: expected matching request, language and prior plan')
        request, language, prior = run_inputs[0]
        key[name] = dict(zip(('1', '2', '3'), by_slot))
        cases[name] = dict(request=request, language=language, prior=prior,
                           options=[{k: arms[arm].get(k) for k in ('brief', 'raw')} for arm in by_slot])
    digest = hashlib.sha256(json.dumps(cases, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return digest, cases, key


def option_html(number, item):
    brief = item['brief']
    title = label('Plan', '계획') + ' ' + str(number)
    if not brief:
        body = '<p>' + label('No usable plan returned.', '열 수 있는 계획이 돌아오지 않았음.') + '</p>'
    else:
        guide = brief.get('session_guide') or {}
        fields = [
            ('Purpose', '목적', brief.get('educational_opportunity')),
            ('Start', '처음 할 말', brief.get('opening')),
            ('Explore', '함께 해 볼 것', guide.get('explore')),
            ('Finish', '마무리', guide.get('wrap_up')),
        ]
        body = '<h4>' + escape(brief['title']) + '</h4>'
        for en, ko, value in fields:
            if value:
                body += '<p><small>' + label(en, ko) + '</small><br>' + escape(value) + '</p>'
        for route in brief.get('inquiry_routes', []):
            body += '<p><small>' + escape(route.get('when', '')) + '</small><br>' + escape(route.get('next', '')) + '</p>'
        for fact in brief.get('background_facts', []):
            body += '<p><b>' + escape(fact.get('title', '')) + '</b><br>' + escape(fact.get('text', '')) + '</p>'
        body += '<details><summary>' + label('Complete delivered plan', '실제 전달된 계획 전체') + '</summary>' + literal(brief) + '</details>'
    if item['raw'] is not None:
        body += '<details><summary>' + label('Full model output', '모델 응답 원문 전체') + '</summary>' + literal(item['raw']) + '</details>'
    return '<article><h3>' + title + '</h3>' + body + '</article>'


def case_html(name, case):
    parts = [f'<section data-case="{name}"><h2>{escape(case["request"])}</h2>']
    if case['prior']:
        parts.append('<details><summary>' + label('Plan before the request', '수정 요청 전 계획') + '</summary>' + literal(case['prior']) + '</details>')
    parts.append('<div class="pair">' + ''.join(option_html(i, item) for i, item in enumerate(case['options'], 1)) + '</div>')
    parts.append('<fieldset><legend>' + label('Which plan would you choose?', '어느 계획을 고르겠어요?') + '</legend><div class="options">')
    options = [('1', 'Plan 1', '계획 1'), ('2', 'Plan 2', '계획 2'), ('3', 'Plan 3', '계획 3'),
               ('tie', 'Tie', '우열 없음'), ('none', 'None work', '쓸 만한 계획 없음'), ('unsure', 'Unsure', '판단 보류')]
    for value, en, ko in options:
        parts.append(f'<label><input type="radio" name="{name}" value="{value}"> ' + label(en, ko) + '</label>')
    parts.append('</div></fieldset><label>' + label('What made the difference?', '어떤 점 때문에 그렇게 골랐나요?') +
                 f'<textarea name="{name}-note" rows="2"></textarea></label></section>')
    return ''.join(parts)


JS = """
const form=document.querySelector('form'), role=document.querySelector('#role');
const language=document.querySelector('#language'), feedback=document.querySelector('#status');
const storageKey=()=> 'agora-plan-review:'+form.dataset.run+':'+role.value;
function changeLanguage(){
  document.documentElement.lang=language.value;
  document.querySelectorAll('option[data-en]').forEach(o=>o.textContent=o.dataset[language.value]);
  feedback.textContent='';
}
function collect(){
  const data=new FormData(form), cases={};
  for(const section of form.querySelectorAll('section')){
    const id=section.dataset.case;
    cases[id]={preference:data.get(id), note:data.get(id+'-note')||''};
  }
  return {version:1, run:form.dataset.run, role:role.value, cases};
}
function restore(){
  form.reset(); feedback.textContent='';
  try {
    const saved=JSON.parse(localStorage.getItem(storageKey())||'null');
    if(!saved || saved.run!==form.dataset.run || saved.role!==role.value) return;
    for(const item of form.querySelectorAll('section')){
      const id=item.dataset.case, record=saved.cases[id];
      if(!record) continue;
      for(const radio of item.querySelectorAll('input')) radio.checked=radio.value===record.preference;
      item.querySelector('textarea').value=record.note||'';
    }
  } catch(e){feedback.textContent=language.value==='ko'?'자동 저장소를 쓸 수 없어요. 응답을 내려받아 주세요.':'Local storage unavailable. Download your review to keep it.';}
}
form.addEventListener('input',()=>{
  try{localStorage.setItem(storageKey(),JSON.stringify(collect()));}
  catch(e){feedback.textContent=language.value==='ko'?'응답을 보관하려면 내려받아 주세요.':'Download your review to keep it.';}
});
document.querySelector('#export').addEventListener('click',()=>{
  const url=URL.createObjectURL(new Blob([JSON.stringify(collect(),null,2)],{type:'application/json'}));
  const a=document.createElement('a'); a.href=url;a.download='agora-plan-review-'+role.value+'.json';a.click();
  setTimeout(()=>URL.revokeObjectURL(url),5000);
});
role.addEventListener('change',restore);language.addEventListener('change',changeLanguage);
changeLanguage();restore();
"""


def build(folder, out):
    digest, cases, _ = package(folder)
    heading = label('Which plan would you bring to the table?', '아이와 어떤 계획으로 앉고 싶나요?')
    intro = label('Read the parent’s request first. Each column shows what the app delivered. Choose for yourself. Judgments from parents and editors are saved separately in this browser.',
                  '부모가 부탁한 말부터 읽어 주세요. 각 칸에는 앱이 실제로 전달한 계획이 담겨 있어요. 부모와 편집자의 선택은 이 브라우저에 따로 저장돼요.')
    controls = ('<div class="controls"><label>' + label('Instructions', '안내 언어') +
                ' <select id="language"><option value="en">English</option><option value="ko">한국어</option></select></label><label>' +
                label('Reviewing as', '평가하는 입장') + ' <select id="role"><option value="parent" data-en="Parent" data-ko="부모">Parent</option>' +
                '<option value="editor" data-en="Editor" data-ko="편집자">Editor</option></select></label></div>')
    style = STYLE + """
    main{max-width:1440px}.pair{grid-template-columns:repeat(3,minmax(0,1fr));align-items:start}
    pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit;font-size:.88rem}article h4{font-size:1.15rem;margin:.4em 0}
    .controls{display:flex;gap:1.2em;flex-wrap:wrap}select{font:inherit;padding:.25em}small{color:#405c50}
    html[lang=en] span[lang=ko],html[lang=ko] span[lang=en]{display:none}summary{padding:.35rem 0}h2{font-size:1.35rem;line-height:1.5}
    @media(max-width:850px){.pair{grid-template-columns:1fr}}"""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Agora · Plan review</title><style>{style}</style></head><body><main><h1>{heading}</h1><p>{intro}</p>{controls}<form data-run="{digest}">{''.join(case_html(k,v) for k,v in cases.items())}</form><button id="export">{label('Download my review','내 응답 내려받기')}</button> <span id="status" role="status"></span></main><script>{JS}</script></body></html>''', encoding='utf-8')


def decode(folder, path):
    digest, _, key = package(folder)
    entry = json.loads(path.read_text(encoding='utf-8'))
    if entry.get('run') != digest or entry.get('role') not in ('parent', 'editor'):
        raise ValueError('Review does not belong to this comparison or is missing its reviewer role.')
    if set(entry['cases']) != set(key):
        raise ValueError('Review case set does not match.')
    for name, result in entry['cases'].items():
        slot = result['preference']
        if slot not in (None, 'tie', 'none', 'unsure') and slot not in key[name]:
            raise ValueError(f'{name}: unknown preference')
        result['condition'] = key[name].get(slot)
    return entry


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('input', type=Path)
    action = cli.add_mutually_exclusive_group(required=True)
    action.add_argument('--out', type=Path)
    action.add_argument('--decode', type=Path)
    args = cli.parse_args()
    if args.decode:
        print(json.dumps(decode(args.input, args.decode), ensure_ascii=False, indent=2))
    else:
        build(args.input, args.out)
