"""Plan dialogue plumbing. Authored responses do not measure model or microphone quality."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase
from uuid import uuid4

from sqlalchemy import func, select

from src.family.models import planning_drafts, sessions, sources
from src.family.repository import Repository, ref
from src.family.service import FamilyService
from tests.test_companion_recording import ReadySpeech
from tests.test_session_starters import Provider, draft
from tests.test_session_materials import IMAGE


class PlanningDialogueTests(TestCase):
    def setUp(self):
        self.stack = self.enterContext(ExitStack())
        folder = Path(self.stack.enter_context(TemporaryDirectory()))
        self.url = 'sqlite:///' + (folder/'family.sqlite').as_posix()
        self.replies = Provider()
        self.service = self.app()
        self.service.onboard(dict(context_consent_active=True, parent_name='Casey', child_name='Maya', child_id='maya'))

    def app(self, family='family', voice=False):
        repo = Repository(self.url, initialize=True)
        self.stack.callback(repo.close)
        service = FamilyService(repo, family, family_voice=voice, transcribe=ReadySpeech() if voice else None)
        self.stack.callback(service.close)
        service.rehearsal.session_starters.provider = self.replies
        return service

    def open(self, service=None, **more):
        return (service or self.service).planning_dialogue.open(dict(child_id='maya', **more))['draft']

    @staticmethod
    def args(d, **more):
        return dict(child_id=d['child_id'], draft_id=d['id'], version=d['version'], **more)

    def say(self, d, text, role='parent', channel='voice', service=None, **more):
        return (service or self.service).planning_dialogue.turn(
            self.args(d, text=text, role=role, channel=channel, request_id=uuid4().hex, **more))

    def finish(self, d, service=None, index=0):
        self.replies.result = dict(candidates=[draft()['candidates'][index]])
        return (service or self.service).planning_dialogue.finish(
            self.args(d,request_id='generate-{}'.format(d['version'])))

    def test_restart_turn_retry_full_words_and_explicit_finish(self):
        s = self.service.planning_dialogue
        d = self.open()
        self.assertEqual(s.status(dict(child_id='maya'))['drafts'], [])
        words = 'Ask about lunch. ' + 'Keep her exact words. ' * 65 + 'End by listening.'
        req = self.args(d, text=words, role='parent', channel='voice', request_id='voice-parent')
        d = s.turn(req)['draft']
        self.assertEqual(s.turn(req)['draft'], d)
        with self.assertRaisesRegex(ValueError,'different words'):
            s.turn(dict(req,text='Not those words'))
        with self.assertRaisesRegex(ValueError,'changed'):
            s.turn(dict(req,request_id='another-id'))
        d = self.say(d, 'Should we compare two rules?', role='assistant')['draft']
        d = self.say(d, 'Actually, just listen. No school rules.')['draft']
        self.assertEqual(self.replies.calls, [])
        fresh = self.app()
        self.assertEqual(self.open(fresh), d)
        out = self.finish(d,fresh)
        self.assertEqual(out['draft']['status'], 'READY')
        self.assertIsNone(out['saved'])
        self.assertEqual(self.replies.calls[-1][0]['planning_dialogue'], d['turns'])
        self.assertEqual(self.replies.calls[-1][1]['task'], 'PLANNING_FINAL')
        self.assertEqual(self.finish(d,fresh), out)
        again = self.app()
        ready = again.planning_dialogue.status(dict(child_id='maya'))['draft']
        self.assertEqual(again.plans.preview(dict(child_id='maya',starter={'id':ready['choice']['id']}))['brief'],
                         out['choice']['brief'])
        self.assertEqual(len(self.replies.calls), 1)
        with again.repo.transaction() as c:
            for table in (sessions, sources):
                self.assertEqual(c.scalar(select(func.count()).select_from(table)), 0)

    def test_family_voice_auto_saves_first_then_revises_same_plan_and_undo(self):
        s = self.app(voice=True)
        d = self.say(self.open(s), 'Foil boats.', service=s)['draft']
        first = self.finish(d,s)
        original = first['saved']
        self.assertEqual(first['choice']['id'], original['id'])
        self.assertEqual(self.finish(d,s)['choice']['id'], original['id'])
        self.assertEqual(s.planning_dialogue.status(dict(child_id='maya'))['drafts'], [])
        d = self.open(s,starter={'id':original['id']},reviewed=True)
        d = self.say(d, 'Try modeling clay.', service=s)['draft']
        change = self.finish(d,s,index=1)['choice']
        self.assertNotEqual(change['id'], original['id'])
        self.assertEqual(s.plans.listing(dict(child_id='maya'))['plans'],[original])
        undo = self.open(s,starter={'id':original['id']},reviewed=True)
        self.assertEqual(undo['choice']['id'],original['id'])
        self.assertFalse(any('clay' in t['text'] for t in undo['turns']))
        fresh = self.app(voice=True)
        self.assertEqual(self.open(fresh,starter={'id':original['id']},reviewed=True),undo)
        d = self.say(undo, 'No materials this time.', service=fresh)['draft']
        revision = self.finish(d,fresh,index=2)['choice']
        saved = fresh.plans.save(dict(child_id='maya',starter={'id':revision['id']},
            plan_id=original['plan_id'],expected_version=1))['plan']
        self.assertEqual((saved['version'],saved['plan_id']), (2,original['plan_id']))
        next_day = self.app(voice=True)
        self.assertEqual(self.open(next_day,starter={'id':saved['id']})['choice']['brief'], saved['brief'])
        self.assertEqual(len(self.replies.calls),3)

    def test_second_selected_source_scope_restart_and_erasure(self):
        s = self.service
        note = s.note(dict(kind='GROWTH_OBSERVATION', subject_id='maya', text='Likes clay boats.',event_id='clay-note'))
        workshop = s.rehearsal.session_starters
        key = workshop._remember('Clay','Clay shapes','Will it float?',
            binding=dict(child_id='maya',source_refs=[ref(note)]))['item']['id']
        chosen = self.say(self.open(starter={'id':key}), 'Keep it on the table.')['draft']
        scratch = self.say(self.open(),'Something else entirely.')['draft']
        fresh = self.app()
        self.assertEqual(self.open(fresh, starter={'id':key}), chosen)
        self.assertEqual(fresh.planning_dialogue.voice_context(self.args(chosen))['plan']['title'],'Clay shapes')
        self.assertEqual(self.finish(chosen,fresh)['choice']['brief']['session_guide']['minutes'],8)
        packet = self.replies.calls[-1][0]
        self.assertEqual(packet['previous_invitation']['title'],'Clay shapes')
        self.assertEqual(packet['planning_dialogue'],chosen['turns'])
        s.repo.add_person('family','CHILD','Lee','lee')
        with self.assertRaises(ValueError):
            fresh.planning_dialogue.voice_context(dict(self.args(chosen),child_id='lee'))
        fresh.note(dict(record_id=note['id'], revision=1, text='Corrected note.',event_id='corrected-clay'))
        self.assertIsNone(fresh.planning_dialogue.status(dict(child_id='maya',draft_id=chosen['id']))['draft'])
        self.assertEqual(fresh.planning_dialogue.status(dict(child_id='maya',draft_id=scratch['id']))['draft'],scratch)
        fresh.onboard({'context_consent_active':False})
        with fresh.repo.transaction() as c:
            self.assertEqual(c.scalar(select(func.count()).select_from(planning_drafts)),0)

    def test_typed_conversation_only_saves_a_response_to_the_same_turn(self):
        s = self.service
        self.replies.result = dict(reply='What happened at lunch?', plan_requested=False)
        d = self.say(self.open(), 'We only have five minutes.',channel='text')['draft']
        self.assertEqual([t['role'] for t in d['turns']], ['parent','assistant'])
        self.assertEqual(self.replies.calls[-1][1]['task'], 'PLANNING_DIALOGUE')
        self.replies.result = dict(reply='I’ll use that.',plan_requested=True)
        finish = self.say(d, 'Make the plan.',channel='text')
        self.assertIs(finish['plan_requested'],True)
        self.assertFalse(s.plans.listing(dict(child_id='maya'))['plans'])
        self.replies.result = {}
        failed = self.say(finish['draft'],'Wait, make that ten.',channel='text')
        self.assertTrue(failed['reply_unavailable'])
        self.assertEqual(failed['draft']['turns'][-1]['text'],'Wait, make that ten.')

    def test_fresh_idea_keeps_previous_scratch_and_direct_request_skips_chat(self):
        d = self.open()
        first = self.say(d, 'What makes a fair lunch line?')['draft']
        second = self.open(fresh=True)
        self.assertNotEqual(first['id'],second['id'])
        self.assertEqual(self.open(fresh=True)['id'],second['id'])
        self.assertEqual(self.service.planning_dialogue.status(dict(child_id='maya',draft_id=first['id']))['draft'],first)
        submit = self.say(second, 'Let’s plan a boat activity.', channel='text', request_plan=True)
        self.assertTrue(submit['plan_requested'])
        self.assertEqual(self.replies.calls,[])
        self.finish(submit['draft'])
        self.assertEqual(self.replies.calls[0][0]['parent_request'],'Let’s plan a boat activity.')
        self.assertNotIn('lunch',str(self.replies.calls[0][0]))

    def test_korean_assent_never_starts_a_plan(self):
        self.service.set_language(dict(language='ko'))
        self.replies.result = dict(reply='그럼 무엇을 먼저 비교할까요?',plan_requested=True)
        response = self.say(self.open(), '좋네!',channel='text')
        self.assertFalse(response['plan_requested'])
        self.assertEqual(response['draft']['turns'][-1]['text'],'그럼 무엇을 먼저 비교할까요?')
        packet, kwargs = self.replies.calls[0]
        self.assertEqual(packet['language'],'ko')
        self.assertIn('Korean',kwargs['prompt'])

    def test_exact_opening_time_and_weights_edit_is_free_and_keeps_approved_version(self):
        s = self.service
        g = draft()['candidates'][0]
        key = s.rehearsal.session_starters._remember('A boat',g['title'],g['opening'],
            session_guide=g['session_guide'],binding=dict(child_id='maya',source_refs=[]))['item']['id']
        first = s.plans.save(dict(child_id='maya',starter={'id':key}))['plan']
        self.open(starter={'id':first['id']})
        focus = dict(creativity=70, persistence=30, curiosity=0, critical_thinking=0)
        update = s.plans.revise(dict(child_id='maya',starter={'id':first['id']},text='',request_id='manual-words',
            opening='Which boat should we try?',planning=dict(minutes=6,coaching_weights=focus)))['choices'][0]
        self.assertEqual(update['opening'],'Which boat should we try?')
        self.assertEqual(update['session_guide'],dict(first['session_guide'],minutes=6))
        self.assertEqual(update['brief']['plan_preferences'],dict(minutes=6,coaching_weights=focus))
        self.assertEqual(s.plans.listing(dict(child_id='maya'))['plans'],[first])
        fresh = self.app()
        reopened = fresh.planning_dialogue.status(dict(child_id='maya'))['draft']
        self.assertEqual(reopened['choice']['id'],update['id'])
        self.assertEqual(self.open(fresh,starter={'id':first['id']},reviewed=True)['choice']['id'],first['id'])
        self.assertEqual(self.replies.calls, [])
        self.assertEqual(fresh.planning_budget.status('family')['remaining'],3)

    def test_scoped_opening_in_text_chat_only_sends_that_field(self):
        draft_choice = self.finish(self.say(self.open(), 'Compare two ways to float a boat.')['draft'])
        original = draft_choice['choice']['brief']
        d = self.say(draft_choice['draft'], 'Shorten only the first question.', channel='text')
        self.assertTrue(d['plan_requested'])
        self.assertEqual(len(self.replies.calls), 1)
        self.replies.result = {'opening': 'Which boat floats best?'}
        changed = self.service.planning_dialogue.finish(self.args(d['draft'], request_id='focused-opening'))
        self.assertEqual(changed['choice']['opening'], 'Which boat floats best?')
        packet, options = self.replies.calls[-1]
        self.assertEqual(options['task'], 'PLANNING_FIELD_EDIT')
        self.assertEqual(set(packet), {'field', 'state_version', 'current', 'parent_request', 'language'})
        brief = changed['choice']['brief']
        for key in ('session_guide', 'educational_opportunity', 'title', 'parent_request'):
            self.assertEqual(brief[key], original[key])
        self.assertEqual(self.service.planning_budget.status('family')['remaining'], 2)

    def test_korean_materials_only_edit_survives_restart_and_preserves_the_plan(self):
        self.service.set_language(dict(language='ko'))
        workshop = self.service.rehearsal.session_starters
        seed = workshop._remember('두 가지 배를 비교해요', '어떤 배가 뜰까?', '어떤 배가 더 오래 뜰까?',
                                   language='ko', binding=dict(child_id='maya', source_refs=[]),
                                   session_guide=dict(minutes=8, materials=['찰흙'],
                                       explore='두 배를 차례로 물 위에 놓아 보세요.',
                                       wrap_up='어떤 배가 더 오래 떴는지 이야기를 나눠 보세요.'))
        original = self.service.planning_dialogue.finish(
            self.args(self.open(starter={'id':seed['item']['id']}), request_id='catalog-review'))
        before = original['choice']['brief']
        self.assertIsNotNone(before.get('session_guide'))
        voice_turn = self.say(original['draft'], '준비물만: 연필, 종이컵')
        fresh = self.app()
        out = fresh.planning_dialogue.finish(self.args(voice_turn['draft'], request_id='focused-materials'))
        after = out['choice']['brief']
        self.assertEqual(after['session_guide'], dict(before['session_guide'], materials=['연필', '종이컵']))
        self.assertEqual({k:v for k,v in after.items() if k not in ('session_guide','starter_id','content_revision')},
                         {k:v for k,v in before.items() if k not in ('session_guide','starter_id','content_revision')})
        self.assertEqual(self.replies.calls, [])

    def test_mixed_change_requires_a_complete_revision(self):
        original = self.finish(self.say(self.open(), 'Compare two ways to float a boat.')['draft'])
        turn = self.say(original['draft'], 'Shorten the first question and change the learning goal to weighing evidence.',
                        channel='text', request_plan=True)
        revised = self.finish(turn['draft'], index=1)
        packet, settings = self.replies.calls[-1]
        self.assertEqual(settings['task'], 'PLANNING_FINAL')
        self.assertEqual(settings['reasoning_effort'], 'max')
        self.assertIn('previous_invitation', packet)
        self.assertIn('Rebuild the plan around the new educational purpose', settings['prompt'])
        self.assertNotEqual(revised['choice']['session_guide'], original['choice']['session_guide'])

    def test_raw_catalog_selection_keeps_the_selected_variant(self):
        first = self.open(starter={'id':'LA026','approach':'draw'})
        other = self.open(starter={'id':'LA026','approach':'try'})
        self.assertNotEqual(first['id'], other['id'])
        self.assertTrue(first['opening'])
        fresh = self.app()
        recovered = fresh.planning_dialogue.status(dict(child_id='maya',draft_id=first['id']))['draft']
        response = self.finish(recovered,fresh)
        self.assertEqual(response['choice']['brief']['approach'],'draw')
        self.assertEqual(response['choice']['opening'], first['opening'])
        self.assertEqual(self.replies.calls, [])

    def test_other_tab_saving_displayed_plan_keeps_new_unapplied_parent_request(self):
        d = self.say(self.open(),'Build a boat.')['draft']
        review = self.finish(d)
        d = self.say(review['draft'],'Actually use building blocks for the hull.')['draft']
        saved = self.service.plans.save(dict(child_id='maya',starter={'id':review['choice']['id']}))['plan']
        fresh = self.app()
        pending = self.open(fresh,starter={'id':saved['id']})
        self.assertEqual(pending['status'],'DRAFT')
        self.assertEqual(pending['turns'],d['turns'])
        self.finish(pending,fresh,index=1)
        self.assertEqual(self.replies.calls[-1][0]['parent_request'],'Actually use building blocks for the hull.')

    def test_photo_only_plan_and_corrected_material_survive_restart_without_image(self):
        s = self.service
        d = self.open()
        self.replies.result = dict(visible_materials=['blocks'], printed_product=None,printed_book=None,
                                   material_observations=['Several pieces are on the table.'])
        upload = self.args(d,photo=IMAGE,request_id='first-picture')
        d = s.planning_dialogue.material(upload)['draft']
        self.assertEqual(s.planning_dialogue.material(upload)['draft'],d)
        self.assertTrue(d['material']['tentative'])
        self.assertEqual(d['turns'],[])
        self.assertEqual(len(self.replies.calls),1)
        correction = s.planning_dialogue.material(self.args(d,correction='These are pieces of clay.',
                                                            request_id='correct-picture'))['draft']
        self.assertFalse(correction['material']['tentative'])
        fresh = self.app()
        self.assertEqual(self.open(fresh)['material'],correction['material'])
        self.assertEqual(fresh.planning_dialogue.voice_context(self.args(correction))['material'],correction['material'])
        self.finish(correction,fresh)
        packet, options = self.replies.calls[-1]
        self.assertEqual(packet['planning_material'],correction['material'])
        self.assertNotIn('blocks',str(packet))
        self.assertNotIn('photo',options)
        self.assertNotIn(IMAGE,str(packet))
        self.assertEqual([o['task'] for _,o in self.replies.calls],['SESSION_MATERIALS','PLANNING_FINAL'])
        with s.repo.transaction() as c:
            self.assertNotIn(IMAGE,str(c.execute(select(planning_drafts.c.contents)).all()))
            self.assertEqual(c.scalar(select(func.count()).select_from(sources)),0)

    def test_photo_result_arriving_after_parent_changed_direction_is_discarded(self):
        d = self.open()
        s = self.service
        self.replies.result = dict(visible_materials=['blocks'], printed_product=None,printed_book=None,
                                   material_observations=[])
        started, resume = Event(), Event()
        request = self.replies.request
        def delayed(*args,**kwargs):
            started.set()
            self.assertTrue(resume.wait(8))
            return request(*args,**kwargs)
        self.replies.request = delayed
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(s.planning_dialogue.material,self.args(d,photo=IMAGE,request_id='photo-a'))
            self.assertTrue(started.wait(8))
            try:
                self.say(d,'Forget the photo, use our library book.')
            finally:
                resume.set()
            with self.assertRaisesRegex(ValueError,'changed'):
                future.result(timeout=10)
        self.assertIsNone(self.open()['material'])

    def test_new_direction_during_final_generation_cannot_overwrite_draft(self):
        d = self.say(self.open(),'Make a clay boat.')['draft']
        started, resume = Event(), Event()
        request = self.replies.request
        def delayed(*args, **kwargs):
            started.set()
            self.assertTrue(resume.wait(8))
            return request(*args,**kwargs)
        self.replies.request = delayed
        with ThreadPoolExecutor(1) as pool:
            old = pool.submit(self.finish,d)
            self.assertTrue(started.wait(8))
            try:
                with self.assertRaisesRegex(ValueError, 'already being prepared'):
                    self.finish(d)
                latest = self.say(d,'Actually, use paper instead.')['draft']
            finally:
                resume.set()
            with self.assertRaises(ValueError):
                old.result(timeout=10)
        self.assertEqual(self.open(), latest)
        self.assertIsNone(latest['choice'])
        self.assertEqual(self.service.planning_budget.status('family')['remaining'],3)
