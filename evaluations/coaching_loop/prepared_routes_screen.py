"""Check optional plan material and its withdrawal in the actual Windows workspace."""
import argparse
from contextlib import closing
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

from .delivery import event
from .stack_screen import StackFixture


OPTION = dict(id='test-insulation', title='Where does the warmth come from?', approach='CHECK',
              compare='Would the air inside a coat on an empty chair get warmer?',
              distinction='Compare the same coat with a separate source of warmth.',
              when_to_use='If the family wonders what makes the inside warm.',
              small_hint='Check the room temperature too.',
              skip_when='The family has already tried a coat without someone wearing it.',
              covered_phrases=['we left it on the chair'])


def run(out):
    from playwright.sync_api import expect, sync_playwright
    from src.family.repository import Repository
    from src.family.service import FamilyService
    from src.iphone_experiment import create_server

    out.mkdir(parents=True, exist_ok=True)
    with closing(Repository('sqlite:///:memory:', initialize=True)) as repo:
        family = FamilyService(repo, 'screen-prepared-route', reasoner=StackFixture())
        family.onboard(dict(context_consent_active=True, parent_name='Parent', child_name='Child'))
        app = family.rehearsal
        key = uuid4().hex
        with create_server('127.0.0.1', 0, key, app) as server, sync_playwright() as pw:
            server_thread = Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            browser = pw.chromium.launch(channel='msedge', headless=True)
            try:
                page = browser.new_page(viewport={'width': 1280, 'height': 800})
                page.goto(f'http://127.0.0.1:{server.server_port}/library#local-key={key}')
                page.get_by_role('button', name='Start a conversation', exact=True).click()
                page.locator('#topic').fill('Where does a coat get its warmth?')
                with patch.object(StackFixture, 'reason', side_effect=AssertionError('Model was called')):
                    page.get_by_role('button', name='Start text conversation', exact=True).click()
                    room = page.locator('#live-coach-root')
                    expect(room).to_be_visible()
                    with app.engine.lock:
                        app.engine.state.session_brief = dict(title='Where does a coat get its warmth?',
                            prepared_investigations=[OPTION])
                    deck = room.locator('.lc-plan-routes')
                    deck.locator(':scope > summary').click()
                    expect(deck.get_by_text(OPTION['compare'])).to_be_visible()
                    deck.get_by_text('When to use it', exact=True).click()
                    expect(deck.get_by_text(OPTION['small_hint'])).to_be_visible()
                    page.screenshot(path=str(out / 'ready.png'))
                    sid = app.engine.state.session_id
                    now = app.now()
                    # Submit a completed parent turn in the same inquiry. This
                    # exercises transport and removal before any model response.
                    payload = event(sid, 't1', 'PARENT', 'We left it on the chair yesterday.', now, now)
                    app.ingest(sid, payload)
                    expect(deck).to_have_count(0)
                    page.screenshot(path=str(out / 'covered.png'))
                    assert not app.engine.state.display_history
            finally:
                browser.close()
                server.shutdown()
                server_thread.join(4)
                family.close()
    print('Edge: opened prepared route and hint, then removed the covered choice. No model output or audio.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    run(parser.parse_args().out)
