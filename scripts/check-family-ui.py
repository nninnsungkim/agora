"""Isolated real-browser UI smoke test; fictional records and authored compiler only."""
from pathlib import Path
import json
from tempfile import TemporaryDirectory
from threading import Thread
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import sync_playwright, expect
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from tests.test_family_context import AuthoredCompiler

root=Path(__file__).resolve().parents[1]
output=root/'.local'/'family-ui-check';output.mkdir(parents=True,exist_ok=True)
with TemporaryDirectory() as temporary:
    repo=Repository('sqlite:///'+str(Path(temporary)/'ui.db').replace('\\','/'),initialize=True)
    service=FamilyService(repo,'fictional-ui-family',compiler=AuthoredCompiler());service.worker.start()
    server=create_server('127.0.0.1',0,'fictional-ui-key',service.rehearsal)
    thread=Thread(target=server.serve_forever,kwargs={'poll_interval':.02},daemon=True);thread.start()
    base='http://127.0.0.1:'+str(server.server_port)
    errors=[];checks=[]
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(channel='msedge',headless=True)
            context=browser.new_context(viewport=dict(width=1280,height=900),accept_downloads=True)
            context.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base+'/') else route.abort())
            page=context.new_page();page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto(base+'/library');expect(page.get_by_role('heading',name='Open Agora')).to_be_visible()
            page.get_by_label('Local connection key').fill('fictional-ui-key');page.get_by_role('button',name='Open family space').click()
            page.get_by_label('Your name',exact=True).fill('Fictional Alex');page.get_by_label("Child's name").fill('Fictional Mia')
            page.locator('#consent').check();page.get_by_role('button',name='Create family space').click()
            expect(page.get_by_role('heading',name='Family history',exact=True)).to_be_visible();checks.append('onboarding')
            page.get_by_role('button',name='Add a note',exact=True).click()
            page.locator('#note-person').select_option(label='Fictional Mia')
            page.get_by_label('Your note').fill('Mia compared a flat paper bridge with a folded bridge.')
            page.get_by_role('button',name='Save note',exact=True).click();expect(page.locator('#note-status')).to_have_text('Note saved.')
            page.get_by_role('button',name='Family history',exact=True).click();page.get_by_role('button',name='Refresh history').click()
            page.locator('#timeline .record').first.click();expect(page.locator('#detail')).to_contain_text('Mia compared a flat paper bridge')
            checks.append('save-and-open-evidence')
            page.get_by_label('Edit original record').fill('Mia compared two folded paper bridges with the same weight.')
            page.get_by_role('button',name='Save correction').click();expect(page.locator('#detail pre')).to_contain_text('same weight')
            checks.append('correction')
            page.get_by_label('Search family history').fill('paper bridge');page.get_by_role('button',name='Search',exact=True).click()
            expect(page.locator('#search-results')).to_contain_text('same weight');checks.append('search')
            with page.expect_download() as download:
                page.get_by_role('button',name='Export for Obsidian').click()
            download.value.save_as(output/'fictional-context.zip');checks.append('markdown-export')
            page.get_by_role('button',name='Start a conversation',exact=True).click()
            page.get_by_label('What are you exploring?').fill('What makes a paper bridge strong?')
            page.get_by_role('button',name='Start text conversation').click();expect(page.locator('#live')).to_be_visible()
            page.get_by_label('Words from the conversation').fill('Maybe it is the folds, not just how much paper.')
            page.get_by_role('button',name='Add words',exact=True).click();expect(page.locator('#turns')).to_contain_text('the folds')
            page.get_by_role('button',name='End conversation',exact=True).click();expect(page.locator('#history')).to_be_visible()
            expect(page.locator('#timeline')).to_contain_text('the folds');checks.append('text-session-auto-retention')
            page.screenshot(path=str(output/'desktop.png'),full_page=True)
            page.set_viewport_size(dict(width=390,height=844));page.screenshot(path=str(output/'mobile.png'),full_page=True)
            checks.append('desktop-mobile-layout')
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), 'Horizontal overflow'
            assert not errors, errors
            browser.close()
        result=dict(browser='Microsoft Edge headless',checks=checks,checks_passed=len(checks),page_errors=errors,
            input_kind='FICTIONAL_AUTHORED_TEXT',compiler_mode='AUTHORED_FIXTURE_NOT_AI',actual_model_calls=0)
        (output/'summary.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result,indent=2))
    finally:
        server.shutdown();server.server_close();thread.join(timeout=2);service.close();repo.close()
