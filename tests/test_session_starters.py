"""Authored responses exercise generation plumbing, not educational quality."""
from copy import deepcopy
from importlib.util import find_spec
import unittest
from src.session_starters import SessionWorkshop
from src.ede.reasoner import ProviderError
from src.ede.context import coaching_context
from src.iphone_experiment import Rehearsal


def draft():
    return dict(candidates=[
        dict(
            title='The boat that cannot get bigger',
            educational_opportunity='Choose what to change about a boat while keeping its passengers and material.',
            opening='Your foil boat sinks with two passengers. Can you carry both using the same sheet?',
            session_guide=dict(
                minutes=8, materials=['Aluminum foil', 'Bowl of water', 'Two counters'],
                explore='Let the child reshape the foil and choose where to set the counters. If water comes in over one edge, test whether changing only the placement makes a difference.',
                wrap_up='Let the child take both passengers on a final trip and call out which change mattered.',
            ),
        ),
        dict(
            title='A heavy boat, a light stone',
            educational_opportunity='Pick two shapes to compare and say what the comparison would tell you.',
            opening='A heavy ship floats, but a small stone sinks. What would you change about the stone to make it float?',
            session_guide=dict(
                minutes=7, materials=['Bowl of water', 'Waterproof modeling clay'],
                explore='Use a lump of clay as the stand-in for the stone. If it sinks, let the child change its shape without removing any clay. Compare how it sits in the water.',
                wrap_up='Have the child show two shapes made from the same clay and point out the difference that mattered.',
            ),
        ),
        dict(
            title='Cargo on the roof',
            educational_opportunity='Design a different way to carry the cargo and decide when to revise it.',
            opening='Imagine moving all the cargo from the bottom of a boat to its roof. Would it float just as well?',
            session_guide=dict(
                minutes=5, materials=[],
                explore='Let the child invent two versions of the same cargo boat. If they expect no difference, add one sideways wave and ask what each boat might do.',
                wrap_up='Have the child pack one final version of their imaginary boat and explain where the heaviest box goes.',
            ),
        ),
    ])


def playful_ending_draft():
    result = draft()
    result['candidates'][0]['session_guide']['wrap_up'] = (
        'At the last crossing, have the child narrate the passengers’ dramatic rescue.'
    )
    return result


class Provider:
    model='FIXTURE_NOT_A_MODEL'
    def __init__(self): self.calls=[];self.result=draft();self.error=None
    def request(self, value, **kwargs):
        self.calls.append((deepcopy(value),kwargs))
        if self.error: raise self.error
        return deepcopy(self.result)


class CreationTests(unittest.TestCase):
    def setUp(self):
        self.provider=Provider();self.workshop=SessionWorkshop(self.provider)
        self.request=dict(prompt='Why do boats float?',request_id='request-1')

    def test_preview_reuse_and_real_session_share_server_owned_content(self):
        value=self.workshop.generate(self.request)
        self.assertEqual(self.workshop.generate(self.request),value)
        self.assertEqual(len(self.provider.calls),1)
        self.assertEqual(self.provider.calls[0][1]['task'],'SESSION_CREATION')
        self.assertEqual(self.provider.calls[0][1]['reasoning_effort'],'medium')
        self.assertEqual(set(self.provider.calls[0][0]),{'state_version','parent_request'})
        self.assertEqual(len(value['candidates']),3)
        selected=value['candidates'][1]
        app=Rehearsal();app.session_starters=self.workshop
        opened=app.begin(True,'SYNTHETIC_TEXT',starter={'id':selected['item']['id']})
        brief=coaching_context(app.engine.state.snapshot(0))['session_brief']
        self.assertEqual(brief,opened['session_brief'])
        self.assertEqual(brief['origin'],'AI_CREATED_SESSION')
        self.assertIsNone(brief['parent_brief'])
        self.assertEqual(brief['opening'],draft()['candidates'][1]['opening'])
        self.assertEqual(brief['session_guide'], draft()['candidates'][1]['session_guide'])
        self.assertNotIn(draft()['candidates'][0]['opening'],str(brief))
        self.assertEqual(brief['parent_request'],self.request['prompt'])
        self.assertNotIn('possible_perspectives',brief)
        self.assertNotIn('twist',brief)
        self.assertEqual(app.engine.state.turns,{})
        self.assertIsNone(app.live)

    def test_selected_guide_can_be_revised_without_changing_the_original(self):
        original = self.workshop.generate(self.request)['candidates'][0]['brief']
        revision_request = dict(prompt='Keep the first question. Make the ending playful.',
                                request_id='revision-1')
        previous = dict(id=original['starter_id'])
        self.provider.result = playful_ending_draft()
        response = self.workshop.generate(revision_request, previous_invitation=previous)
        revised = response['candidates'][0]['brief']
        self.assertEqual(self.workshop.generate(revision_request, previous_invitation=previous), response)
        self.assertEqual(len(self.provider.calls), 2)
        packet = self.provider.calls[-1][0]
        self.assertEqual(packet['parent_request'], revision_request['prompt'])
        self.assertEqual(packet['previous_invitation'], {
            key: original[key] for key in ('title', 'opening', 'session_guide', 'parent_request', 'educational_opportunity')
        })
        self.assertEqual(revised['opening'], original['opening'])
        self.assertNotEqual(revised['session_guide']['wrap_up'], original['session_guide']['wrap_up'])
        self.assertEqual(revised['original_parent_request'], original['parent_request'])
        self.assertEqual(revised['parent_request'], revision_request['prompt'])
        self.assertNotEqual(revised['content_revision'], original['content_revision'])
        self.assertEqual(self.workshop.prepare({'id': original['starter_id']}), original)

    def test_generation_allows_a_bare_opening_and_a_flexible_duration(self):
        self.provider.result['candidates'][0]['session_guide'] = None
        self.provider.result['candidates'][1]['session_guide']['minutes'] = None
        bare, flexible, _ = self.workshop.generate(self.request)['candidates']
        self.assertIsNone(bare['brief'].get('session_guide'))
        self.assertIsNone(flexible['brief']['session_guide']['minutes'])

    def test_one_or_two_on_topic_openings_are_complete_responses(self):
        for count in (1, 2):
            self.provider.result = dict(candidates=draft()['candidates'][:count])
            value = self.workshop.generate(dict(self.request, request_id='openings-'+str(count)))
            self.assertEqual(len(value['candidates']), count)

    @unittest.skipUnless(find_spec('sqlalchemy'), 'Family Context dependencies are optional.')
    def test_revision_rechecks_child_and_source_before_calling_the_provider(self):
        from src.family.repository import Repository
        from src.family.service import FamilyService
        from tests.test_starter_context import StarterCompiler

        repo = Repository('sqlite:///:memory:', initialize=True)
        self.addCleanup(repo.close)
        source_kinds = {}
        service = FamilyService(repo, 'revision-family', compiler=StarterCompiler(source_kinds))
        self.addCleanup(service.close)
        service.rehearsal.session_starters = self.workshop
        service.onboard(dict(context_consent_active=True, parent_name='Alex',
                             child_name='Kai', child_id='kai'))
        repo.add_person('revision-family', 'CHILD', 'Robin', 'robin')
        source = repo.put_source('revision-family', external_key='boat-memory', kind='PARENT_NOTE',
                                 subject_id='kai', text_value='Kai likes finding out why boats float.')
        source_kinds[source['id']] = 'INTEREST_TOPIC'
        while service.worker.run_once():
            pass
        result = service.generate_starters(dict(self.request, child_id='kai'))
        original = result['candidates'][0]['brief']
        self.assertTrue(self.provider.calls[0][0]['child_context'])
        revision = dict(prompt='Make only the ending playful.', request_id='revision-check',
                        previous_starter_id=original['starter_id'])
        with self.assertRaisesRegex(ValueError, 'has changed'):
            service.generate_starters(dict(revision, child_id='robin'))
        service.note(dict(record_id=source['id'], revision=source['revision'],
                          text='Correction: Kai was asking about something else.'))
        with self.assertRaisesRegex(ValueError, 'has changed'):
            service.generate_starters(dict(revision, child_id='kai'))
        self.assertEqual(len(self.provider.calls), 1)

    def test_client_cannot_inject_brief_or_reuse_another_host_id(self):
        value=self.workshop.generate(self.request)['candidates'][0]
        for selection in ({'id':value['item']['id'],'situation':'Injected'}, {'id':[]}, {'id':'GC_foreign'}):
            with self.assertRaises(ValueError):self.workshop.prepare(selection)
        with self.assertRaises(ValueError):SessionWorkshop().prepare({'id':value['item']['id']})
        with self.assertRaises(ValueError):self.workshop.generate(dict(self.request,prompt='Different prompt'))

    def test_invalid_input_disabled_active_and_cap_never_call_provider(self):
        for changes in ({'prompt':''},{'prompt':'x'*1201},{'approach':'invented'},{'request_id':'x'}):
            with self.assertRaises(ValueError):self.workshop.generate(dict(self.request,**changes))
        with self.assertRaises(ValueError):self.workshop.generate(self.request,active=True)
        with self.assertRaises(ValueError):SessionWorkshop().generate(self.request)
        with self.assertRaises(ValueError):SessionWorkshop(self.provider,max_attempts=0).generate(self.request)
        self.assertEqual(self.provider.calls,[])

    def test_failed_or_invalid_response_is_not_retried_or_selected(self):
        invalid_title=draft();invalid_title['candidates'][0]['title']='x'*61
        invalid_long=draft();invalid_long['candidates'][0]['opening']='x '*61
        duplicates=draft();duplicates['candidates'][1]=duplicates['candidates'][0]
        missing_guide = draft()
        missing_guide['candidates'][0].pop('session_guide')
        invalid_guide = draft()
        invalid_guide['candidates'][0]['session_guide'].pop('wrap_up')
        for response in ({}, invalid_title, invalid_long, duplicates, missing_guide, invalid_guide,
                         dict(candidates=[]), dict(candidates=draft()['candidates'] + draft()['candidates'][:1]),
                         dict(draft(), perspectives=['Forced perspective']*2)):
            with self.subTest(response=response):
                provider=Provider();provider.result=response;workshop=SessionWorkshop(provider)
                for _ in range(2):
                    with self.assertRaises(ValueError):workshop.generate(self.request)
                self.assertEqual(len(provider.calls),1)
                self.assertEqual(workshop.rows,{})
        self.provider.error=ProviderError('CALL_BUDGET_EXHAUSTED')
        with self.assertRaisesRegex(ValueError,'CALL_BUDGET_EXHAUSTED'):self.workshop.generate(self.request)
        self.assertEqual(self.workshop.attempts,1)

    def test_clearing_drafts_does_not_reset_spending_limit(self):
        value=self.workshop.generate(self.request)['candidates'][0];self.workshop.clear()
        self.assertEqual(self.workshop.rows,{})
        self.assertEqual(self.workshop.requests,{})
        self.assertEqual(self.workshop.attempts,1)
        with self.assertRaises(ValueError):self.workshop.prepare({'id':value['item']['id']})

    def test_own_topic_is_verbatim_without_a_provider_or_forced_structure(self):
        for topic in ('Why do boats float?', 'We just want to talk about what happened at school.',
                      'A book we are reading together. No debate.', 'We want to build a marble run.'):
            with self.subTest(topic=topic):
                workshop=SessionWorkshop()
                result=workshop.use_topic(dict(prompt=topic))
                app=Rehearsal();app.session_starters=workshop
                app.begin(True,'SYNTHETIC_TEXT',starter={'id':result['item']['id']})
                snapshot=app.engine.state.snapshot(0)
                brief=coaching_context(snapshot)['session_brief']
                self.assertEqual(brief['parent_request'],topic)
                self.assertEqual(brief['opening'], topic if topic.endswith('?') else None)
                self.assertIsNone(brief['parent_brief'])
                self.assertEqual(brief['origin'],'PARENT_TOPIC')
                self.assertEqual(snapshot['session_evidence'],[])
                self.assertEqual(workshop.attempts,0)
                self.assertTrue(all(k not in brief for k in ('tension','perspectives','question','twist','try_it')))

    def test_exhausted_generation_budget_does_not_block_own_topic(self):
        workshop=SessionWorkshop(self.provider,max_attempts=0)
        value=workshop.use_topic({'prompt':'We want to make something.'})
        self.assertIsNone(value['brief']['opening'])
        self.assertEqual(self.provider.calls,[])

    def test_alleged_news_is_preserved_as_request_not_verified_knowledge(self):
        topic='my daughter is really into NVIDIA Chinese spy scandal. what should I do?'
        result=self.workshop.generate(dict(prompt=topic,request_id='news-seed-01'))['candidates'][0]
        app=Rehearsal();app.session_starters=self.workshop
        app.begin(True,'SYNTHETIC_TEXT',starter={'id':result['item']['id']})
        context=coaching_context(app.engine.state.snapshot(0))
        self.assertEqual(context['session_brief']['parent_request'],topic)
        self.assertEqual(context['session_brief']['evidence_status'],'SETUP_NOT_CONVERSATION_EVIDENCE')
        self.assertIsNone(context['session_brief']['parent_brief'])
        self.assertEqual(app.engine.state.turns,{})
        self.assertFalse(context.get('knowledge_sources'))
