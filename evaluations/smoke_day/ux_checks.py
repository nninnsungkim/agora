"""F stage: accessibility, small-screen layout and wording checks on the shipping screens. Free.

Usage (repository root; axe-core path from `npm install axe-core`):
    python -m evaluations.smoke_day.ux_checks --axe node_modules/axe-core/axe.min.js --out reports/smoke-20261128/ux

F-03  No horizontal scrolling at 390 px on home, plan, live session and review.
F-04  axe-core: serious and critical violations per screen; tap targets smaller than 24 x 24 px.
F-05  Wording: Korean tone consistency (해요체 vs 합니다체), jargon, long lines (Toss-style weed cutting).
"""
import argparse
from contextlib import ExitStack, closing
import json
from pathlib import Path
import re
from secrets import token_hex
import sys
from threading import Thread
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
RESULTS = []


def record(check_id, title, status, detail, severity='INFO', **data):
    RESULTS.append(dict(id=check_id, title=title, status=status, severity=severity, detail=detail, **data))
    print(f'{check_id:<6} {status:<5} {severity:<6} {title}: {detail}', flush=True)


SMALL_TARGETS = """() => [...document.querySelectorAll('button, a[href], input, select, summary, [role=button]')]
  .filter(e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
                 return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && (r.width < 24 || r.height < 24); })
  .slice(0, 12).map(e => (e.innerText || e.getAttribute('aria-label') || e.id || e.tagName).trim().slice(0, 40))"""


def scan(page, axe, name, results):
    page.add_script_tag(path=str(axe))
    report = page.evaluate("""async () => { const r = await axe.run(document, {resultTypes: ['violations']});
        return r.violations.map(v => ({id: v.id, impact: v.impact, nodes: v.nodes.length, help: v.help})); }""")
    overflow = page.evaluate('document.documentElement.scrollWidth - innerWidth')
    small = page.evaluate(SMALL_TARGETS)
    results[name] = dict(violations=report, overflow_px=overflow, small_targets=small)


def screens(axe, channel):
    from playwright.sync_api import expect, sync_playwright
    from src.family.companion import CompanionPilot
    from src.family.repository import Repository
    from src.family.service import FamilyService
    from src.iphone_experiment import create_server
    from evaluations.smoke_day.persona_sim import make_reasoner
    results = {}
    for language, topic, words in (('en', 'Why do some things float and others sink?', ['A rock sinks because it is heavy.', 'But a big ship floats.']),
                                   ('ko', '물에 뜨는 것과 가라앉는 것은 무엇으로 정해질까?', ['돌은 무거워서 가라앉아.', '근데 큰 배는 떠.'])):
        reasoner = make_reasoner('stub', None, 7, False)
        with ExitStack() as stack:
            repo = stack.enter_context(closing(Repository('sqlite:///:memory:', initialize=True)))
            service = stack.enter_context(closing(FamilyService(repo, 'ux-' + language, reasoner=reasoner)))
            if language == 'ko':
                service.set_language({'language': 'ko'})
            service.onboard(dict(context_consent_active=True, parent_name='Taylor', child_name='Sam', child_id='child'))
            service.companion = CompanionPilot(service, 'child')
            plan = service.rehearsal.session_starters.use_topic(dict(prompt=topic), child_id='child', language=language)
            service.plans.save(dict(child_id='child', starter=dict(id=plan['item']['id'])))
            key = token_hex(16)
            server = stack.enter_context(create_server('127.0.0.1', 0, key, service.rehearsal))
            thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .025}, daemon=True)
            thread.start()
            stack.callback(thread.join, 3)
            stack.callback(server.shutdown)
            pw = stack.enter_context(sync_playwright())
            browser = pw.chromium.launch(channel=channel, headless=True)
            stack.callback(browser.close)
            # Test-only: the app's CSP (correctly) blocks injected scripts; bypass it to load axe-core.
            page = browser.new_context(viewport=dict(width=390, height=844), bypass_csp=True).new_page()
            ui = lambda text: page.evaluate("async text => (await import('/pilot-text.mjs')).ui(text)", text)
            page.goto(f'http://127.0.0.1:{server.server_port}/library?companion=1#local-key={key}')
            page.locator('.agora-saved-plans').wait_for(timeout=15000)
            scan(page, axe, f'{language}: home', results)
            page.locator('.agora-saved-plans').get_by_role('button', name=plan['item']['title'], exact=True).click()
            page.get_by_role('button', name=ui('Start together'), exact=True).wait_for(timeout=10000)
            scan(page, axe, f'{language}: plan', results)
            page.get_by_role('button', name=ui('Start together'), exact=True).click()
            for role, text in (('PARENT', topic), ('CHILD', words[0]), ('PARENT', ui('Why do you think so?')), ('CHILD', words[1])):
                page.locator('#turn-role').select_option(role)
                page.locator('#turn-text').fill(text)
                page.locator('#turn-form button').click()
                expect(page.locator('#turns')).to_contain_text(text[:20])
            page.locator('.latest-live-point .talking-point-lead').first.wait_for(timeout=15000)
            scan(page, axe, f'{language}: live with a card', results)
            page.get_by_role('button', name=ui('End conversation'), exact=True).click()
            time.sleep(1.5)
            scan(page, axe, f'{language}: after ending', results)
    return results


def wording():
    body = (ROOT / 'web' / 'pilot-text.mjs').read_text(encoding='utf-8')
    pairs = re.findall(r'"((?:[^"\\]|\\.)+)"\s*:\s*"((?:[^"\\]|\\.)+)"', body)
    korean = [ko for _, ko in pairs if re.search('[가-힣]', ko)]
    formal = [k for k in korean if re.search(r'(습니다|됩니다|십시오|합니다)[.!?]?$', k.strip())]
    polite = [k for k in korean if re.search(r'요[.!?]?$', k.strip())]
    jargon_terms = ['세션', '전사', '프롬프트', '모델', '컨텍스트', '토큰', '파이프라인', '렌더', 'ACK', '스키마', '증거', '근거 ID']
    jargon = sorted({t for k in korean for t in jargon_terms if t in k})
    long_lines = [k for k in korean if len(k) > 90]
    return dict(strings=len(korean), formal=len(formal), polite=len(polite), formal_examples=formal[:4],
                jargon_terms_found=jargon, jargon_examples=[k for k in korean if any(t in k for t in jargon)][:4],
                long_line_count=len(long_lines), long_examples=long_lines[:3])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--axe', type=Path, required=True)
    parser.add_argument('--channel', default='chrome')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    try:
        results = screens(args.axe.resolve(), args.channel)
        serious = {name: [v for v in r['violations'] if v['impact'] in ('serious', 'critical')] for name, r in results.items()}
        overflow = {name: r['overflow_px'] for name, r in results.items() if r['overflow_px'] > 1}
        small = {name: r['small_targets'] for name, r in results.items() if r['small_targets']}
        record('F-03', 'No horizontal scrolling at 390 px', 'FAIL' if overflow else 'PASS',
               f'overflowing screens: {overflow}' if overflow else f'{len(results)} screens fit 390 px', 'MEDIUM' if overflow else 'INFO')
        total = sum(len(v) for v in serious.values())
        record('F-04', 'axe-core serious/critical violations', 'FAIL' if total else 'PASS',
               '; '.join(f"{n}: {[(v['id'], v['nodes']) for v in vs]}" for n, vs in serious.items() if vs) or 'none on 8 screens',
               'MEDIUM' if total else 'INFO', screens=results)
        record('F-04b', 'Tap targets smaller than 24 x 24 px', 'WARN' if small else 'PASS',
               '; '.join(f'{n}: {v[:6]}' for n, v in small.items()) or 'none', 'LOW')
    except Exception as exc:
        import traceback
        record('F-03/F-04', 'Screen scan', 'ERROR', f'{type(exc).__name__}: {exc} {traceback.format_exc()[-500:]}', 'MEDIUM')
    words = wording()
    mixed = words['formal'] and words['polite']
    record('F-05', 'Korean wording: tone, jargon, long lines', 'WARN' if mixed or words['jargon_terms_found'] or words['long_line_count'] else 'PASS',
           f"{words['strings']} Korean strings: 해요체 {words['polite']}, 합니다체 {words['formal']} (e.g. {words['formal_examples'][:2]}); "
           f"jargon {words['jargon_terms_found']} (e.g. {words['jargon_examples'][:2]}); {words['long_line_count']} lines over 90 characters",
           'LOW', wording=words)
    (out / 'results.json').write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
