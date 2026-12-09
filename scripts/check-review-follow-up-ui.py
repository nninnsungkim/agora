"""Exercise the evidence-backed review shortcut in a narrow English Edge window."""
from contextlib import ExitStack, closing
from pathlib import Path
from secrets import token_hex
import sys
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from playwright.sync_api import expect, sync_playwright

from src.family.companion import CompanionPilot
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from tests.test_session_review import ReviewReasoner


QUESTION = ('What changes when melted chocolate cools in the fridge or on the counter? '
            'How would you find out whether it can get hard in both places?')
WORDS = [
    ('PARENT', 'Can you name a food that melts but can get hard again?'),
    ('CHILD', 'I think melted chocolate gets hard again when it cools.'),
]


def main():
    reasoner = ReviewReasoner()
    requests = []

    def review(packet, *, task, **_):
        requests.append(task)
        return dict(state_version=packet['state_version'], keep_doing=None, try_next_time=None,
                    revisit=dict(message=QUESTION, evidence_turn_ids=[packet['transcript'][-1]['turn_id']]))

    reasoner.provider.request = review
    with ExitStack() as stack:
        repo = stack.enter_context(closing(Repository('sqlite:///:memory:', initialize=True)))
        family = stack.enter_context(closing(FamilyService(repo, 'review-ui', reasoner=reasoner)))
        family.onboard(dict(context_consent_active=True, parent_name='Alex', child_name='Sam', child_id='child'))
        family.companion = CompanionPilot(family, 'child')
        key = token_hex(16)
        server = stack.enter_context(create_server('127.0.0.1', 0, key, family.rehearsal))
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        stack.callback(worker.join, 3)
        stack.callback(server.shutdown)
        playwright = stack.enter_context(sync_playwright())
        browser = playwright.chromium.launch(channel='msedge', headless=True)
        stack.callback(browser.close)
        page = browser.new_page(viewport=dict(width=360, height=740))
        page.goto(f'http://127.0.0.1:{server.server_port}/library?companion=1#local-key={key}')
        page.locator('.agora-review-link').first.click()
        page.get_by_role('button', name='Start together', exact=True).click()
        for role, words in WORDS:
            page.locator('#turn-role').select_option(role)
            page.locator('#turn-text').fill(words)
            page.locator('#turn-form button').click()
            expect(page.locator('#turns')).to_contain_text(words)
        page.get_by_role('button', name='End conversation', exact=True).click()
        page.locator('#request-session-review').click()
        section = page.locator('#session-review-content')
        expect(section).to_contain_text(QUESTION)
        section.get_by_text('From your conversation', exact=True).click()
        expect(section.locator('blockquote')).to_contain_text(WORDS[-1][1])
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        section.get_by_role('button', name='Plan a follow-up', exact=True).click()
        editor = page.locator('.agora-plan-detail')
        expect(editor).to_contain_text(QUESTION)
        expect(editor.locator('.agora-plan-editor > summary')).to_be_visible()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
        with page.expect_response('**/family/plans/save') as pending:
            editor.get_by_role('button', name='Save for later', exact=True).click()
        saved = pending.value.json()['plan']
        assert saved['opening'] == QUESTION and len(saved['source_refs']) == 1
        assert repo.source('review-ui', saved['source_refs'][0]['source_id'])['text'] == WORDS[-1][1]
        assert requests == ['SESSION_REVIEW']
    print('PASS: English review opens and saves a source-backed plan in narrow Edge. No paid calls.')


if __name__ == '__main__':
    main()
