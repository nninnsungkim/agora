import unittest

from src.iphone_experiment import Rehearsal
from src.live_coach_context import knowledge_for_card
from tests.test_knowledge_guidance import source_engine


class WorkspaceContextTests(unittest.TestCase):
    def setUp(self):
        self.app = Rehearsal()
        self.session = self.app.begin(True, 'SYNTHETIC_TEXT')['session_id']
        self.engine = self.app.engine
        self.state = self.engine.state

    def turn(self, tid, role, text, start, **extra):
        self.engine.push(dict(turn_id=tid, speaker=role, speaker_id=role.lower(), text=text,
                              start_ms=start, end_ms=start+10, **extra))

    def view(self):
        return self.app.view(self.session, include_turns=True, include_history=False,
                             include_diagnostics=False)['workspace_context']

    def test_parent_plan_survives_speech_and_hides_on_withdrawal(self):
        from src.everyday_starters import prepare_everyday

        brief = self.state.session_brief = prepare_everyday('EA247')
        before = self.view()['session_plan']
        self.assertIn('museum nearby is free', before['clue'])
        self.assertEqual(before['finish'], brief['session_guide']['wrap_up'])
        self.assertEqual(before['minutes'], 14)
        self.turn('c', 'CHILD', 'I would keep it in a museum.', 40)
        self.assertEqual(self.view()['session_plan'], before)
        self.engine.controls(consent_active=False)
        self.assertNotIn('session_plan', self.view())

    def test_parent_written_question_uses_the_same_opening_as_the_start_screen(self):
        self.state.session_brief = dict(origin='PARENT_TOPIC', parent_request='Why does a shadow move?')
        self.assertEqual(self.view()['session_plan']['opening'], 'Why does a shadow move?')

    def test_current_inquiry_uses_grounded_role_quotes_and_time_anchored_open_question(self):
        self.turn('child', 'CHILD', 'Only the willow floated.', 100)
        self.turn('adult', 'PARENT', 'What did you change?', 200)
        self.turn('more', 'CHILD', 'It was lighter.', 300)
        self.state.interaction_context = dict(open_question=dict(question='Does weight explain it?',
            evidence_turn_ids=['child', 'more']), parent_contribution_turn_ids=['adult'],
            child_idea_turn_ids=['child'], reviewed_through_turn_id='more')
        rows = self.view()['flow']
        self.assertEqual([r['text'] for r in rows], ['Only the willow floated.', 'What did you change?', 'Does weight explain it?'])
        self.assertEqual(rows[-1]['label'], 'Open question · 0:00')
        self.turn('child','PARENT','It was the cork.',100,event_type='TRANSCRIPT_CORRECTED')
        self.assertEqual([r['text'] for r in self.view()['flow']], ['What did you change?', 'It was lighter.'])
        self.turn('child', 'PARENT', 'Removed.', 100, event_type='TRANSCRIPT_RETRACTED')
        self.assertNotIn('It was the cork.', [r['text'] for r in self.view()['flow']])

    def test_unchecked_speech_and_prior_topics_cannot_be_labeled_as_current_observations(self):
        self.turn('c', 'CHILD', 'It turns.', 40)
        self.turn('p', 'PARENT', 'Shall we compare?', 80)
        self.turn('quiet', 'CHILD', 'Not eligible', 110, asr_confidence=.2)
        self.turn('unassigned', 'OTHER', 'Unsure who spoke', 120)
        self.turn('partial', 'CHILD', 'Not finished', 130, event_type='TRANSCRIPT_PARTIAL')
        self.assertEqual([r['id'] for r in self.view()['flow']], ['c','p'])
        self.engine.confirm_discussion_change('p', 200)
        self.state.interaction_context = dict(open_question=dict(question='Old question', evidence_turn_ids=['c']))
        self.assertEqual([r['id'] for r in self.view()['flow']], ['p'])
        self.engine.controls(consent_active=False)
        self.assertEqual(self.view(), dict(flow=[], card_sources={}, session_source=None))

    def test_overlapping_turns_at_a_topic_change_follow_their_actual_receipt_order(self):
        self.turn('before', 'CHILD', 'About the previous question.', 0)
        self.turn('pivot', 'PARENT', 'What about the next problem?', 0)
        self.engine.confirm_discussion_change('pivot', 100)
        self.assertEqual([r['id'] for r in self.view()['flow']], ['pivot'])
        self.turn('after', 'CHILD', 'Here is my new idea.', 0)
        self.assertEqual([r['id'] for r in self.view()['flow']], ['after', 'pivot'])

    def test_original_public_session_attribution_never_turns_the_activity_or_family_history_into_a_fact(self):
        src = dict(url='https://example.org/lunch', title='School lunch', publisher='Local news')
        self.state.session_brief = dict(source=src, origin='TIMELY_PUBLIC_TOPIC', source_fact='The district announced a trial.')
        self.assertEqual(self.view()['session_source']['text'], 'The district announced a trial.')
        self.state.session_brief['origin'] = 'SOURCE_INSPIRED_GUIDE'
        self.assertEqual(self.view()['session_source']['text'], '')
        self.state.session_brief['origin'] = 'FAMILY_HISTORY'
        self.assertIsNone(self.view()['session_source'])
        self.state.session_brief.update(origin='TIMELY_PUBLIC_TOPIC', source={**src,'url':'javascript:alert(1)'})
        self.assertIsNone(self.view()['session_source'])
        self.turn('c','CHILD','A different question.',100)
        self.engine.confirm_discussion_change('c', 200)
        self.state.session_brief.update(source=src)
        self.assertIsNone(self.view()['session_source'])

    def test_rendered_citation_uses_one_matching_checked_excerpt_and_expires_independently_of_link(self):
        engine = source_engine()
        engine.decide(100)
        card = engine.state.active_card
        engine.acknowledge_render(card['display_id'], 120, client_kind='BROWSER')
        card = engine.state.active_card
        context = engine.state.knowledge_context
        context['notes'][0]['facts'] = ['Source-backed example.']
        context.update(expires_at_ms=500, requested_for_turn_ids=['c1'])
        self.assertEqual(knowledge_for_card(engine,card,150)[0]['text'], 'Source-backed example.')
        self.assertEqual(knowledge_for_card(engine,card,501)[0]['text'], '')
        context.update(retrieved_at_ms=101)
        self.assertEqual(knowledge_for_card(engine,card,150)[0]['text'], '')
        context.update(retrieved_at_ms=99)
        context.update(requested_for_turn_ids=['different-lookup'])
        self.assertEqual(knowledge_for_card(engine,card,150)[0]['text'], '')
        context.update(requested_for_turn_ids=['c1'],review_status='DRAFT')
        self.assertEqual(knowledge_for_card(engine,card,150)[0]['text'], '')
        self.assertEqual(knowledge_for_card(engine,{**card,'invalidated':True},150), [])
        engine.controls(paused=True)
        self.assertEqual(knowledge_for_card(engine,card,150), [])
