"""Exercise the planned-material startup and retirement through the live worker."""
import unittest
from unittest.mock import patch

from src.ede.contracts import empty_attentive_guidance
from src.ede.guided_reasoner import GuidedReasoner
from src.ede.presentation import automatic_set_count
from src.iphone_experiment import Rehearsal
from tests.test_guided_events import event


def paper_bridge_material():
    return [dict(id=f'bridge-{index}', title=title, approach=approach, compare=question,
        distinction=title, skip_when=covered, when_to_use='During the paper bridge test',
        resource=dict(kind=kind, anchor_terms=['paper bridge', 'paper'], focus_terms=[focus], already=[covered]))
        for index, (title, approach, question, kind, focus, covered) in enumerate([
            ('Change the fold', 'CHECK', 'What changes if we fold the edges up and keep the cups in place?',
             'TRY', 'fold', 'tested folded and flat paper'),
            ('Where it bends', 'FOLLOW', 'Where does the bridge bend when we put a coin at each end?',
             'COMPARE', 'bend', 'put coins at both ends'),
            ('Keep the span', 'RETRY', 'Would the same bridge hold more if the cups were closer?',
             'COMPARE', 'cups', 'tested both cup distances'),
        ])]


class OpeningProvider:
    mode = 'REAL_LLM'
    prompt = 'In-process fixture'
    max_output_tokens = 2000
    supports_role_attribution = False

    def __init__(self):
        self.requests = []

    def request(self, packet, *, task, **options):
        self.requests.append((task, packet))
        if task == 'DISCUSSION_SCOPE':
            resolved = []
            outdated = []
            changed = None
            for turn in packet['new_turns']:
                if 'took the legs away' in turn['text']:
                    changed = turn['turn_id']
                if 'all the money at the tips' in turn['text']:
                    resolved.extend(dict(display_id=ref['display_id'], turn_id=turn['turn_id'])
                        for ref in packet['displayed_references'] if 'coin at each end' in ref['message']
                        and turn['turn_id'] in ref['answer_turn_ids'])
                if ('frogs use their tongues' in turn['text']
                        or turn['text'] == 'We are here to test a paper bridge.'):
                    outdated.extend(dict(display_id=ref['display_id'], turn_id=turn['turn_id'])
                        for ref in packet['displayed_references'] if ref.get('prepared_starting_point')
                        and turn['turn_id'] in ref['answer_turn_ids'])
            return dict(state_version=packet['state_version'], changed_at_turn_id=changed, recap_turn_id=None,
                        resolved_displayed=resolved if not changed else [], outdated_displayed=outdated if not changed else [],
                        draft_premise_changed_at_turn_id=None)
        if task == 'LIVE_CARD':
            return {'card': None}
        if task == 'LIVE_LEDGER':
            result = empty_attentive_guidance(packet)
            result.pop('retire_display_id', None)
            return {**result, 'speaker_assignments': [], 'stack_updates': None}
        raise AssertionError(task)

    def check_connection(self):
        return dict(enabled=True, code='LOCAL_FIXTURE', message='Local fixture')


def reasoner_with_opening_fixture():
    with patch.dict('os.environ', {'OPENAI_API_KEY': 'offline-fixture'}):
        reasoner = GuidedReasoner(allow_paid_api=True, enable_search=False, fast_live=True)
    reasoner.provider = OpeningProvider()
    return reasoner


class OpeningPreparedMaterialTests(unittest.TestCase):
    def setUp(self):
        self.app = Rehearsal(reasoner=reasoner_with_opening_fixture())
        self.sid = self.app.begin(True, 'SYNTHETIC_TEXT', 'Paper bridges')['session_id']
        self.engine = self.app.engine
        self.jobs = self.app.coaching_jobs
        self.addCleanup(self.jobs.close)
        self.engine.state.session_brief = dict(opening='How much can a paper bridge hold?', origin='PARENT_TOPIC',
            prepared_investigations=paper_bridge_material())
        self.jobs.refresh_prepared_investigations()
        self.engine.controls(context_consent_active=True)

    def cards(self):
        return self.engine.presentation(0)['guidance_stack']

    def turn(self, tid, text, now, *, role='CHILD', kind='TRANSCRIPT_FINAL', revision=1):
        self.engine.push(event(self.sid, event_id=f'{tid}-{revision}', turn_id=tid,
            event_type=kind, transcript_version=revision, text=text, source='MANUAL_TEXT',
            speaker=role, speaker_id=role.lower(), role_source='MANUAL_INPUT',
            start_ms=now-500, end_ms=now))
        self.jobs.pump(now)

    def test_first_view_issues_one_set_without_transcript_or_model(self):
        self.jobs.pump(0)
        cards = self.cards()
        self.assertEqual([card['prepared_investigation_id'] for card in cards], ['bridge-0','bridge-1','bridge-2'])
        for card in cards:
            self.assertEqual(card['guidance']['evidence_turn_ids'], [])
            self.assertEqual(card['guidance_source'], 'PREPARED_SESSION')
            self.assertTrue(card['opening_material'])
            self.engine.acknowledge_render(card['display_id'], 100, client_kind='WINDOWS')
        self.jobs.pump(200)
        self.assertEqual(automatic_set_count(self.engine.state.display_history, 200), 1)
        self.assertEqual(self.engine.reasoner.provider.requests, [])

    def test_partial_and_ordinary_followup_do_not_retire_a_question(self):
        self.jobs.pump(0)
        self.turn('c0', 'Maybe we tested folded and flat paper.', 600)
        self.turn('c1', 'We tested folded and flat paper.', 1100, kind='TRANSCRIPT_PARTIAL')
        self.assertEqual(len(self.cards()), 3)
        self.turn('c1', 'We tested folded and flat paper.', 1300, revision=2)
        self.assertEqual([row['prepared_investigation_id'] for row in self.cards()], ['bridge-1','bridge-2'])
        self.turn('p2', 'Go on.', 1900, role='PARENT')
        self.assertEqual(len(self.cards()), 2)
        self.assertEqual(len(self.engine.state.display_history), 3)

    def test_a_retired_point_does_not_reappear_as_the_plans_next_clue(self):
        from src.live_coach_context import workspace_context

        self.jobs.pump(0)
        for at in (0, 1100):
            if at:
                self.turn('c1', 'We tested folded and flat paper.', at)
            plan = workspace_context(self.engine, self.cards(), at)['session_plan']
            self.assertEqual(plan['opening'], 'How much can a paper bridge hold?')
            self.assertIsNone(plan['clue'])

    def test_withdrawing_consent_clears_the_opening_set(self):
        self.jobs.pump(0)
        self.engine.controls(context_consent_active=False)
        self.jobs.pump(100)
        self.assertEqual(self.cards(), [])
        self.assertTrue(all('guidance' not in row for row in self.engine.state.display_history))

    def test_first_final_can_replace_the_planned_topic_without_a_successor(self):
        self.jobs.pump(0)
        self.turn('c1', 'Different question. Why do frogs come out at night?', 800)
        self.assertEqual(self.cards(), [])
        self.assertEqual(self.engine.discussion_boundary['turn_id'], 'c1')
        self.assertEqual(len(self.engine.state.display_history), 3)

    def test_existing_scope_can_remove_a_paraphrased_answer_and_confirm_a_later_pivot(self):
        self.jobs.pump(0)
        for card in self.cards():
            self.engine.acknowledge_render(card['display_id'], 100)
        self.turn('c1', 'I put all the money at the tips and only one side dipped.', 1000)
        self.assertIsNotNone(self.jobs.scope_probe)
        self.jobs.scope_probe['future'].result(3)
        self.jobs.pump(1200)
        self.assertEqual([row['prepared_investigation_id'] for row in self.cards()], ['bridge-0','bridge-2'])
        self.assertEqual(len(self.engine.state.learning_history), 0)
        # Make one normal scope slot available again before a new implicit topic.
        self.jobs.cadence.suspend(2000, 'NO_RECENT_SPEECH')
        self.turn('c2', 'The table fell over when I took the legs away. Why did that happen?', 2300)
        self.assertIsNotNone(self.jobs.scope_probe)
        self.jobs.scope_probe['future'].result(3)
        self.jobs.pump(2500)
        self.assertEqual(self.cards(), [])
        self.assertEqual(self.engine.discussion_boundary['turn_id'], 'c2')
        scope_packets = [packet for task, packet in self.engine.reasoner.provider.requests
                         if task == 'DISCUSSION_SCOPE']
        self.assertEqual([p['opening_pivot_turn_ids'] for p in scope_packets], [[], ['c2']])

    def test_waits_for_consent_and_rejects_background_material_for_an_unrelated_topic(self):
        self.engine.controls(context_consent_active=False)
        self.jobs.pump(0)
        self.assertEqual(self.cards(), [])
        self.turn('c1', 'I want to make a paper airplane next.', 1000)
        self.engine.controls(context_consent_active=True)
        self.jobs.pump(1200)
        self.assertEqual(self.cards(), [])

    def test_existing_scope_retires_prepared_cards_on_an_aside_with_no_successor(self):
        self.jobs.pump(0)
        for card in self.cards():
            self.engine.acknowledge_render(card['display_id'], 100)
        self.turn('p1', 'What do you think the paper bridge can hold?', 700, role='PARENT')
        self.jobs.scope_probe['future'].result(3)
        self.jobs.pump(800)
        self.assertEqual(len(self.cards()), 3)
        self.jobs.cadence.suspend(900, 'NO_RECENT_SPEECH')
        self.turn('c1', 'I read that frogs use their tongues to catch insects.', 1000)
        self.assertIsNotNone(self.jobs.scope_probe)
        self.jobs.scope_probe['future'].result(3)
        self.jobs.pump(1200)
        self.assertEqual(self.cards(), [])
        self.assertIsNone(self.engine.discussion_boundary)
        self.assertEqual(len(self.engine.state.display_history), 3)
        self.assertTrue(all(row.get('evidence_turn_ids') == ['c1'] for row in
                            self.engine.state.presentation_events if row['action'] == 'CLEAR'))
        requests = [packet for task, packet in self.engine.reasoner.provider.requests if task == 'DISCUSSION_SCOPE']
        self.assertEqual(len(requests), 2)
        self.assertEqual([ref['new_premise_turn_ids'] for ref in requests[-1]['displayed_references']], [['c1']]*3)

    def test_first_confirmed_topic_is_not_evidence_that_opening_material_went_stale(self):
        self.jobs.pump(0)
        for card in self.cards():
            self.engine.acknowledge_render(card['display_id'], 100)
        self.turn('c1', 'We are here to test a paper bridge.', 1000)
        self.jobs.scope_probe['future'].result(3)
        self.jobs.pump(1200)
        self.assertEqual(len(self.cards()), 3)
        self.assertIsNone(self.engine.discussion_boundary)

    def test_background_material_can_appear_when_the_same_inquiry_has_started(self):
        brief = self.engine.state.session_brief
        self.engine.state.session_brief = {}
        self.jobs.refresh_prepared_investigations()
        self.turn('p1', 'How much can a paper bridge hold?', 1000, role='PARENT')
        self.engine.state.session_brief = brief
        self.jobs.refresh_prepared_investigations()
        self.jobs.pump(1200)
        self.assertEqual(len(self.cards()), 3)

    def test_hidden_opening_set_can_be_claimed_before_any_speech(self):
        from src.ede.guidance_stack import claim_buffered

        self.engine.browser_visibility(True, 0, 0)
        self.jobs.pump(0)
        cards = self.cards()
        self.assertEqual(len(cards), 3)
        self.assertTrue(all(self.jobs.buffered_point_current(card) for card in cards))
        self.engine.browser_visibility(False, 1, 100)
        ids = [card['display_id'] for card in cards]
        self.assertEqual(claim_buffered(self.engine.state, ids, 100), ids)
        for display_id in ids:
            self.engine.acknowledge_render(display_id, 200, client_kind='WINDOWS')
        self.assertEqual(automatic_set_count(self.engine.state.display_history, 200), 1)


if __name__ == '__main__':
    unittest.main()
