"""Durability and lineage of explicitly saved plans, using isolated family databases."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch
import unittest

if find_spec('sqlalchemy') is None:
    raise unittest.SkipTest('Optional Family Context dependencies are required.')

from sqlalchemy import select, func
from src.family.models import saved_plans, sessions
from src.family.repository import ContextError, Repository, ref
from src.family.service import FamilyService
from src.family.companion import CompanionPilot
from src.companion_recording import CompanionRecording
from src.ede.context import coaching_context
from tests.test_companion_recording import ReadySpeech
from tests.test_session_starters import Provider, draft


class SavedPlanTests(unittest.TestCase):
    def setUp(self):
        self.stack = self.enterContext(ExitStack())
        folder = self.stack.enter_context(TemporaryDirectory())
        self.url = 'sqlite:///' + (Path(folder) / 'family.db').as_posix()
        self.service = self.make_service()
        self.service.onboard(dict(context_consent_active=True, parent_name='Casey',
                                  child_name='Maya',child_id='maya'))

    def make_service(self, name='family-one', voice=False):
        repo = Repository(self.url, initialize=True)
        self.stack.callback(repo.close)
        service = FamilyService(repo, name, family_voice=voice, transcribe=ReadySpeech() if voice else None)
        self.stack.callback(service.close)
        return service

    def candidate(self, text='How would a boat carry both?', refs=(), **fields):
        return self.service.rehearsal.session_starters._remember(
            text, 'Two boats', text, binding=dict(child_id='maya', source_refs=list(refs)),
            session_guide=draft()['candidates'][0]['session_guide'], **fields)['item']['id']

    def save(self, key, **fields):
        return self.service.plans.save(dict(child_id='maya',starter={'id':key},**fields))['plan']

    @staticmethod
    def begin(service, plan):
        return service.rehearsal.begin_context(dict(child_id='maya',adult_script_consent=True,
                input_kind='SYNTHETIC_TEXT',starter={'id':plan['id']}))

    def test_only_selected_version_survives_reopen_and_starts_exact_coach(self):
        self.candidate('A discarded idea')
        key = self.candidate()
        first = self.save(key)
        self.assertEqual(self.save(key), first)
        provider = self.service.rehearsal.session_starters.provider = Provider()
        provider.result = dict(candidates=[draft()['candidates'][2]])
        choices = self.service.plans.revise(dict(child_id='maya',starter={'id': first['id']},
            text='Five minutes with no materials.',request_id='plan-revision-1'))['choices']
        self.assertEqual(provider.calls[0][0]['previous_invitation']['opening'], first['opening'])
        edit = choices[0]['id']
        self.assertEqual(self.service.plans.listing({'child_id':'maya'})['plans'], [first])
        second = self.save(edit, plan_id=first['plan_id'],expected_version=1)
        self.assertEqual((first['plan_id'],2), (second['plan_id'],second['version']))
        self.assertEqual(second, self.save(edit,plan_id=first['plan_id'],expected_version=1))
        self.assertEqual(second['opening'], choices[0]['opening'])
        self.assertEqual(second['session_guide']['materials'], [])
        with self.assertRaisesRegex(ContextError, 'newer version'):
            self.begin(self.service,first)
        fresh = self.make_service()
        self.assertEqual(fresh.plans.listing({'child_id':'maya'})['plans'],[second])
        self.assertEqual(fresh.plans.open(dict(child_id='maya',plan_id=second['plan_id'],version=2))['plan'],second)
        result = self.begin(fresh,second)
        actual = coaching_context(fresh.rehearsal.engine.state.snapshot(0))['session_brief']
        for field in ('title','opening','session_guide','content_revision','saved_plan'):
            self.assertEqual(result['session_brief'][field], second['brief'][field])
            self.assertEqual(actual[field], second['brief'][field])
        self.assertEqual(self.begin(fresh,second)['session_id'],result['session_id'])
        self.assertEqual(fresh.plans.listing({'child_id':'maya'})['plans'], [])
        restarted = self.make_service()
        with self.assertRaisesRegex(ContextError,'already started'):
            self.begin(restarted,second)
        self.assertEqual(restarted.rehearsal.restore(result['session_id'])['session_id'],result['session_id'])
        self.assertEqual(restarted.rehearsal.engine.state.session_brief['saved_plan'],actual['saved_plan'])

    def test_child_family_and_version_guards(self):
        original = self.save(self.candidate())
        self.service.repo.add_person('family-one','CHILD','Lee','lee')
        another = self.make_service(name='other')
        another.onboard(dict(context_consent_active=True,child_name='Other',child_id='other-child'))
        for service, child in [(self.service,'lee'),(another,'other-child')]:
            self.assertEqual(service.plans.listing(dict(child_id=child))['plans'],[])
            with self.assertRaises(ContextError):
                service.rehearsal.prepare_starter({'id':original['id']},child_id=child)
            with self.assertRaises(ContextError):
                service.plans.save(dict(child_id=child,starter={'id':original['id']}))
        with self.assertRaisesRegex(ContextError,'edit made to'):
            self.save(self.candidate('A different invitation'),plan_id=original['plan_id'],expected_version=1)
        with self.assertRaises(ContextError):
            self.service.plans.open(dict(child_id='maya',plan_id=original['plan_id'],version=True))

    def test_correction_deletion_and_revocation_invalidate_stored_and_cached_versions(self):
        for kind in ('correct','delete'):
            row = self.service.note(dict(kind='GROWTH_OBSERVATION', subject_id='maya',
                text='Private earlier thought',event_id='source-'+kind))
            key = self.candidate('Dependent wording', [ref(row)])
            selected = self.save(key)
            self.service.rehearsal.prepare_starter({'id':selected['id']},child_id='maya')
            if kind=='correct':
                self.service.note(dict(record_id=row['id'],revision=1,
                                       text='Corrected idea',event_id='corrected-note'))
            else:
                self.service.erase(dict(record_id=row['id'],revision=1))
            self.assertEqual(self.service.plans.listing(dict(child_id='maya'))['plans'],[])
            with self.assertRaises(ContextError):
                self.begin(self.service,selected)
            with self.service.repo.transaction() as c:
                self.assertFalse(c.execute(select(saved_plans.c.id)).all())
        self.save(self.candidate())
        self.service.onboard({'context_consent_active':False})
        with self.service.repo.transaction() as c:
            self.assertFalse(c.execute(select(saved_plans)).all())

    def test_checkpoint_failure_rolls_back_start_and_leaves_saved_plan_retryable(self):
        plan = self.save(self.candidate())
        with patch.object(self.service.repo, 'checkpoint', side_effect=RuntimeError('disk error')):
            with self.assertRaisesRegex(RuntimeError,'disk error'):
                self.begin(self.service,plan)
        with self.service.repo.transaction() as c:
            self.assertFalse(c.execute(select(sessions)).all())
        self.assertEqual(self.service.plans.listing({'child_id':'maya'})['plans'],[plan])
        self.assertTrue(self.begin(self.service,plan)['session_id'])

    def test_correcting_plan_evidence_after_start_removes_live_and_persisted_opening(self):
        original = self.service.note(dict(kind='GROWTH_OBSERVATION', subject_id='maya',
            text='The child uses paper sails.',event_id='sails-observation'))
        selected = self.save(self.candidate('A personal sail question', [ref(original)]))
        sid = self.begin(self.service, selected)['session_id']
        self.service.note(dict(record_id=original['id'],revision=1,
                               text='Those were paper hats.',event_id='changed-sails'))
        engine = self.service.rehearsal.engine
        self.assertIsNone(engine.state.session_brief)
        self.assertNotIn('session_brief',coaching_context(engine.state.snapshot(0)))
        self.assertNotIn('personal sail',str(self.service.repo.session('family-one',sid)))
        with self.assertRaises(ContextError):
            self.service.plans.open(dict(child_id='maya',plan_id=selected['plan_id'],version=1))

    def test_an_activity_can_be_chosen_again_after_its_saved_plan_was_used(self):
        key = self.candidate()
        original = self.save(key)
        started = self.begin(self.service,original)
        self.service.rehearsal.control(started['session_id'],'end')
        again = self.save(key)
        self.assertNotEqual(original['plan_id'],again['plan_id'])
        self.assertEqual(self.save(key),again)

    def test_saved_catalog_activity_keeps_selected_approach(self):
        from src.conundrums import catalog
        item = catalog()['items'][0]['id']
        draw = self.service.plans.save(dict(child_id='maya',starter=dict(id=item,approach='draw')))['plan']
        talk = self.save(item)
        self.assertNotEqual(draw['plan_id'],talk['plan_id'])
        self.assertEqual(draw['brief']['approach'],'draw')
        self.assertEqual(self.begin(self.make_service(),draw)['session_brief']['first_move'],draw['brief']['first_move'])

    def test_targeted_edit_sends_selected_variant_and_accepts_exactly_one_result(self):
        from src.conundrums import catalog
        app = self.service.rehearsal
        provider = app.session_starters.provider = Provider()
        selection = dict(id=catalog()['items'][1]['id'],approach='draw')
        prior = self.service.plans.preview(dict(child_id='maya',starter=selection))['brief']
        request = dict(child_id='maya',starter=selection,text='We have five minutes.',request_id='single-edit')
        candidate = draft()['candidates'][0]
        candidate.update(title=prior['title'],opening=prior['first_move'])
        provider.result = dict(candidates=[candidate])
        edited = self.service.plans.revise(request)['choices']
        self.assertEqual(len(edited),1)
        self.assertEqual(edited[0]['opening'],prior['first_move'])
        packet, options = provider.calls[0]
        expected = {field:prior[field] for field in ('title','question','situation','first_move','educational_opportunity',
            'investigation','approach','setting','competing_considerations','possible_perspectives') if prior.get(field)}
        self.assertEqual(packet['previous_invitation'],expected)
        candidates = options['output_schema']['properties']['candidates']
        self.assertEqual((candidates['minItems'],candidates['maxItems']),(1,1))
        self.assertIn('Copy its title, opening',options['prompt'])
        provider.result = draft()
        with self.assertRaisesRegex(ValueError,'incomplete'):
            self.service.plans.revise(dict(request,request_id='extra-edit'))
        self.assertEqual(self.service.plans.preview(dict(child_id='maya',starter=selection))['brief'],prior)

    def test_passive_preview_revalidates_without_starting_preparation(self):
        app = self.service.rehearsal
        row = self.service.note(dict(kind='GROWTH_OBSERVATION',subject_id='maya',text='Earlier thought',event_id='peek'))
        draft_id = self.candidate(refs=[ref(row)])
        saved = self.save(draft_id)
        with patch.object(app,'warm_preparation',side_effect=AssertionError('passive preview started preparation')):
            for key in (draft_id,saved['id']):
                brief = self.service.plans.preview(dict(child_id='maya',starter={'id':key}))['brief']
                self.assertEqual(brief['title'],saved['title'])
            self.service.erase(dict(record_id=row['id'],revision=1))
            for key in (draft_id,saved['id']):
                with self.assertRaises(ValueError):
                    self.service.plans.preview(dict(child_id='maya',starter={'id':key}))

    def test_selected_preparation_identity_and_dependencies_survive_restart(self):
        from src.ede.prepared_cards import MOON_ROUTE
        workshop = self.service.rehearsal.session_starters
        selected = workshop._remember('', **MOON_ROUTE,
            binding=dict(child_id='maya',source_refs=[]))['item']['id']
        plan = self.save(selected)
        material = plan['brief']['prepared_investigations']
        self.assertTrue(material and all(option['id'] for option in material))
        self.assertTrue(plan['brief']['plan_preparation']['version'])
        new = self.make_service()
        started = self.begin(new,plan)
        self.assertEqual(started['session_brief']['prepared_investigations'],material)
        self.assertEqual(started['session_brief']['plan_preparation'],plan['brief']['plan_preparation'])

    def test_ready_optional_material_remains_bound_to_its_separate_source(self):
        app = self.service.rehearsal
        source = self.service.note(dict(kind='GROWTH_OBSERVATION',subject_id='maya',
              text='Observed a child weighing sand.',event_id='prep-source'))
        key = self.candidate()
        brief = app.prepare_starter({'id':key}, child_id='maya')
        responder = Provider()
        responder.result = dict(investigations=[
            dict(distinction=f'Idea {n}', compare=f'Try approach {n}', leave_to_child='Choose how.',
                 skip_when='Already done.') for n in range(3)])
        app.session_preparer.provider = responder
        prep = app.warm_preparation(brief,binding=dict(source_refs=[ref(source)]),
                                    target_child_id='maya',is_current=lambda:True)
        app.session_preparer._records[prep['id']]['future'].result(timeout=4)
        plan = self.save(key)
        self.assertEqual(plan['brief']['plan_preparation']['id'],prep['id'])
        self.assertEqual(plan['source_refs'],[ref(source)])
        self.assertEqual(len(plan['brief']['prepared_investigations']),3)
        self.service.erase(dict(record_id=source['id'],revision=1))
        self.assertEqual(self.service.plans.listing({'child_id':'maya'})['plans'], [])

    def test_competing_server_instances_create_only_one_session(self):
        plan = self.save(self.candidate())
        other = self.make_service()
        ready = Barrier(2)
        def attempt(service):
            ready.wait(timeout=2)
            try:
                return self.begin(service,plan)['session_id']
            except ContextError as exc:
                self.assertIn('already started',str(exc))
                return None
        with ThreadPoolExecutor(max_workers=2) as workers:
            outcomes = list(workers.map(attempt, [self.service,other]))
        self.assertEqual(sum(bool(sid) for sid in outcomes),1)
        with self.service.repo.transaction() as c:
            self.assertEqual(c.scalar(select(func.count()).select_from(sessions)),1)
            self.assertIn(c.scalar(select(saved_plans.c.session_id)),outcomes)

    def test_family_recording_handoff_opens_saved_version_and_deduplicates_submit(self):
        plan = self.save(self.candidate())
        family = self.make_service(voice=True)
        host = family.rehearsal
        family.companion = CompanionPilot(family,'maya',recording=host)
        bridge = CompanionRecording(host,host)
        prepared = bridge.prepare(dict(starter={'id':plan['id']},child_id='maya'))
        self.assertEqual(prepared['session_brief']['saved_plan'],plan['brief']['saved_plan'])
        payload = dict(adult_script_consent=True,input_kind='ADULT_AUDIO',starter={'id':prepared['starter_id']})
        started = bridge.start(payload)
        self.assertEqual(started['session_brief']['saved_plan'],plan['brief']['saved_plan'])
        self.assertEqual(bridge.start(payload)['session_id'],started['session_id'])
