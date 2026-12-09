"""Open the same beta link as two households in the supported desktop browsers."""
import argparse
from contextlib import ExitStack
from functools import partial
from pathlib import Path
import ssl
import sys
from tempfile import TemporaryDirectory
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from playwright.sync_api import expect, sync_playwright
from src.beta_gateway import create_beta_server
from src.family.beta_runtime import open_household
from tests.ui_onboarding import finish_onboarding


def read_household(page):
    return page.evaluate("""async () => {
        const r = await fetch('/family/library', {method:'POST',
            headers:{'Content-Type':'application/json'},body:'{}'});
        if (!r.ok) throw Error(r.status);
        const family = await r.json();
        return {names:family.people.map(p => p.name).sort(), child:family.companion_child_id,
                language:family.language, consent:family.consent};
    }""")


def check_audio_worklet(page):
    # Feed a generated tone into the shipping capture path, without activating a real microphone.
    page.evaluate("""async () => {
        const {BrowserMicrophone} = await import('/library-audio.js');
        const tone = new AudioContext(), osc = tone.createOscillator();
        const destination = tone.createMediaStreamDestination();
        osc.connect(destination); osc.start();
        const media = navigator.mediaDevices, original = media.getUserMedia;
        let complete;
        const received = new Promise(resolve => complete = resolve);
        const capture = new BrowserMicrophone(({data,channels,sampleRate}) => {
            if(channels===1 && sampleRate===16000 && new Int16Array(data).some(x=>x!==0)) complete(true);
        });
        Object.defineProperty(media,'getUserMedia',{value:async()=>destination.stream,configurable:true});
        try {
            await tone.resume();
            await capture.start();
            if (!await Promise.race([received,new Promise(resolve=>setTimeout(()=>resolve(false),5000))]))
                throw Error('No mono 16 kHz PCM received from the worklet');
        } finally {
            await capture.stop(); osc.stop(); await tone.close();
            delete media.getUserMedia;
            if(media.getUserMedia!==original) throw Error('Microphone API was not restored');
        }
    }""")


def visit(browser, origin, language, parent, child, directory):
    before = set(directory.glob('*/family.sqlite3'))
    context = browser.new_context(ignore_https_errors=True, locale=language,
                                  viewport={'width': 850, 'height': 820})
    page = context.new_page()
    page.goto(origin)
    expect(page.locator('#onboarding-flow')).to_be_visible()
    expect(page.locator('#connection')).to_be_hidden()
    expect(page.locator('#family-language')).to_have_value('en')
    assert not read_household(page)['consent']
    if language == 'ko':
        page.locator('#family-language').select_option('ko')
        expect(page.locator('html')).to_have_attribute('lang', 'ko')
    support = page.locator('#beta-browser-support')
    expect(support).to_be_visible()
    expect(support).to_contain_text('Chrome')
    expect(support).to_contain_text('Edge')
    assert read_household(page)['language'] == language
    assert set(directory.glob('*/family.sqlite3')) == before, 'Storage created before consent'
    finish_onboarding(page, parent, child)
    family = read_household(page)
    assert family['consent'] and family['names'] == sorted([parent, child]) and family['language'] == language
    assert len(set(directory.glob('*/family.sqlite3')) - before) == 1
    print(language, 'PASS: setup and language use no household store; consent creates one')
    page.locator('.agora-review-link').first.click()
    expect(page.locator('#plan-title')).to_be_visible()
    assert page.locator('#plan-title').inner_text().strip()
    return context, page, family


def check_child_notebook(page, language):
    page.set_viewport_size({'width':390,'height':760})
    panel=page.locator('#child-notebook')
    panel.locator(':scope > summary').click()
    questions=panel.locator('[data-section="questions"]')
    questions.locator('summary').first.click()
    questions.get_by_role('button',name='한 줄 남기기' if language=='ko' else 'Add a line').click()
    question=('구름이 걷힌 날에도 달 무늬는 왜 그대로 보일까?' if language=='ko' else
              'Would the same shadow move across the Moon if we looked again tomorrow?')
    questions.get_by_role('textbox').fill(question)
    questions.get_by_role('button',name='수정 사항 저장' if language=='ko' else 'Save changes').click()
    expect(questions.get_by_text(question,exact=True)).to_be_visible()
    questions.locator('article details summary').click()
    expect(questions.locator('blockquote')).to_have_text(question)
    questions.get_by_role('button',name='원래 기록 열기' if language=='ko' else 'Open original record').click()
    expect(page.locator('#detail').get_by_role('button',name='기록 삭제' if language=='ko' else 'Delete record')).to_be_visible()
    assert panel.evaluate('(e)=>e.scrollWidth <= e.clientWidth+1')
    page.reload()
    panel.locator(':scope > summary').click()
    questions.locator('summary').first.click()
    expect(questions.get_by_text(question,exact=True)).to_be_visible()
    questions.get_by_role('button',name='노트에서 숨기기' if language=='ko' else 'Hide from notebook').click()
    expect(questions.get_by_text(question,exact=True)).to_have_count(0)
    page.reload()
    panel.locator(':scope > summary').click()
    questions.locator('summary').first.click()
    expect(questions.get_by_text(question,exact=True)).to_have_count(0)
    print(language,'PASS: add, reopen original, find deletion, hide and reload at 390px')


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('--local-tls', required=True, nargs=2, metavar=('CERT','KEY'))
    args = args.parse_args()
    with TemporaryDirectory() as data, ExitStack() as stack:
        server = stack.enter_context(create_beta_server('127.0.0.1',0,Path(data),
            open_household=partial(open_household, live_providers=False)))
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(*args.local_tls)
        server.socket = tls.wrap_socket(server.socket,server_side=True)
        origin = f'https://127.0.0.1:{server.server_port}'
        server.set_origin(origin)
        thread = Thread(target=server.serve_forever,daemon=True)
        thread.start()
        stack.callback(thread.join)
        stack.callback(server.shutdown)
        pw = stack.enter_context(sync_playwright())
        edge = pw.chromium.launch(channel='msedge',headless=True)
        stack.callback(edge.close)
        chrome = pw.chromium.launch(channel='chrome',headless=True)
        stack.callback(chrome.close)
        en, first, family_a = visit(edge,origin,'en','Robin','Wren',Path(data))
        ko, second, family_b = visit(chrome,origin,'ko','주영','다온',Path(data))
        assert family_a['child'] and family_b['child'] and family_a['child'] != family_b['child']
        assert read_household(first) == family_a
        for browser,context,page,family in [(edge,en,first,family_a),(chrome,ko,second,family_b)]:
            check_audio_worklet(page)
            print(browser.version, 'PASS: synthetic tone through shipping 16 kHz mono capture')
            cookies = context.storage_state()
            assert any(c['httpOnly'] and c['secure'] and c['expires'] > 0 for c in cookies['cookies'])
            context.close()
            resumed = browser.new_context(ignore_https_errors=True,storage_state=cookies)
            page = resumed.new_page()
            page.goto(origin+'/beta')
            expect(page.locator('.agora-review-link').first).to_be_visible()
            expect(page.locator('#onboarding-flow')).to_be_hidden()
            assert read_household(page) == family
            check_child_notebook(page,family['language'])
            resumed.close()
        print('PASS: shared HTTPS entry, separate households, English/Korean onboarding, plan previews,'
              ' persistent return. Edge',edge.version,'Chrome',chrome.version)


if __name__ == '__main__':
    main()
