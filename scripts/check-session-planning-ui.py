"""Run one-line and one-photo planning through the Windows app in Edge."""
import argparse
from copy import deepcopy
from pathlib import Path
import os
import runpy
from tempfile import TemporaryDirectory
from time import perf_counter

from playwright.sync_api import expect, sync_playwright
from tests.ui_onboarding import open_details

from evaluations.speech_pilot.fixed_coach import dump
from evaluations.speech_pilot.run import secret
from src.ede.reasoner import OpenAIReasoner
from src.ede.web_search import OpenAIWebSearch
from src.family.compiler import prepare_output
from src.family.repository import ref
from src.session_materials import photo_digest
from src.session_starters import SessionWorkshop
from tests.test_session_materials import (BOOK, BOOK_CLUE, BOOK_PLAN, BookLookupFixture,
                                         MaterialsProvider)


ROOT = Path(__file__).resolve().parents[1]
window = runpy.run_path(str(ROOT/'scripts/check-korean-pilot-ui.py'))['family_window']
materials = runpy.run_path(str(ROOT/'scripts/check-materials-real.py'))
TOPIC = 'My kid asked why cutting in line is such a big deal.'
EDIT = 'Keep the first question. Make it five minutes, without props.'
CASES = (
    ('one-line', 10, 'CHILD_CONTEXT', 'Robin has used a real lunch line example when explaining what makes cutting in line unfair.'),
    ('picture-book', 7, 'CHILD_CONTEXT', 'When we read The Very Hungry Caterpillar, Robin made a guess after I pointed to one picture clue.'),
    ('loose-bricks', 10, 'CHILD_CONTEXT', 'Robin already made a bridge with building bricks. Adding more bricks made it sag, before a wider base helped.'),
)
TOPIC_DRAFT = dict(title='There’s room for one more', opening='If your best friend asks you to save a spot in line, who gets to say whether that’s fair?',
    educational_opportunity='Try a rule from the point of view of two people waiting in line.',
    session_guide=dict(minutes=10,materials=['Three scraps of paper'],
        explore='Use three scraps to mark who was waiting. Invite your child to make a rule, then try it when a friend goes to get a forgotten lunch.',
        wrap_up='Pick the part of the rule you would keep and one exception you would allow.'))
BRICK_DRAFT = dict(title='The bridge has to move', opening='How would you build a bridge out of these bricks that you can pick up and move without it breaking?',
    educational_opportunity='Find out which joint fails, then change how the bricks overlap.',
    session_guide=dict(minutes=12,materials=['Loose building bricks'],
        explore='Let your child make two supports and a bridge. Offer to move it one short distance. If it splits, ask which joint they would change. If it holds, let them choose a trickier move.',
        wrap_up='Move both versions the same way and point out which connection mattered.'))


def fixture(case):
    if case == 'picture-book':
        return MaterialsProvider(book=BOOK, observations=(BOOK_CLUE,), plan=BOOK_PLAN)
    plan = deepcopy(TOPIC_DRAFT if case.startswith('one-line') else BRICK_DRAFT)
    if case == 'one-line-edit':
        plan['session_guide'].update(minutes=5, materials=[],
            explore='Take turns speaking as the friend and the person waiting. Ask your child which rule would work for both people.')
    return MaterialsProvider(plan=plan)


def seed(family, age, kind, words):
    family.onboard(dict(context_consent_active=True, parent_name='Avery', child_name='Robin'))
    child = family.companion.child_id
    family.repo.set_child_age(family.family_id, child, age)
    note = family.note(dict(subject_id=child, text=words))
    job = family.repo.claim_job(family.family_id)
    claim = dict(subject_id=child, entity_id=None, kind=kind, text=words, basis='OBSERVED',
                 source_refs=[ref(note)], valid_from=None, valid_to=None)
    output = dict(entities=[], claims=[claim], links=[], supersedes=[])
    checked = prepare_output(output, family.repo.job_input(job), family.family_id+':'+job['scope'])
    family.repo.publish(job, checked, 'FICTIONAL_CONTEXT_FOR_EVALUATION')


def exercise(page, family, case, out, images, trial):
    page.reload()
    box = page.get_by_role('textbox',name='Your topic',exact=True)
    expect(box).to_be_visible()
    if case == 'one-line':
        box.fill(TOPIC)
    else:
        expect(box).to_have_value('')
        with page.expect_file_chooser() as picker:
            page.get_by_role('button',name='Add photo',exact=True).click()
        picker.value.set_files(dict(name='photo.jpg',
            mimeType='image/jpeg',buffer=(images/(case+'.jpg')).read_bytes()))
        expect(page.get_by_role('img',name='Attached materials')).to_be_visible()
    started = perf_counter()
    with page.expect_response('**/companion/reply',timeout=160_000) as pending:
        page.get_by_role('button',name='Create a plan',exact=True).click()
    assert pending.value.ok, pending.value.text()
    selected = pending.value.json()['starting_choice']
    plan = page.get_by_role('region',name='Plan review')
    expect(plan.get_by_role('heading',name=selected['title'],exact=True)).to_be_visible(timeout=15_000)
    elapsed = round((perf_counter()-started)*1000)
    expect(plan.get_by_text(selected['opening'],exact=True).first).to_be_visible()
    initial_guide = selected['brief']['session_guide']
    page.get_by_text('Ideas for the conversation', exact=True).click()
    expect(plan.get_by_text(initial_guide['explore'],exact=True).first).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
    page.screenshot(path=str(out/(case+'-plan.png')),animations='disabled',full_page=True)
    if case == 'one-line':
        trial.stage = 'one-line-edit'
        open_details(page.locator('.agora-plan-editor'))
        plan.get_by_role('textbox',name='Change this plan',exact=True).fill(EDIT)
        with page.expect_response('**/family/plans/revise',timeout=160_000) as revised:
            plan.get_by_role('button',name='Update plan',exact=True).click()
        assert revised.value.ok, revised.value.text()
        version, = revised.value.json()['choices']
        expect(plan.get_by_role('button',name='Undo last change')).to_be_visible()
        page.screenshot(path=str(out/(case+'-edited.png')),animations='disabled',full_page=True)
    else:
        version = selected
    if case == 'one-line':
        with page.expect_response('**/family/plans/save') as saved:
            plan.get_by_role('button',name='Start together',exact=True).click()
        assert saved.value.ok, saved.value.text()
        final_plan = saved.value.json()['plan']
    else:
        plan.get_by_role('button',name='Start together',exact=True).click()
        final_plan = selected
    assert final_plan['opening'] == version['opening']
    expect(page.locator('#plan-opening:visible, #companion-recording-opening:visible')).to_have_text(final_plan['opening'])
    page.locator('#recording-assent').check()
    page.locator('#start-recording').click()
    expect(page.locator('#recording-indicator')).to_have_text('Recording',timeout=24_000)
    actual = family.rehearsal.engine.state.session_brief
    assert actual['saved_plan'] == final_plan['brief']['saved_plan']
    assert actual['session_guide'] == final_plan['session_guide']
    page.get_by_role('button',name='End conversation',exact=True).click()
    return dict(case=case, first_plan_visible_ms=elapsed, initial=dict(selected,session_guide=initial_guide),
                started=final_plan, audio='fixture',
                **({'edit': edit_result(selected,final_plan)} if case=='one-line' else {}))


def edit_result(before, after):
    guide = after['session_guide']
    return dict(kept_first_question=after['opening']==before['opening'], five_minutes=guide['minutes']==5,
                no_materials=not guide['materials'])


def run(out, images, real):
    out.mkdir(parents=True,exist_ok=False)
    trial = materials['Trial'](out,3,limits=dict(vision=2,creation=4,catalog=1))
    if real:
        os.environ['OPENAI_API_KEY'] = secret('OPENAI_API_KEY')
        os.environ['EDE_SEARCH_MODEL'] = materials['MODEL']
        model = OpenAIReasoner(allow_paid_api=True,model=materials['MODEL'],max_calls=6,stream=True)
        search = OpenAIWebSearch(allow_paid_api=True,max_calls=1)
    else:
        model, search = None, BookLookupFixture()

    class Planner:
        mode = 'REAL_LLM' if real else 'AUTHORED_FIXTURE'
        def request(self, packet, *, task, **options):
            kind = 'vision' if task == 'SESSION_MATERIALS' else 'creation'
            assert task in ('SESSION_MATERIALS','SESSION_CREATION'), task
            info = dict(image_sha256=photo_digest(options['photo'])) if kind == 'vision' else deepcopy(packet)
            provider = model if real else fixture(trial.stage)
            return trial.attempt(kind, info, lambda: provider.request(packet,task=task,**options),
                                 model.telemetry if real else [])

    class BookReferences:
        def search(self, question):
            assert trial.stage == 'picture-book' and 'Robin' not in question
            return trial.attempt('catalog',question,lambda: search.search(question),search.telemetry if real else [])

    results = dict(mode='ACTUAL_MODEL_WITH_FIXTURE_AUDIO' if real else 'AUTHORED_FIXTURES', cases=[])
    with TemporaryDirectory() as temp, sync_playwright() as pw:
        for case, age, kind, note in CASES:
            trial.stage = case
            with window(pw,Path(temp)/(case+'.db'),width=840 if case=='loose-bricks' else 1280) as (page,family,_,_):
                family.rehearsal.session_starters = SessionWorkshop(Planner(),
                    catalog_search=BookReferences() if case=='picture-book' else None)
                seed(family,age,kind,note)
                results['cases'].append(exercise(page,family,case,out,images,trial))
                dump(out/'results.json',results)
    print(f"Edge verified {len(results['cases'])} plans through session start. {results['mode']}",flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--images',type=Path,default=ROOT/'.local/materials-public-20261125')
    parser.add_argument('--real',action='store_true',help='Explicitly authorized only, up to seven paid requests.')
    args = parser.parse_args()
    run(args.out,args.images,args.real)
