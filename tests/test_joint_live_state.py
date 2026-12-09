"""The live card and working note share one call without creating evidence."""
import unittest
from unittest.mock import patch

from src.coaching_jobs import CoachingJobs
from src.ede.contracts import validate
from src.ede.engine import Engine
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.state import ConversationState
from tests.test_coaching_preparation import event


class JointLiveStateTests(unittest.TestCase):
    def test_fast_card_does_not_prepare_unused_general_coaching_context(self):
        self.say('c1','We could measure the distance from either bank.')
        with patch.object(self.reasoner, 'build_context', side_effect=AssertionError('unused broad context')):
            self.decide()
        self.assertEqual(self.calls[-1]['session_evidence'][-1]['turn_id'], 'c1')

    def test_only_identical_source_words_and_previous_questions_are_referenced(self):
        from copy import deepcopy
        from src.ede.live_turn_update import compact_repeated_text
        question = 'Where would you measure the distance if the bank kept moving?'
        thought = 'I thought about counting from the bank closest to the house.'
        packet = dict(session_evidence=[dict(turn_id='c1',text=thought)],
                      cited_earlier_turns=[dict(turn_id='p0',excerpt=question)],
                      working_note=dict(open_question=dict(question=question, evidence_turn_ids=['p0']),
                          steps=[dict(summary=thought, evidence_turn_ids=['c1']),
                                 dict(summary=thought+' (inferred)', evidence_turn_ids=['c1'])]),
                      recent_delivered=[dict(message=question,kind='ELICIT')],
                      visible_points={'display-1':question,'display-2':thought},
                      followup=dict(offered=question,child_turn_ids=['c1']))
        original = deepcopy(packet)
        wire = compact_repeated_text(packet)
        self.assertEqual(packet, original)
        self.assertEqual(wire['working_note']['open_question']['question'],{'turn_text':'p0'})
        self.assertEqual(wire['working_note']['steps'][0]['summary'],{'turn_text':'c1'})
        self.assertEqual(wire['working_note']['steps'][1],original['working_note']['steps'][1])
        self.assertEqual(wire['visible_points'],{'display-1':{'recent_delivered_index':0}, 'display-2':thought})
        self.assertEqual(wire['followup'],dict(offered={'recent_delivered_index':0},child_turn_ids=['c1']))

    def test_only_budgeted_combined_live_requests_use_pointers_on_the_wire(self):
        from io import BytesIO
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.ede.reasoner import OpenAIReasoner
        from src.ede.usage_cost import measure_session

        question = 'Which of these clues could settle the question about the bridge?'
        packet = dict(state_version=7, visible_points={'d1':question},
                      recent_delivered=[dict(message=question,kind='ELICIT')])
        sent = []
        def response(request, **kwargs):
            body = json.loads(request.data)
            sent.append(json.loads(body['input']))
            return BytesIO(json.dumps(dict(model=body['model'],status='completed',
                usage=dict(input_tokens=100,output_tokens=5,input_tokens_details=dict(cached_tokens=0,cache_write_tokens=0)),
                output=[dict(content=[dict(type='output_text',text='{}')])])).encode())
        with TemporaryDirectory() as directory, patch('src.ede.reasoner.urlopen',side_effect=response):
            for budget_db, form in [('', {'move':{}}),(str(Path(directory)/'budget.db'), {}),
                                    (str(Path(directory)/'budget.db'), {'move':{}})]:
                with (patch.dict('os.environ', {'OPENAI_API_KEY':'offline','AGORA_SESSION_BUDGET_DB':budget_db}),
                      measure_session('test')):
                    provider = OpenAIReasoner(allow_paid_api=True, compact_input=True, model='gpt-6-luna')
                    provider.request(packet,prompt='test',output_schema={'properties':form},
                                     max_output_tokens=200,task='LIVE_CARD')
        self.assertEqual([s['visible_points']['d1'] for s in sent], [question,question,{'recent_delivered_index':0}])

    def setUp(self):
        with patch.dict('os.environ', {'OPENAI_API_KEY':'offline', 'EDE_JOINT_LIVE_STATE':'1'}):
            self.reasoner = GuidedReasoner(allow_paid_api=True, enable_search=False, fast_live=True)
        self.state = ConversationState('combined')
        self.state.set_controls(consent_active=True, context_consent_active=True)
        self.engine = Engine(self.state, self.reasoner, stack_enabled=True, relevance_enabled=False,
                             require_render_ack=True)
        self.addCleanup(self.engine.close)
        self.calls = []
        self.reply = {}
        self.clock = 1000
        def request(packet, *, task, output_schema, **kwargs):
            self.assertEqual(task, 'LIVE_CARD')
            if kwargs.get('on_dispatch'):
                kwargs['on_dispatch']()
            self.calls.append(packet)
            response = dict.fromkeys(output_schema['properties']) | self.reply
            validate(response, output_schema)
            return response
        provider = patch.object(self.reasoner.provider, 'request', side_effect=request)
        provider.start()
        self.addCleanup(provider.stop)

    def say(self, tid, words, role='CHILD', kind='TRANSCRIPT_FINAL'):
        self.clock += 1000
        self.engine.push(event(tid, words, role=role, start=self.clock - 199, kind=kind))

    def decide(self):
        snapshot = self.state.snapshot(self.clock)
        snapshot['delivery_policy'] = dict(cadence_is_target=True)
        candidate = self.engine.prepare_snapshot(snapshot)
        self.assertIsNone(candidate['error'], candidate['validation_error'])
        return candidate

    def test_brief_assent_does_not_supply_an_independent_explanation(self):
        self.make_paced()
        self.say('p', 'Do you think you would find them on a big oak tree?', 'PARENT')
        self.say('c', 'Err yeah.')
        self.say('p2', 'Once a year acorns grow on big oak trees.', 'PARENT')
        self.reply = dict(card=dict(kind='ELICIT', practice='critical_thinking',
            message='What makes you think acorns grow on oak trees?', evidence_turn_ids=['c']))
        candidate = self.decide()
        self.assertEqual(self.calls[-1]['latest_child_assented_to_parent_turn_id'], 'p')
        self.assertEqual(candidate['fast_draft']['generation_status'], 'ASSENT_ONLY_EVIDENCE')
        self.assertFalse(candidate['reasoning']['guidance'])

        self.reply = dict(card=dict(kind='ELICIT', practice='critical_thinking',
            message='What would you look for on the branches to check?', evidence_turn_ids=['c','p2']))
        self.assertIsNotNone(self.decide()['reasoning']['guidance'])

        self.say('idea', 'Yeah, but I think we should look beneath the tree first.')
        self.reply['card']['evidence_turn_ids'] = ['idea']
        self.assertIsNotNone(self.decide()['reasoning']['guidance'])
        self.assertNotIn('latest_child_assented_to_parent_turn_id', self.calls[-1])

    def test_real_jobs_one_call_for_shown_card_and_note_then_no_second_ledger(self):
        self.say('p', 'How could we move it?', 'PARENT')
        self.say('c', 'I can slide the box instead of lifting it.')
        self.reply = dict(move=dict(kind='NEW_IDEA', turn_id='c'), card=dict(kind='ELICIT',
            practice='creativity', message='What would change if the floor were rough?',
            evidence_turn_ids=['c']))
        jobs = CoachingJobs(self.engine)
        self.addCleanup(jobs.close)
        self.assertTrue(jobs.joint_live_state)
        jobs.pump(self.clock)
        jobs.future.result(timeout=2)
        jobs.pump(self.clock + 40)
        self.assertIsNone(jobs.ledger_future)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.state.active_card['guidance']['message'], self.reply['card']['message'])
        step, = self.state.interaction_context['steps']
        self.assertEqual(step, dict(kind='NEW_IDEA', tentative=False, evidence_turn_ids=['c'],
                                    summary='I can slide the box instead of lifting it.'))

    def test_wait_can_record_a_question_then_a_verified_change_without_repeating_it(self):
        self.say('q', 'Would wrapping it change how it slides?')
        self.reply = dict(move=dict(kind='CHILD_QUESTION', turn_id='q'))
        self.engine.commit(self.decide(), self.clock)
        self.assertIsNone(self.state.active_card)
        self.say('a', 'I was wrong. It caught on that corner.')
        self.reply = dict(move=dict(kind='REVISION', turn_id='a'))
        self.engine.commit(self.decide(), self.clock)
        self.assertEqual(self.calls[-1]['working_note']['open_question']['evidence_turn_ids'], ['q'])
        self.assertEqual([s['kind'] for s in self.state.interaction_context['steps']],
                         ['CHILD_QUESTION', 'REVISION'])
        self.say('a', 'Actually I have not tried yet.', kind='TRANSCRIPT_CORRECTED')
        self.assertFalse(self.state.interaction_context)

    def test_wrong_role_for_a_move_drops_only_the_note(self):
        self.say('p', 'I could try a different ramp.', 'PARENT')
        self.say('c', 'What happens if it slips?')
        self.reply = dict(move=dict(kind='NEW_IDEA', turn_id='p'),
                          card=dict(kind='ELICIT', practice=None, evidence_turn_ids=['c'],
                                    message='How could we catch it if it slipped?'))
        c = self.decide()
        self.assertIsNone(c['inquiry_update'])
        self.assertIn('INVALID_INQUIRY_EVIDENCE', [i['reason'] for i in c['metadata_issues']])
        self.assertTrue(self.engine.commit(c, self.clock)['issued'])

    def test_followup_uses_original_words_and_can_retire_without_a_successor(self):
        self.say('c', 'The bus is moving.')
        self.reply = dict(card=dict(kind='COUNTEREXAMPLE', practice=None, evidence_turn_ids=['c'],
                                    message='What if the bus is parked?'))
        issued = self.engine.commit(self.decide(), self.clock)
        self.engine.acknowledge_render(issued['display_id'], self.clock + 3)
        self.say('p', 'What if the bus is parked?', 'PARENT')
        self.say('a', 'Oh, you can sit inside without moving.')
        self.reply = dict(retire=dict(display_id=issued['display_id'], action='CHILD_RESPONDED',
                                      evidence_turn_ids=['p','a']),
                          followup=dict(parent_use_turn_ids=['p'], child_response_turn_ids=['a']))
        self.engine.commit(self.decide(), self.clock)
        self.assertIsNone(self.state.active_card)
        review, = self.state.learning_history[0]['reviews']
        self.assertEqual(review['causal_effect'], 'NOT_ESTABLISHED')
        self.assertEqual(review['child_response_turn_ids'], ['a'])
        self.assertIn('sit inside without moving', review['observation'])

    def test_resolution_from_unseen_turn_cannot_clear_prior_work(self):
        self.say('q', 'Why does it keep catching?')
        self.reply = dict(move=dict(kind='CHILD_QUESTION', turn_id='q'))
        self.engine.commit(self.decide(), self.clock)
        self.say('s', 'Not sure.')
        self.reply = dict(move=dict(kind='RESOLVED', turn_id='not_in_prompt'))
        self.engine.commit(self.decide(), self.clock)
        self.assertEqual(self.state.interaction_context['open_question']['evidence_turn_ids'], ['q'])

    def make_paced(self):
        self.reasoner.provider.session_budget = object()  # request is intercepted by the fixture
        jobs = CoachingJobs(self.engine)
        self.addCleanup(jobs.close)
        self.assertTrue(jobs.pace_model_calls)
        return jobs

    def finish(self, jobs):
        jobs.pump(self.clock)
        if jobs.future:
            jobs.future.result(timeout=2)
            jobs.pump(self.clock + 1)

    def test_capped_burst_reads_latest_confirmed_turn_each_twenty_seconds(self):
        jobs = self.make_paced()
        seen = []
        for n in range(65):
            self.say(f'c{n}', f'There are {n} marks on the page.')
            before = len(self.calls)
            self.finish(jobs)
            if len(self.calls) > before:
                seen.append(self.clock)
                self.assertEqual(self.calls[-1]['session_evidence'][-1]['turn_id'],f'c{n}')
        self.assertEqual(seen, [2000, 22000, 42000, 62000])
        self.assertTrue(any('COALESCING_ROUTINE_MODEL_CALL' in s.get('dispatch_waits', {})
                            for s in jobs.cadence.slots))

    def test_capped_help_and_stop_can_show_inside_model_interval(self):
        jobs = self.make_paced()
        self.say('c1','I could move it over there.')
        self.finish(jobs)
        self.assertEqual(len(self.calls),1)
        self.say('h',"I don’t know. Can you help me?")
        self.finish(jobs)
        self.assertLess(self.clock, jobs.next_routine_ms)
        self.assertTrue(self.state.display_history)
        self.assertIn('h', self.state.display_history[-1]['guidance']['evidence_turn_ids'])
        self.say('s','Can we stop now?')
        self.finish(jobs)
        self.assertIn('s', self.state.display_history[-1]['guidance']['evidence_turn_ids'])

    def test_capped_correction_reaches_model_inside_the_interval(self):
        jobs = self.make_paced()
        self.say('c1','It slid down.')
        self.finish(jobs)
        self.say('c1','It stayed in place.',kind='TRANSCRIPT_CORRECTED')
        self.finish(jobs)
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.calls[-1]['session_evidence'][-1]['text'],'It stayed in place.')

    def test_parent_only_local_wait_cannot_defer_the_first_eligible_child(self):
        jobs = self.make_paced()
        for n in range(11):
            self.say(f'p{n}', 'Tell me more.', role='PARENT')
            self.finish(jobs)
        self.assertEqual(self.calls, [])
        self.assertEqual(jobs.next_routine_ms, 0)
        self.say('first', 'I could hold it up with a stick.')
        self.finish(jobs)
        self.assertEqual(self.calls[-1]['session_evidence'][-1]['turn_id'], 'first')
        self.assertEqual(jobs.next_routine_ms, self.clock + 20000)

    def test_new_bystander_finals_do_not_rebuy_the_same_evidence_in_later_slots(self):
        jobs = self.make_paced()
        self.say('c1','We could show them pictures and ask about the objects.')
        self.finish(jobs)
        self.assertEqual(len(self.calls),1)
        for n in range(64):
            self.say(f'other-{n}', 'Wish you a good trip.', role='OTHER')
            self.finish(jobs)
        self.assertEqual(len(self.calls),1)
        self.say('c2','I want a picture where someone could give two different directions.')
        self.finish(jobs)
        self.assertEqual(len(self.calls),2)
        self.assertEqual(self.calls[-1]['session_evidence'][-1]['turn_id'],'c2')

    def assert_backchannels_do_not_buy_another_wait(self, jobs):
        self.say('idea', 'The red marks could belong to the same animal.')
        self.finish(jobs)
        self.assertEqual(len(self.calls), 1)
        self.clock += 21000
        for tid, words in [('p1', 'Mm-hmm.'), ('p2', 'Go on.'), ('p3', '응.')]:
            self.say(tid, words, 'PARENT')
            self.finish(jobs)
        self.assertEqual(len(self.calls), 1)
        self.say('test', 'We can compare the spaces between the marks.')
        self.finish(jobs)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[-1]['session_evidence'][-1]['turn_id'], 'test')

    def test_backchannels_do_not_buy_another_wait(self):
        jobs = CoachingJobs(self.engine)
        self.addCleanup(jobs.close)
        self.assert_backchannels_do_not_buy_another_wait(jobs)

    def test_backchannels_do_not_buy_another_wait_with_a_budget(self):
        self.assert_backchannels_do_not_buy_another_wait(self.make_paced())

    def test_revised_claim_followed_by_a_parent_backchannel_gets_the_early_slot(self):
        jobs = self.make_paced()
        self.say('first', 'The water came through this side.')
        self.finish(jobs)
        self.say('revision', 'No, wait, the wet mark came from the other side.')
        self.say('p', 'Mm-hmm.', 'PARENT')
        self.finish(jobs)
        self.assertEqual(len(self.calls), 2)
        self.assertIn('revision', [turn['turn_id'] for turn in self.calls[-1]['session_evidence']])
        self.assertEqual(jobs.cadence.slots[-1]['child_priority'], 'REVISION')

    def test_help_survives_a_parent_backchannel_but_not_a_substantive_reply(self):
        jobs = self.make_paced()
        self.say('idea', 'We can compare the wet lines.')
        self.finish(jobs)
        self.say('help1', 'I have no idea where to start.')
        self.say('hint', 'Start at the left edge and trace both lines.', 'PARENT')
        self.finish(jobs)
        self.assertEqual(len(self.calls), 1)
        self.say('help2', "I don't know where the water came from. Can you help me?")
        self.say('ack', 'Mm-hmm.', 'PARENT')
        self.finish(jobs)
        self.assertEqual(len(self.calls), 2)
        self.assertIn('help2', [turn['turn_id'] for turn in self.calls[-1]['session_evidence']])
        self.assertEqual(jobs.cadence.slots[-1]['child_priority'], 'HELP_REQUEST')

    def test_native_reservation_failure_does_not_start_pacing(self):
        from src.ede.reasoner import OpenAIReasoner, ProviderError
        from src.ede.session_budget import BudgetUnavailable
        from types import SimpleNamespace
        provider = self.reasoner.provider
        def deny(*args):
            raise BudgetUnavailable('SESSION_BUDGET_EXHAUSTED')
        provider.session_budget = SimpleNamespace(model='gpt-6-luna', reserve=deny)
        jobs = CoachingJobs(self.engine)
        self.addCleanup(jobs.close)
        real_send = OpenAIReasoner.request.__get__(provider, OpenAIReasoner)
        with patch.object(provider, 'request', new=real_send), patch('src.ede.reasoner.urlopen') as network:
            with self.assertRaisesRegex(ProviderError, 'SESSION_BUDGET_EXHAUSTED'):
                jobs._card_transport(provider, self.clock).request({'state_version': 1}, prompt='test',
                    output_schema={}, max_output_tokens=100, task='LIVE_CARD')
            network.assert_not_called()
        self.assertEqual(jobs.next_routine_ms, 0)

    def test_late_admission_from_an_invalidated_worker_cannot_delay_new_work(self):
        from types import SimpleNamespace
        jobs = self.make_paced()
        callbacks = []
        transport = SimpleNamespace(request=lambda packet, on_dispatch: callbacks.append(on_dispatch))
        jobs._card_transport(transport, self.clock).request({})
        jobs.discard_context_work()
        callbacks[0]()
        self.assertEqual(jobs.next_routine_ms, 0)
        jobs._card_transport(transport, self.clock + 2).request({})
        callbacks[1]()
        self.assertEqual(jobs.next_routine_ms, self.clock + 2 + 20000)
