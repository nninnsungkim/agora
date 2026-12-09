"""Build the portable editorial reader using the same briefs served by the app."""
import argparse
from html import escape as h
from pathlib import Path

from src.session_library import prepare_library, shelf


def article(brief, ko):
    def section(title, body):
        return f'<h3>{title}</h3><p>{h(body)}</p>'
    guide = brief['session_guide']
    out = ''
    if brief.get('reading_point'):
        out += section('함께 읽은 대목' if ko else 'Where to stop reading', brief['reading_point'])
    if brief.get('event_date'):
        out += section('사건 기준일' if ko else 'Event date',brief['event_date'])
    out += section('무엇을 알아볼까' if ko else 'What you can figure out', brief['educational_opportunity'])
    out += section('처음 꺼낼 말' if ko else 'Start here',brief['opening'])
    out += section('함께 할 일' if ko else 'Explore together',guide['explore'])
    out += '<dl>' + ''.join(f'<dt>{h(b["said"])}</dt><dd>{h(b["reply"])}</dd>'
                             for b in brief['parent_briefing']['responses']) + '</dl>'
    out += section('마칠 때' if ko else 'A way to finish',guide['wrap_up'])
    if brief.get('background_facts'):
        out += '<details class="reading"><summary>' + ('부모가 미리 읽을 자료' if ko else 'Parent reading') + '</summary>'
        for fact in brief['background_facts']:
            out += section(h(fact['title']),fact['text']) + f'<a href="{h(fact["url"],quote=True)}">{h(fact["publisher"])}</a>'
        out += '</details>'
    return out


def render(path):
    sections = []
    for lang in ('ko','en'):
        ko = lang == 'ko'
        out = []
        for genre in shelf(lang):
            rows = []
            for entry in genre['items']:
                b = prepare_library(entry['id'])
                body = article(b, ko)
                if b.get('alternate_intent'):
                    other = prepare_library(b['alternate_intent']['id'])
                    body += '<details><summary>' + h(other['title']) + '</summary>' + article(other,ko) + '</details>'
                rows.append(f'<details class="work" id="{lang}-{b["library_id"]}"><summary>{h(b["title"])}</summary>{body}</details>')
            out.append(f'<section id="{lang}-{genre["genre"]}"><h2>{h(genre["title"])} <small>{len(rows)}</small></h2>{"".join(rows)}</section>')
        nav = ''.join(f'<a href="#{lang}-{g["genre"]}">{h(g["title"])}</a>' for g in shelf(lang))
        sections.append(f'<main lang="{lang}"' + ('' if ko else ' hidden') + f'><nav>{nav}</nav>{"".join(out)}</main>')
    html = """<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Agora · Session library</title><style>
*{box-sizing:border-box}body{color:#1d2824;background:#fafaf7;max-width:800px;padding:24px;margin:auto;font:17px/1.65 system-ui,sans-serif;word-break:keep-all;overflow-wrap:anywhere}
header{display:flex;align-items:center;justify-content:space-between;border-bottom:2px solid #365b48}h1{font-size:1.6rem}h2{margin-top:2rem}h3,dt{font-size:1rem;font-weight:650;margin-bottom:0}p,dd{margin:.25rem 0 .9rem}details{margin:.4rem 0;padding:.6rem .8rem;border:1px solid #ced6cf;border-radius:.35rem;background:white}summary,button{cursor:pointer}summary{font-weight:600}a{color:#245438}nav,header div{display:flex;flex-wrap:wrap;gap:.4rem 1rem}nav{margin:1rem 0}button{font:inherit;padding:.3rem .6rem}button[aria-pressed=true]{background:#244c36;color:white}.reading{background:#f1f5ee}small{font-size:.75em;color:#526859}</style>
<header><h1>Agora · <span id="heading">수업 100편</span></h1><div><button id="ko">한국어</button><button id="en">English</button></div></header>"""
    html += ''.join(sections) + """<script>
function show(lang){document.documentElement.lang=lang;document.querySelectorAll('main').forEach(m=>m.hidden=m.lang!==lang);
for(const k of ['ko','en'])document.getElementById(k).setAttribute('aria-pressed',String(k===lang));
document.getElementById('heading').textContent=lang==='ko'?'수업 100편':'100 sessions'}
function address(){const target=document.getElementById(location.hash.slice(1));if(!target?.closest('main'))return;
show(target.closest('main').lang);if(target.matches('details'))target.open=true;target.scrollIntoView()}
for(const k of ['ko','en'])document.getElementById(k).onclick=()=>{history.replaceState(null,'',location.pathname+location.search);show(k)};
show('ko');address();addEventListener('hashchange',address)</script></html>"""
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(html,encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('out',type=Path)
    render(parser.parse_args().out)
