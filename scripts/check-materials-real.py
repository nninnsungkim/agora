"""Evaluate public product photos in the Windows app with a fictional child."""
import argparse
from contextlib import ExitStack, closing
from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path
from secrets import token_hex
import sys
from threading import Thread
from time import perf_counter, sleep

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import expect, sync_playwright

from evaluations.speech_pilot.fixed_coach import FrozenSpeech, dump, read
from evaluations.speech_pilot.run import secret
from src.ede.reasoner import OpenAIReasoner
from src.ede.web_search import OpenAIWebSearch
from src.family.companion import CompanionPilot
from src.family.compiler import prepare_output
from src.family.repository import Repository, ref
from src.family.service import FamilyService
from src.iphone_experiment import create_server
from src.session_materials import photo_digest
from src.session_starters import SessionWorkshop


MODEL = 'gpt-6.1-terra'
FAMILY = 'public-materials-fictional'
CHILD = 'fictional-riley'
INTEREST = 'Riley likes designing spaceships and imagining what different spacecraft are built to do.'
SEEDS = (
    ('lego-box', 'LEGO Classic Medium Creative Brick Box 10696',
     'https://www.lego.com/en-us/product/lego-medium-creative-brick-box-10696', '10696',
     'https://www.robot-advance.com/EN/ori-medium-creative-brick-box-lego-classic-10696-2301.jpg'),
    ('loose-bricks', 'A pile of loose LEGO bricks, GTurnbull925, CC BY-SA 4.0',
     'https://commons.wikimedia.org/wiki/File:Pile_of_lego_blocks.jpg', None,
     'https://upload.wikimedia.org/wikipedia/commons/8/8b/Pile_of_lego_blocks.jpg'),
    ('picture-book', 'The Very Hungry Caterpillar by Eric Carle, board book',
     'https://www.penguinrandomhouse.com/books/301943/the-very-hungry-caterpillar-by-eric-carle/9780399226908/',
     None, 'https://images2.penguinrandomhouse.com/cover/9780399226908'),
    ('shark-plush', 'IKEA BLÅHAJ plush shark 903.735.90',
     'https://www.ikea.com/us/en/p/blahaj-soft-toy-shark-90373590/', None,
     'https://www.ikea.com/us/en/images/products/blahaj-soft-toy-shark__0710175_pe727378_s5.jpg?f=s'),
    ('astronaut-doll', 'Mattel Barbie Careers Astronaut JKF77',
     'https://shop.mattel.com/products/barbie-careers-astronaut-doll-jkf77', None,
     'https://images.mattel.net/image/upload/w_646,f_jpg,c_scale/shop-us-prod/files/f5a1801c8f66d8388ef8fd692e4feefb7cac50f0_5960add3-4030-490e-945c-d42a14c39b33.jpg'),
)


class Trial:
    def __init__(self, out, case_count, *, resume=False, verified_unsent=None, limits=None):
        self.out = out
        self.stage = None
        self.rows = read(out/'calls.json')['calls'] if resume else []
        self.op = limits if limits is not None else dict.fromkeys(('vision', 'creation', 'catalog'), case_count)
        self.reused = []
        if verified_unsent:
            case, kind = verified_unsent.split('/')
            row, = [row for row in self.rows if row['case']==case and row['kind']==kind
                    and row['status']=='RESERVED' and 'telemetry' not in row]
            row['status'] = 'VERIFIED_UNSENT_LEDGER_WRITE_ERROR'
        self.save()

    def save(self):
        for attempt in range(4):
            try:
                dump(self.out/'calls.json', dict(limits=self.op, calls=self.rows, reused=self.reused))
                return
            except PermissionError:
                if attempt == 3:
                    raise
                sleep(.1)

    def attempt(self, kind, input_data, call, telemetry, *, case=None):
        case = case or self.stage
        previous = next((row for row in self.rows if row['case']==case and
                         row['kind']==kind and row['status']=='COMPLETED'), None)
        if previous:
            assert input_data == previous['input']
            self.reused.append(dict(case=case, kind=kind))
            self.save()
            return deepcopy(previous['response'])
        if sum(row['kind']==kind and row['status']!='VERIFIED_UNSENT_LEDGER_WRITE_ERROR'
               for row in self.rows) >= self.op[kind]:
            raise ValueError('Material evaluation request limit reached.')
        row = dict(case=case, kind=kind, input=input_data, status='RESERVED')
        self.rows.append(row)
        self.save()
        started = perf_counter()
        prior = len(telemetry)
        try:
            value = call()
            row.update(status='COMPLETED', response=deepcopy(value))
            return value
        except Exception as error:
            row.update(status='FAILED', error=str(error))
            raise
        finally:
            row['elapsed_ms'] = round((perf_counter()-started)*1000)
            if len(telemetry) > prior:
                row['telemetry'] = telemetry[-1]
            self.save()
            print(f"{case} / {kind} / {row['status']} / {row['elapsed_ms']} ms", flush=True)

    def attach(self, provider, lookup):
        original_request = provider.request
        original_search = lookup.search

        def request(packet, *, task, **options):
            if task == 'SESSION_MATERIALS':
                assert packet == {'state_version': 0}
                info = dict(image_sha256=photo_digest(options['photo']))
                kind = 'vision'
            else:
                assert task == 'SESSION_CREATION' and not options.get('photo')
                assert packet['parent_request'] == ''
                assert 'child_context' not in packet
                for record in packet.get('material_child_context', ()):
                    assert record['text'] == INTEREST
                info, kind = deepcopy(packet), 'creation'
            return self.attempt(kind, info, lambda: original_request(packet, task=task, **options),
                                provider.telemetry)

        def search(question):
            assert 'Riley' not in question and 'spaceship' not in question
            return self.attempt('catalog', question, lambda: original_search(question), lookup.telemetry)

        provider.request, lookup.search = request, search


def seed_family(family):
    family.onboard(dict(context_consent_active=True, child_name='Riley', child_id=CHILD, parent_name='Jordan'))
    note = family.note(dict(subject_id=CHILD, text=INTEREST))
    job = family.repo.claim_job(FAMILY)
    claim = dict(subject_id=CHILD, entity_id=None, kind='INTEREST_TOPIC', text=INTEREST,
                 basis='OBSERVED', source_refs=[ref(note)], valid_from=None, valid_to=None)
    inputs = family.repo.job_input(job)
    output = prepare_output(dict(entities=[], claims=[claim], links=[], supersedes=[]), inputs, FAMILY+':'+job['scope'])
    family.repo.publish(job, output, 'FICTIONAL_INTEREST_FOR_EVALUATION')
    family.companion = CompanionPilot(family, CHILD)


def exercise(page, family, base, key, photo, out, case):
    page.goto(base+'/library?companion=1#local-key='+key)
    page.locator('input[type=file][aria-label="Materials photo"]').set_input_files(
        dict(name='materials.jpg', mimeType='image/jpeg', buffer=photo.read_bytes()))
    expect(page.get_by_role('img', name='Attached materials')).to_be_visible()
    started = perf_counter()
    with page.expect_response(lambda response: response.url.endswith('/companion/reply'), timeout=160_000) as pending:
        page.get_by_role('button', name='Create a plan', exact=True).click()
    response = pending.value
    payload = response.json()
    if not response.ok:
        return dict(status='SETUP_ERROR', error=payload.get('error'), http=response.status)
    first = payload['starting_choice']
    choices = [first]
    review = page.get_by_role('region', name='Plan review')
    expect(review.get_by_role('heading', name=first['title'], exact=True)).to_be_visible()
    waited = round((perf_counter()-started)*1000)
    sources = [choice['source'] for choice in choices if choice.get('source')]
    for source in {item['url']: item for item in sources}.values():
        review.get_by_text('Reference', exact=True).click()
        expect(review.get_by_role('link', name=source['title'], exact=True)).to_have_attribute('href', source['url'])
    page.screenshot(path=str(out/(case+'-ideas.png')), animations='disabled')
    plans = [deepcopy(family.rehearsal.session_starters.rows[item['id']]) for item in choices]
    review.get_by_text('Ideas for the conversation', exact=True).click()
    expect(review).to_contain_text(plans[0]['session_guide']['wrap_up'])
    page.get_by_role('button', name='Start together', exact=True).click()
    expect(page.locator('.agora-plan-detail #recording-form')).to_be_visible()
    expect(page.locator('#plan-opening')).to_have_text(first['opening'])
    page.screenshot(path=str(out/(case+'-guide.png')), animations='disabled')
    return dict(status='SHOWN_AND_PREVIEWED', elapsed_to_card_ms=waited, plans=plans, sources=sources)


def run(images, out, *, case=None, resume=False, verified_unsent=None):
    selected = [seed for seed in SEEDS if case is None or seed[0] == case]
    if not selected or not all((images/(name+'.jpg')).is_file() for name, *_ in selected):
        raise ValueError('The selected case requires a local copy of its public photo.')
    os.environ['OPENAI_API_KEY'] = secret('OPENAI_API_KEY')
    os.environ['EDE_SEARCH_MODEL'] = MODEL
    if not resume:
        out.mkdir(parents=True, exist_ok=False)
    trial = Trial(out, len(selected), resume=resume, verified_unsent=verified_unsent)
    lookup = OpenAIWebSearch(allow_paid_api=True, max_calls=len(selected))
    provider = OpenAIReasoner(allow_paid_api=True, model=MODEL, max_calls=2*len(selected), stream=True)
    trial.attach(provider, lookup)
    key = token_hex(16)
    results = read(out/'results.json')['cases'] if resume else []
    with ExitStack() as stack:
        repo = stack.enter_context(closing(Repository('sqlite:///:memory:', initialize=True)))
        family = FamilyService(repo, FAMILY, transcribe=FrozenSpeech({}), family_voice=True, guided_pilot=True)
        stack.callback(family.close)
        family.rehearsal.session_starters = SessionWorkshop(provider, catalog_search=lookup)
        seed_family(family)
        server = stack.enter_context(create_server('127.0.0.1', 0, key, family.rehearsal))
        proc = Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
        proc.start()
        stack.callback(proc.join, 3)
        stack.callback(server.shutdown)
        browser = stack.enter_context(sync_playwright()).chromium.launch(channel='msedge', headless=True)
        stack.callback(browser.close)
        base = f'http://127.0.0.1:{server.server_port}'
        for name, known, reference, printed_code, image_url in selected:
            if any(row['case']==name and row['status']=='SHOWN_AND_PREVIEWED' for row in results):
                continue
            trial.stage = name
            photo = images/(name+'.jpg')
            record = dict(case=name, verified_item=known, reference_page=reference, printed_code=printed_code,
                          photo_url=image_url, photo_sha256=sha256(photo.read_bytes()).hexdigest())
            page = browser.new_page(viewport={'width': 1440, 'height': 900})
            try:
                record.update(exercise(page, family, base, key, photo, out, name))
            except Exception as error:
                record.update(status='BROWSER_ERROR', error=str(error).replace(key, '[removed]'))
            finally:
                page.close()
            results = [row for row in results if row['case']!=name]
            results.append(record)
            dump(out/'results.json', dict(model=MODEL, fictional_interest=INTEREST, cases=results))
            print(name, record['status'], flush=True)
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--images', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--case', choices=[seed[0] for seed in SEEDS])
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--verified-unsent', help='Prior case/task reserved but proven never dispatched.')
    args = parser.parse_args()
    run(args.images, args.out, case=args.case, resume=args.resume, verified_unsent=args.verified_unsent)
