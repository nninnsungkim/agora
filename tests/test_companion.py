"""Fictional companion offers through the existing family and session boundaries."""
import importlib.util
import unittest
from types import SimpleNamespace
from unittest.mock import patch

if importlib.util.find_spec('sqlalchemy') is None:
    raise unittest.SkipTest('Optional Family Context dependencies are required.')

from src.family.companion import CompanionPilot
from src.family.companion_fixture import MAP_EVIDENCE, MAP_OPENING, PILOT_CHILD, PILOT_FAMILY, seed_companion_fixture
from src.family.repository import Repository
from src.family.service import FamilyService
from src.ede.reasoner import ProviderError
from tests.test_session_materials import BOOK, IMAGE, MaterialsProvider
from tests.test_session_starters import Provider


class CompanionTests(unittest.TestCase):
    def setUp(self):
        repo = Repository('sqlite:///:memory:', initialize=True)
        self.addCleanup(repo.close)
        self.service = FamilyService(repo, PILOT_FAMILY)
        self.addCleanup(self.service.close)
        seed_companion_fixture(self.service)
        self.pilot = self.service.companion = CompanionPilot(self.service, PILOT_CHILD)

    def test_initial_invitation_arrives_without_parent_input(self):
        result = self.pilot.inbox({})
        self.assertEqual(result['mode'], 'LOCAL_PILOT')
        self.assertEqual(result['child_id'], PILOT_CHILD)
        self.assertEqual(result['child_name'], 'Maya')
        first, = result['messages']
        self.assertEqual(first['role'], 'companion')
        self.assertEqual(len(first['choices']), 3)
        self.assertEqual(first['choices'][0]['opening'], MAP_OPENING)
        self.assertEqual(self.pilot.inbox({}), result)

    def test_full_plan_uses_age_and_time_and_stays_a_draft_until_a_parent_starts(self):
        self.service.set_child_age(dict(child_id=PILOT_CHILD, age=8))
        self.assertEqual(self.pilot.inbox({})['child_age'], 8)
        provider = Provider()
        provider.result = dict(candidates=[dict(title='Games with fair turns',
            opening='What if the oldest player got two turns every round?',
            educational_opportunity='Compare one reason for a rule with who gets the next turn.',
            session_guide=dict(minutes=10, materials=[], explore='Try a few rules out loud.',
                               wrap_up='Pick a rule you would keep.'))])
        self.service.rehearsal.session_starters.provider = provider
        settings = dict(minutes=15, difficulty='GENTLE')
        result = self.pilot.reply(dict(text='Playground fairness', intent='plan', request_id='planned-age',
                                       planning=settings))
        self.assertNotEqual(self.service.rehearsal.phase, 'live')
        packet, options = provider.calls[0]
        self.assertEqual(packet['child_age'], 8)
        self.assertEqual(packet['plan_preferences'], settings)
        self.assertEqual(options['output_schema']['properties']['candidates']['maxItems'], 1)
        selection = dict(id=result['starting_choice']['id'])
        plan = self.service.plans.save(dict(child_id=PILOT_CHILD, starter=selection))['plan']
        self.assertEqual(plan['brief']['session_guide']['minutes'], 15)
        self.assertEqual(plan['brief']['plan_preferences'], settings)
        self.assertEqual(plan['brief']['child_age'], 8)
        revised, = self.service.plans.revise(dict(child_id=PILOT_CHILD, starter={'id': plan['id']},
            text='Ten minutes today.', request_id='planned-age-edit'))['choices']
        self.assertEqual(revised['brief']['session_guide']['minutes'], 10)
        self.assertEqual(revised['brief']['plan_preferences'], dict(minutes=10, difficulty='GENTLE'))

    def test_age_requires_an_owned_child_and_is_deleted_on_withdrawal(self):
        repo = self.service.repo
        parent = next(row['id'] for row in self.service.library()['people'] if row['kind'] == 'PARENT')
        for payload in (dict(child_id='another-family-child', age=8),
                        dict(child_id=parent, age=8), dict(child_id=PILOT_CHILD, age=True)):
            with self.assertRaises(ValueError):
                self.service.set_child_age(payload)
        self.service.set_child_age(dict(child_id=PILOT_CHILD, age=9))
        self.assertEqual(repo.child_age(PILOT_FAMILY, PILOT_CHILD), 9)
        self.service.onboard(dict(context_consent_active=False))
        self.service.onboard(dict(context_consent_active=True, child_name='Maya', child_id=PILOT_CHILD))
        self.assertIsNone(repo.child_age(PILOT_FAMILY, PILOT_CHILD))

    def test_source_opens_an_optional_plan_and_uses_the_original_revision(self):
        record = self.service.note(dict(kind='PARENT_NOTE', subject_id=PILOT_CHILD,
                                        text='Maya wondered why two socks dry at different speeds.',
                                        event_id='plan-from-history'))
        request = dict(child_id=PILOT_CHILD, record_id=record['id'], revision=record['revision'])
        choice = self.service.plans.from_source(request)['choice']
        brief = self.service.plans.preview(dict(child_id=PILOT_CHILD,starter=dict(id=choice['id'])))['brief']
        self.assertEqual(brief['parent_brief'], record['text'])
        self.assertTrue(brief['opening'].endswith('?'))
        self.assertNotEqual(brief['opening'], record['text'])
        self.service.erase(dict(record_id=record['id'], revision=record['revision']))
        with self.assertRaises(ValueError):
            self.service.plans.preview(dict(child_id=PILOT_CHILD,starter=dict(id=choice['id'])))

    def test_materials_option_includes_an_activity_before_the_session_starts(self):
        provider = Provider()
        guide = dict(minutes=None, materials=['String'],
                     explore='Make two shapes using the same string and compare which has more room.',
                     wrap_up='Keep the shape that would give your animals more room.')
        provider.result = dict(candidates=[dict(title='Make an animal pen', educational_opportunity='Compare two shapes using the same string.',
            opening='Can you make a bigger pen with the same string?', session_guide=guide)])
        self.service.rehearsal.session_starters.provider = provider
        result = self.pilot.reply(dict(text='A piece of string', intent='materials', request_id='string-activity'))
        choice, = result['messages'][-1]['choices']
        self.assertEqual(choice['activity'], guide['explore'])
        self.assertNotEqual(self.service.rehearsal.phase, 'live')

    def test_photo_opens_one_complete_plan_without_text_and_starts_only_after_selection(self):
        self.service.set_child_age(dict(child_id=PILOT_CHILD, age=7))
        provider = MaterialsProvider(book=BOOK)
        workshop = self.service.rehearsal.session_starters
        workshop.provider = provider
        payload = dict(text='', photo=IMAGE, intent='material_plan', request_id='picture-book-plan')
        reply = self.pilot.reply(payload)
        self.assertEqual(self.pilot.reply(payload),reply)
        self.assertEqual(len(provider.calls),2)
        choice = reply['starting_choice']
        self.assertEqual(reply['messages'][-1]['choices'],[choice])
        packet, options = provider.calls[-1]
        self.assertEqual(packet['child_age'],7)
        self.assertEqual(packet['material_context']['printed_book'],BOOK)
        self.assertEqual(options['output_schema']['properties']['candidates']['maxItems'],1)
        self.assertNotIn('photo',options)
        self.assertNotIn(IMAGE,str(reply)+str(workshop.rows))
        self.assertNotEqual(self.service.rehearsal.phase,'live')
        plan = self.service.plans.save(dict(child_id=PILOT_CHILD,starter={'id':choice['id']}))['plan']
        started = self.service.rehearsal.begin_context(dict(adult_script_consent=True,input_kind='SYNTHETIC_TEXT',
            child_id=PILOT_CHILD,starter={'id':plan['id']}))
        self.assertEqual(started['session_brief']['session_guide'],plan['session_guide'])

    def test_changed_recommendations_refresh_even_with_same_first_question(self):
        original = self.pilot.inbox({})['messages'][-1]['choices']
        recommended = self.service.recommend_starters(PILOT_CHILD)
        alternate = next(item for item in recommended['everyday'] if item['id'] not in {row['id'] for row in original})
        with patch.object(self.service, 'recommend_starters', return_value=dict(items=[recommended['items'][0], alternate, recommended['items'][2]])):
            choices = self.pilot.inbox({})['messages'][-1]['choices']
        self.assertEqual(choices[0], original[0])
        self.assertEqual(choices[1]['id'], alternate['id'])

    def test_restored_invitation_can_anchor_another_reply(self):
        provider = Provider()
        self.service.rehearsal.session_starters.provider = provider
        restored = self.pilot.inbox({})['messages'][-1]['choices'][0]
        self.pilot.reply(dict(text='Something about space', request_id='space-demo'))
        self.pilot.reply(dict(text='Make it shorter', request_id='restored-demo', choice_id=restored['id']))
        packet, _ = provider.calls[-1]
        self.assertEqual(packet['previous_invitation']['opening'], MAP_OPENING)

    def test_reply_selects_a_changed_opening_and_starts_a_real_text_session(self):
        changed = self.pilot.reply(dict(text='Make it shorter', request_id='short-demo'))
        choice = changed['messages'][-1]['choices'][0]
        self.assertNotEqual(choice['opening'], MAP_OPENING)
        self.assertEqual(changed['messages'][-2]['text'], 'Make it shorter')
        self.assertEqual(self.pilot.reply(dict(text='Make it shorter', request_id='short-demo')), changed)

        soccer = self.pilot.reply(dict(text='Something about soccer', request_id='soccer-demo'))
        choice = soccer['messages'][-1]['choices'][0]
        self.assertIn('pass', choice['opening'])
        self.assertEqual(len(soccer['messages']), 5)
        started = self.service.rehearsal.begin_context(dict(adult_script_consent=True,
            input_kind='SYNTHETIC_TEXT', child_id=PILOT_CHILD, starter={'id': choice['id']}))
        self.assertEqual(started['session_brief']['opening'], choice['opening'])
        self.assertEqual(started['session_brief']['origin'], 'LOCAL_PILOT_STARTER')
        self.assertFalse(self.service.rehearsal.engine.state.turns)
        self.assertFalse(self.service.rehearsal.session_starters.attempts)
        with self.assertRaisesRegex(ValueError, 'End the current conversation'):
            self.pilot.reply(dict(text='Robots', request_id='active-demo'))

    def test_correction_retires_invitation_and_its_bound_revision(self):
        original = self.pilot.inbox({})['messages'][0]['choices'][0]
        revised = self.pilot.reply(dict(text='Shorter', request_id='short-demo'))['messages'][-1]['choices'][0]
        source = next(row for row in self.service.library()['sources'] if row['text'] == MAP_EVIDENCE)
        self.service.note(dict(record_id=source['id'], revision=source['revision'], text='I want to ride to the library.'))
        remaining = self.pilot.inbox({})['messages']
        ids = [choice['id'] for message in remaining for choice in message.get('choices', [])]
        self.assertNotIn(original['id'], ids)
        self.assertNotIn(revised['id'], ids)
        self.assertTrue(ids)
        for choice in (original, revised):
            with self.assertRaisesRegex(ValueError, 'has changed'):
                self.service.rehearsal.prepare_starter({'id': choice['id']}, child_id=PILOT_CHILD)

    def test_current_choice_checks_the_original_invitation_before_handoff(self):
        first = self.pilot.inbox({})['messages'][0]
        alternative = first['choices'][1]
        self.assertEqual(self.pilot.current_choice(alternative['id']), alternative)
        self.assertIsNone(self.pilot.current_choice('EA010'))
        source = next(row for row in self.service.library()['sources'] if row['text'] == MAP_EVIDENCE)
        self.service.note(dict(record_id=source['id'], revision=source['revision'], text='I meant the bus map.'))
        self.assertIsNone(self.pilot.current_choice(first['choices'][0]['id']))
        self.assertIsNone(self.pilot.current_choice(alternative['id']))

    def test_withdrawal_clears_companion_messages(self):
        self.pilot.reply(dict(text='Shorter', request_id='short-demo'))
        self.service.onboard(dict(context_consent_active=False))
        self.assertFalse(self.pilot.messages)
        with self.assertRaises(ValueError):
            self.pilot.inbox({})

    def test_model_receives_selected_invite_without_unrelated_history(self):
        provider = Provider()
        self.service.rehearsal.session_starters.provider = provider
        inbox = self.pilot.inbox({})
        self.assertEqual(inbox['mode'], 'REAL_LLM')
        self.assertFalse(provider.calls)
        selected = inbox['messages'][-1]['choices'][1]
        request = dict(text='A city where nobody can whistle', request_id='invented-keyword', choice_id=selected['id'])
        result = self.pilot.reply(request)
        self.assertEqual(result, self.pilot.reply(request))
        self.assertEqual(len(result['messages'][-1]['choices']), 3)
        self.assertEqual(len(provider.calls), 1)
        packet, options = provider.calls[0]
        self.assertEqual(packet['parent_request'], request['text'])
        from src.ede.prepared_cards import SCHOOLYARD_SHADE
        self.assertEqual(packet['previous_invitation'], {
            **{key:selected[key] for key in ('title','opening')},
            'session_guide': SCHOOLYARD_SHADE['session_guide'],
            'educational_opportunity': SCHOOLYARD_SHADE['educational_opportunity'],
            'prepared_investigations': SCHOOLYARD_SHADE['prepared_investigations'],
        })
        self.assertNotIn('child_context', packet)
        self.assertEqual(options['task'], 'SESSION_CREATION')

    def test_model_error_is_visible_and_companion_waits_during_recording(self):
        provider = Provider()
        provider.error = ProviderError('PROVIDER_CONNECTION_ERROR')
        self.service.rehearsal.session_starters.provider = provider
        before = self.pilot.inbox({})['messages']
        with self.assertRaisesRegex(ValueError, 'PROVIDER_CONNECTION_ERROR'):
            self.pilot.reply(dict(text='Time travel', request_id='provider-error'))
        self.assertEqual(self.pilot.inbox({})['messages'], before)
        self.pilot.recording = SimpleNamespace(phase='live')
        with self.assertRaisesRegex(ValueError, 'End the current conversation'):
            self.pilot.reply(dict(text='Time travel', request_id='active-recording'))
        self.assertEqual(len(provider.calls), 1)

    def test_new_subject_preserves_grade_and_selects_only_related_history(self):
        provider = Provider()
        provider.result = dict(candidates=[dict(title='In your neighborhood', educational_opportunity=None,
            opening='Where have you seen water access matter around you?', session_guide=None)])
        self.service.rehearsal.session_starters.provider = provider
        prior = self.pilot.inbox({})['messages'][0]['choices'][0]
        text = 'Water access issues my eighth grader encounters'
        payload = dict(text=text, intent='openings', request_id='water-angles', choice_id=prior['id'])
        choice, = self.pilot.reply(payload)['messages'][-1]['choices']
        packet, _ = provider.calls[-1]
        self.assertEqual(packet, dict(state_version=0, parent_request=text))
        brief = self.service.rehearsal.prepare_starter({'id':choice['id']}, child_id=PILOT_CHILD)
        self.assertEqual(brief['parent_request'], text)
        self.assertFalse(self.service.rehearsal.preparation_inputs(brief, child_id=PILOT_CHILD)['context'])
        self.pilot.reply(dict(payload, text='Comparing maps', request_id='map-angles'))
        self.assertTrue(provider.calls[-1][0].get('child_context'))

    def test_exact_topic_does_not_need_a_generator_and_is_child_bound(self):
        request = dict(text='Which neighborhoods get a library?', intent='exact', request_id='library-topic')
        answer = self.pilot.reply(request)
        self.assertEqual(answer, self.pilot.reply(request))
        chosen = answer['starting_choice']
        self.assertEqual(chosen['opening'], request['text'])
        self.assertEqual(chosen, self.pilot.current_choice(chosen['id']))
        self.assertEqual(self.service.rehearsal.session_starters.attempts, 0)
        with self.assertRaisesRegex(ValueError, 'has changed'):
            self.service.rehearsal.prepare_starter({'id':chosen['id']}, child_id='another-child')
