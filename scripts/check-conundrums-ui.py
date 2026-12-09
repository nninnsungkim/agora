"""Offline browser integration, fictional family/text, no microphone or API calls."""
from contextlib import closing
from pathlib import Path
import sys
from threading import Thread
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import expect,sync_playwright
from tests.ui_onboarding import open_details
from src.family.repository import Repository
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from src.session_starters import SessionWorkshop
from tests.test_session_starters import Provider, draft, playful_ending_draft

TOKEN='f'*32
OUTPUT=Path('reports/conundrums-20261114')


def main(output=OUTPUT):
    output.mkdir(parents=True,exist_ok=True)
    with closing(Repository('sqlite:///:memory:',initialize=True)) as repo:
        service=FamilyService(repo,'conundrum-browser-fixture')
        provider=Provider()
        service.rehearsal.session_starters=SessionWorkshop(provider)
        service.onboard(dict(context_consent_active=True,parent_name='Alex',child_name='Sam'))
        with create_server('127.0.0.1',0,TOKEN,service.rehearsal) as server:
            thread=Thread(target=server.serve_forever,kwargs={'poll_interval':.02},daemon=True);thread.start()
            try:
                base=f'http://127.0.0.1:{server.server_port}'
                with sync_playwright() as pw:
                    browser=pw.chromium.launch(channel='msedge',headless=True)
                    page=browser.new_page(viewport={'width':1200,'height':950})
                    errors=[];requests=[]
                    page.on('pageerror',lambda e:errors.append(str(e)))
                    page.on('request',lambda r:requests.append(r.url))
                    page.add_init_script("window.microphoneCalls=0;navigator.mediaDevices.getUserMedia=()=>{microphoneCalls++;throw Error('No microphone in this test');};")
                    page.goto(base+'/library#local-key='+TOKEN)
                    page.get_by_role('button',name='Start a conversation',exact=True).click()
                    expect(page.locator('#conundrum-picker > section .session-recommendation')).to_have_count(3)
                    page.get_by_text('Browse more starting points',exact=True).click()
                    shelf=page.locator('#conundrum-picker > details').filter(
                        has=page.get_by_text('Browse more starting points',exact=True))
                    expect(shelf.locator('.session-recommendation')).to_have_count(12)
                    page.get_by_role('button',name='Start with A sign with no words',exact=True).click()
                    expect(page.locator('.conundrum-chosen')).to_contain_text('where to leave their shoes')
                    page.locator('.conundrum-chosen').get_by_text('Where this could lead',exact=True).click()
                    expect(page.locator('.conundrum-chosen')).to_contain_text('let someone follow it without a hint')
                    page.get_by_role('button',name='Change starting point',exact=True).click()
                    page.get_by_label('What would you like to talk about?').fill(
                        'Try foil boats with my child. We have eight minutes and only one sheet.')
                    page.get_by_role('button',name='Create a session',exact=True).click()
                    expect(page.locator('.session-candidate')).to_have_count(3)
                    assert len(provider.calls)==1
                    original = draft()['candidates'][0]
                    page.get_by_role('button',name='Use this idea',exact=True).first.click()
                    chosen=page.locator('.conundrum-chosen')
                    expect(chosen.get_by_text(original['session_guide']['wrap_up'],exact=True)).to_be_visible()
                    chosen.get_by_text('Adjust this session',exact=True).click()
                    revision_text='Keep the first question. Make the ending playful.'
                    chosen.get_by_label('What would you like to change?').fill(revision_text)
                    provider.result=playful_ending_draft()
                    chosen.get_by_role('button',name='Revise session',exact=True).click()
                    expect(chosen.locator('.session-candidate')).to_have_count(3)
                    assert len(provider.calls)==2
                    packet=provider.calls[-1][0]
                    assert packet['parent_request']==revision_text
                    assert packet['previous_invitation']['session_guide']==original['session_guide']
                    chosen.get_by_role('button',name='Use this idea',exact=True).first.click()
                    revised=provider.result['candidates'][0]
                    closing_text=revised['session_guide']['wrap_up']
                    expect(chosen.get_by_text(closing_text,exact=True)).to_be_visible()
                    page.get_by_role('button',name='Start text conversation',exact=True).click()
                    expect(page.locator('#session-starting-point')).to_be_visible()
                    assert service.rehearsal.engine.state.session_brief['opening']==original['opening']
                    assert service.rehearsal.engine.state.session_brief['session_guide']==revised['session_guide']
                    assert service.rehearsal.engine.state.turns=={}
                    open_details(page.locator('#session-starting-point'))
                    active=page.locator('#session-starting-content')
                    active.get_by_text('Session guide · about 8 min',exact=True).click()
                    expect(active.get_by_text(closing_text,exact=True)).to_be_visible()
                    page.get_by_role('button',name='End conversation',exact=True).click()
                    page.get_by_role('button',name='Start a conversation',exact=True).click()
                    page.get_by_role('button',name='Change starting point',exact=True).click()
                    page.get_by_text('Browse conundrums',exact=True).click()
                    catalog=page.locator('#conundrum-picker > details').filter(
                        has=page.get_by_text('Browse conundrums',exact=True))
                    page.get_by_label('What are they into today?').fill('dinosaurs')
                    page.get_by_role('button',name='Find challenges',exact=True).click()
                    expect(catalog.locator('.conundrum-card').first).to_contain_text('animals')
                    page.get_by_role('button',name='Browse all 100',exact=True).click()
                    expect(catalog.locator('.conundrum-card')).to_have_count(100)
                    page.locator('[data-conundrum-id="LA022"]').click()
                    expect(page.locator('.conundrum-chosen')).to_contain_text('Two Tracks, One Story')
                    page.get_by_label('Make it about',exact=True).select_option('games')
                    expect(page.locator('.conundrum-chosen')).to_contain_text('Two Players, One Trail')
                    page.get_by_label('Make it about',exact=True).select_option('original')
                    expect(page.locator('.conundrum-chosen')).to_contain_text('Two Tracks, One Story')
                    page.screenshot(path=str(output/'chosen-challenge.png'),full_page=True)
                    page.get_by_text('Browse conundrums',exact=True).click()
                    page.get_by_label('How would they like to begin?').select_option('try')
                    expect(page.locator('.conundrum-chosen')).to_contain_text('Make two paper track patterns')
                    page.get_by_role('button',name='Start text conversation',exact=True).click()
                    expect(page.locator('#session-starting-point')).to_be_visible()
                    assert not page.locator('#session-starting-point').evaluate('(e)=>e.open')
                    assert service.rehearsal.engine.state.turns=={}
                    assert service.rehearsal.engine.state.session_brief['approach']=='try'
                    page.get_by_label('Words from the conversation').fill('Maybe they walked on different days.')
                    page.get_by_role('button',name='Add words',exact=True).click()
                    expect(page.locator('#turns')).to_contain_text('Maybe they walked on different days.')
                    open_details(page.locator('#session-starting-point'))
                    expect(page.locator('#session-starting-content')).to_contain_text('two trails')
                    page.screenshot(path=str(output/'active-challenge.png'),full_page=True)
                    assert len(service.rehearsal.engine.state.turns)==1
                    assert 'twist' not in service.rehearsal.engine.state.session_brief
                    assert page.evaluate('microphoneCalls')==0
                    page.set_viewport_size({'width':390,'height':844})
                    assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth')
                    page.screenshot(path=str(output/'mobile-challenge.png'),full_page=True)
                    page.get_by_role('button',name='End conversation',exact=True).click()
                    for guide_id in ['LG103', *(f'LG{index}' for index in range(201, 207))]:
                        page.get_by_role('button',name='Start a conversation',exact=True).click()
                        page.get_by_role('button',name='Change starting point',exact=True).click()
                        guide_label=page.get_by_text('Browse guided sessions',exact=True)
                        guides=page.locator('#conundrum-picker > details').filter(
                            has=guide_label)
                        expect(guides).to_be_visible()
                        if not guides.evaluate('(element)=>element.open'):
                            guide_label.click()
                        guides.locator(f'[data-starter-id="{guide_id}"]').click()
                        brief=service.rehearsal.prepare_starter({'id':guide_id})
                        plan,source=brief['session_guide'],brief['source']
                        chosen=page.locator('.conundrum-chosen')
                        expect(chosen).to_contain_text(brief['opening'])
                        summary=f'Session guide · about {plan["minutes"]} min'
                        chosen.get_by_text(summary,exact=True).click()
                        expect(chosen.get_by_text(plan['explore'],exact=True)).to_be_visible()
                        expect(chosen.get_by_text(plan['wrap_up'],exact=True)).to_be_visible()
                        if plan['materials']:
                            materials='You’ll need: '+', '.join(plan['materials'])
                            expect(chosen.get_by_text(materials,exact=True)).to_be_visible()
                        expect(chosen.get_by_role('link',name=source['title'],exact=True)).to_have_attribute('href',source['url'])
                        expect(chosen.get_by_role('link',name=source['rights_label'],exact=True)).to_have_attribute('href',source['rights_url'])
                        if guide_id in {'LG103', 'LG201'}:
                            filename = 'guided-start.png' if guide_id == 'LG103' else 'creative-guide.png'
                            page.screenshot(path=str(output/filename),full_page=True)
                        page.get_by_role('button',name='Start text conversation',exact=True).click()
                        expect(page.locator('#session-starting-point')).to_be_visible()
                        assert service.rehearsal.engine.state.turns=={}
                        assert service.rehearsal.engine.state.session_brief==brief
                        open_details(page.locator('#session-starting-point'))
                        active=page.locator('#session-starting-content')
                        active.get_by_text(summary,exact=True).click()
                        expect(active.get_by_text(plan['wrap_up'],exact=True)).to_be_visible()
                        page.get_by_role('button',name='End conversation',exact=True).click()
                    assert not errors,errors
                    assert all(url.startswith(base) for url in requests),requests
                    browser.close()
                print('PASS: starters, generated guide revision and start, conundrum adaptation, and seven guides. No external browser requests or microphone.')
            finally:
                server.shutdown();thread.join(3);service.close()


if __name__=='__main__':main()
