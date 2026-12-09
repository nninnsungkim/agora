"""Compare two fictional experience histories with one published photo in the Windows app."""
import argparse
from contextlib import ExitStack
from copy import deepcopy
from hashlib import sha256
from importlib import import_module
import os
from pathlib import Path
from secrets import token_hex
from threading import Thread

from playwright.sync_api import sync_playwright

materials = import_module('check-materials-real')
from src.family.repository import ref, stable


PROFILES = {
    'characters': (
        'Enjoys inventing odd characters and getting someone to guess their mood.',
        'I made a face with the loose building bricks. When I moved the eyebrows down, you knew it was mad.'),
    'mechanisms': (
        'Enjoys working out how to make things move and stop.',
        'I raised one side of my platform of loose building bricks. The little brick slid off. I can already do that.'),
}
PUBLIC_PHOTO_HASH = 'a5750fa349723d62fc7810fa018fe8f807eaf30a682c2fc22ee70233b8c2d809'


def seed(family, profile):
    family_id, child = family.family_id, materials.CHILD
    family.onboard(dict(context_consent_active=True, child_name='Riley', child_id=child, parent_name='Jordan'))
    interest, words = PROFILES[profile]
    note = family.note(dict(subject_id=child, text=interest))
    job = family.repo.claim_job(family_id)
    claim = dict(subject_id=child, entity_id=None, kind='INTEREST_ACTIVITY', text=interest, basis='OBSERVED',
                 source_refs=[ref(note)], valid_from=None, valid_to=None)
    output = materials.prepare_output(dict(entities=[], claims=[claim], links=[], supersedes=[]),
                                      family.repo.job_input(job), family_id+':'+job['scope'])
    family.repo.publish(job, output, 'AUTHORED_PROFILE_FIXTURE')
    session = 'prior-bricks'
    family.repo.begin(family_id, session, stable(family_id, 'owner'), child, 'Loose building bricks')
    prior = family.repo.put_source(family_id, external_key='previous-try', kind='TRANSCRIPT', subject_id=child,
        text_value=words, session_id=session, data=dict(speaker='CHILD', transcript_status='FINAL',
            input_kind='SYNTHETIC_TEXT', asr_confidence=None))
    family.repo.checkpoint(family_id, session, {}, status='ENDED')
    family.companion = materials.CompanionPilot(family, child)
    return [ref(note), ref(prior)]


class FixtureProvider:
    """Fixed rendering fixture. The authored plan is identical for both profiles."""
    model = 'AUTHORED_FIXTURE'

    def __init__(self):
        self.telemetry = []

    def request(self, packet, *, task, **options):
        if task == 'SESSION_MATERIALS':
            return dict(visible_materials=['Loose building bricks'], printed_book=None, printed_product=None,
                        material_observations=['A pile of different-colored loose building bricks.'])
        return dict(candidates=[dict(title='Fixture brick activity', opening='Which brick will you pick?',
            educational_opportunity='Choose a brick and try using it in a different way.',
            session_guide=dict(minutes=5, materials=['Loose bricks'], explore='Try an idea with the bricks.',
                               wrap_up='Show what you made.'))])


def load_recognition(ledger, expected_mode, model):
    manifest = materials.read(ledger.with_name('results.json'))
    if (manifest.get('photo_sha256') != PUBLIC_PHOTO_HASH or manifest.get('model') != model
            or manifest.get('mode') != expected_mode):
        raise ValueError('Recognition archive does not match this model, mode and public photo.')
    rows = [row for row in materials.read(ledger)['calls'] if row['kind'] == 'vision']
    if len(rows) != 1 or rows[0]['case'] != 'shared-photo' or rows[0]['status'] != 'COMPLETED':
        raise ValueError('A single completed shared-photo vision call is required.')
    if expected_mode == 'REAL_MODEL' and rows[0].get('telemetry', {}).get('task') != 'SESSION_MATERIALS':
        raise ValueError('Real mode requires the original provider vision telemetry.')
    return dict(row=rows[0], ledger_sha256=sha256(ledger.read_bytes()).hexdigest())


def compare(photo, out, *, real, recognition_from=None):
    if sha256(photo.read_bytes()).hexdigest() != PUBLIC_PHOTO_HASH:
        raise ValueError('This comparison accepts only the registered public loose-brick photo.')
    out.mkdir(parents=True, exist_ok=False)
    mode = 'REAL_MODEL' if real else 'AUTHORED_FIXTURE'
    vision_limit = 0 if recognition_from else 1
    trial = materials.Trial(out, 2, limits=dict(vision=vision_limit, creation=2, catalog=0))
    if real:
        os.environ['OPENAI_API_KEY'] = materials.secret('OPENAI_API_KEY')
        provider = materials.OpenAIReasoner(allow_paid_api=True, model=materials.MODEL,
                                           max_calls=vision_limit+2, stream=True)
    else:
        provider = FixtureProvider()
    request = provider.request
    common_inputs = {}
    archive = load_recognition(recognition_from, mode, provider.model) if recognition_from else None
    if archive:
        materials.dump(out/'reused-vision.json', archive)

    def measured_request(packet, *, task, **options):
        controls = dict(prompt_sha256=sha256(options['prompt'].encode()).hexdigest(),
                        schema=options['output_schema'], effort=options['reasoning_effort'],
                        max_tokens=options['max_output_tokens'], model=provider.model)
        if task == 'SESSION_MATERIALS':
            assert packet == dict(state_version=0)
            controls['image_sha256'] = materials.photo_digest(options['photo'])
            if archive:
                if controls != archive['row']['input']:
                    raise ValueError('Photo, vision prompt, schema, model or reasoning settings changed.')
                trial.reused.append(dict(case=trial.stage, kind='vision', ledger_sha256=archive['ledger_sha256']))
                trial.save()
                return deepcopy(archive['row']['response'])
            kind, case = 'vision', 'shared-photo'
        else:
            assert task == 'SESSION_CREATION' and not options.get('photo')
            assert packet['parent_request'] == ''
            rows = packet.get('material_child_context', [])
            if {row['text'] for row in rows} != set(PROFILES[trial.stage]):
                raise ValueError('Missing or unexpected profile evidence in '+trial.stage+' planning input.')
            pairing = dict(controls=deepcopy(controls), packet={k:v for k,v in packet.items()
                                                               if k != 'material_child_context'})
            if common_inputs and pairing != common_inputs:
                raise ValueError('The generation inputs differ outside the profile evidence.')
            common_inputs.update(deepcopy(pairing))
            controls['packet'] = deepcopy(packet)
            kind, case = 'creation', trial.stage
        return trial.attempt(kind, controls, lambda: request(packet, task=task, **options),
                             provider.telemetry, case=case)

    provider.request = measured_request
    results = dict(mode=mode, model=provider.model,
                   photo_sha256=PUBLIC_PHOTO_HASH, source=materials.SEEDS[1][2],
                   photo_credit=materials.SEEDS[1][1], cases=[])
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='msedge', headless=True)
        try:
            for profile, evidence in PROFILES.items():
                trial.stage = profile
                with ExitStack() as stack:
                    repo = materials.Repository('sqlite:///:memory:', initialize=True)
                    stack.callback(repo.close)
                    family = materials.FamilyService(repo, materials.FAMILY, transcribe=materials.FrozenSpeech({}),
                                                     family_voice=True, guided_pilot=True)
                    stack.callback(family.close)
                    family.rehearsal.session_starters = materials.SessionWorkshop(provider)
                    refs = seed(family, profile)
                    key = token_hex(16)
                    server = stack.enter_context(materials.create_server('127.0.0.1', 0, key, family.rehearsal))
                    worker = Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
                    worker.start()
                    stack.callback(worker.join, 3)
                    stack.callback(server.shutdown)
                    page = browser.new_page(viewport=dict(width=1440, height=900))
                    stack.callback(page.close)
                    result = materials.exercise(page, family, f'http://127.0.0.1:{server.server_port}', key,
                                                photo, out, profile)
                    result.update(profile=profile, authored_history=list(evidence), source_refs=refs)
                    results['cases'].append(result)
                    materials.dump(out/'results.json', results)
                    if result['status'] != 'SHOWN_AND_PREVIEWED':
                        raise RuntimeError(result)
                    print(profile, result['elapsed_to_card_ms'], 'ms', flush=True)
        finally:
            browser.close()
    expected_calls = ['vision'] * vision_limit + ['creation', 'creation']
    assert [row['kind'] for row in trial.rows] == expected_calls
    if archive:
        assert [entry['case'] for entry in trial.reused] == list(PROFILES)
    else:
        assert trial.reused == [dict(case='shared-photo', kind='vision')]
    results['paid_requests'] = len(trial.rows) if real else 0
    materials.dump(out/'results.json', results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--photo', type=Path, default=Path('.local/materials-public-20261125/loose-bricks.jpg'))
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--recognition-from', type=Path,
                        help='Reuse the verified shared vision response from an earlier pair calls.json.')
    parser.add_argument('--real', action='store_true', help='Use up to three explicitly authorized paid calls.')
    args = parser.parse_args()
    compare(args.photo, args.out, real=args.real, recognition_from=args.recognition_from)
