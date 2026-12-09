"""Verify a Windows installer result in a fresh Electron profile, with fake media."""
import argparse
import json
from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.request import urlopen

from playwright.sync_api import Error, expect, sync_playwright


def check(executable, report):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port = sock.getsockname()[1]
    address = f'http://127.0.0.1:{port}'
    with TemporaryDirectory(prefix='agora-native-windows-') as profile:
        app = subprocess.Popen([str(executable.resolve()), f'--remote-debugging-port={port}',
                                f'--user-data-dir={profile}', '--use-fake-device-for-media-stream'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = monotonic()+18
            while True:
                try:
                    with urlopen(address+'/json/version',timeout=.5):
                        break
                except OSError:
                    if app.poll() is not None or monotonic() >= deadline:
                        raise RuntimeError('The installed desktop app did not open.')
                    sleep(.2)
            with sync_playwright() as pw:
                browser = pw.chromium.connect_over_cdp(address)
                context = browser.contexts[0]
                page = context.pages[0] if context.pages else context.wait_for_event('page')
                expect(page.get_by_role('heading',name='Parent sign-in')).to_be_visible(timeout=20000)
                assert page.url == 'http://localhost:18076/account'
                values = page.evaluate("""async () => {
                    const media = async constraints => {
                        try {
                            const stream = await navigator.mediaDevices.getUserMedia(constraints);
                            stream.getTracks().forEach(track => track.stop());
                            return 'allowed';
                        } catch (error) { return error.name; }
                    };
                    return {audio: await media({audio:true}), camera: await media({video:true}),
                        node: typeof require, secureContext: window.isSecureContext};
                }""")
                assert values == dict(audio='allowed',camera='NotAllowedError',node='undefined',secureContext=True), values
                page.get_by_role('button',name='한국어').click()
                expect(page.get_by_role('heading',name='부모 로그인')).to_be_visible()
                page.get_by_role('button',name='Agora 설치 및 도움말').click()
                expect(page.get_by_role('heading',name='컴퓨터에 Agora 설치하기')).to_be_visible()
                page.screenshot(path=str(report.with_suffix('.png')))
                page.route('**/account?offline-smoke=1', lambda route: route.abort('internetdisconnected'))
                try:
                    page.goto('http://localhost:18076/account?offline-smoke=1',timeout=10000)
                except Error:
                    pass
                expect(page.get_by_role('heading',name='Can’t reach Agora')).to_be_visible(timeout=10000)
                report.write_text(json.dumps(dict(edition='Windows x64 local test', install=True,
                    korean_install_help=True, english_sign_in=True, fake_media=values, offline_help=True),
                    indent=2)+'\n',encoding='utf-8')
                browser.close()
        finally:
            if app.poll() is None:
                app.terminate()
            app.wait(timeout=15)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', type=Path,required=True)
    parser.add_argument('--out', type=Path,required=True)
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    check(args.exe,args.out)
    print('PASS installed window, English and Korean account UI, allowed fake microphone, denied camera, isolated renderer.')
