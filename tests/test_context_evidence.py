"""Authored source-selection fixtures, not coaching or ASR performance evidence."""
from datetime import datetime, timedelta, timezone
import json
import unittest

from src.family.compiler import prepare_output
from src.family.context_evidence import MAX_NEIGHBORS, surrounding_source_ids
from src.family.repository import ContextError, Repository, ref
from src.family.service import FamilyService
from tests.test_family_context import authored_event


class ContextEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.repo = Repository('sqlite:///:memory:', initialize=True)
        self.addCleanup(self.repo.close)
        self.family = FamilyService(self.repo, 'exchange-family')
        self.addCleanup(self.family.close)
        people = self.family.onboard(dict(context_consent_active=True,
            parent_name='Casey', child_name='Maya', child_id='maya'))['people']
        self.parent = next(person['id'] for person in people if person['kind'] == 'PARENT')
        self.repo.add_person('exchange-family', 'CHILD', 'Sam', 'sam')
        self.origin = datetime.now(timezone.utc) - timedelta(days=1)

    def begin(self, sid='past', child='maya'):
        self.repo.begin('exchange-family', sid, self.parent, child, 'An earlier discussion')

    def turn(self, key, text, role, second, *, sid='past', owner=None, score=.99):
        return self.repo.put_source('exchange-family', external_key=sid+':'+key,
            text_value=text, kind='TRANSCRIPT', session_id=sid,
            subject_id=owner or ('maya' if role == 'CHILD' else self.parent),
            occurred_at=(self.origin+timedelta(seconds=second)).isoformat(), queue=False,
            data=dict(speaker=role, transcript_status='FINAL', input_kind='SYNTHETIC_TEXT',
                      asr_confidence=score, start_ms=second*1000, end_ms=second*1000+500))

    def end(self, sid='past'):
        self.repo.checkpoint('exchange-family', sid, {}, status='ENDED')

    def exchange(self):
        self.begin()
        before = self.turn('before', 'Which rule would you choose?', 'PARENT', 1)
        seed = self.turn('seed', 'Tablets could stay at school on weekends.', 'CHILD', 2)
        after = self.turn('after', 'What would someone miss out on?', 'PARENT', 3)
        self.turn('unrelated', 'I have put the dishes away.', 'PARENT', 4)
        self.end()
        return before, seed, after

    def pack(self, **options):
        return self.family.pack('maya', 'tablets', parent_id=self.parent, **options)

    def test_child_match_includes_question_and_response_without_repeated_keyword(self):
        before, seed, after = self.exchange()
        packed = self.pack()
        self.assertEqual([row['id'] for row in packed['evidence']],
                         [before['id'], seed['id'], after['id']])
        self.assertEqual([row['text'] for row in packed['records']],
                         [before['text'], seed['text'], after['text']])
        self.assertTrue(all(row['origin_session_id'] == 'past' for row in packed['records']))
        self.assertEqual(packed, self.pack())

    def test_parent_question_can_find_an_answer_that_does_not_repeat_the_topic(self):
        self.begin()
        question = self.turn('question', 'Should tablets work on weekends?', 'PARENT', 1)
        answer = self.turn('answer', 'Only if everyone can get a turn.', 'CHILD', 2)
        self.turn('next', 'What does everyone need?', 'PARENT', 3)
        self.end()
        self.assertEqual([row['id'] for row in self.pack()['evidence']],
                         [question['id'], answer['id']])

    def test_compiled_reference_expands_original_exchange_without_changing_its_refs(self):
        before, seed, after = self.exchange()
        self.repo.enqueue('exchange-family', 'session:past')
        job = self.repo.claim_job('exchange-family')
        inputs = self.repo.job_input(job)
        output = prepare_output(dict(entities=[], links=[], supersedes=[], claims=[dict(
            subject_id=None, entity_id='past', kind='SESSION_SUMMARY',
            text='The learner suggested leaving devices at school outside school days.',
            basis='OBSERVED', source_refs=[ref(seed)], valid_from=None, valid_to=None)]),
            inputs, 'exchange-family:'+job['scope'])
        self.repo.publish(job, output, 'AUTHORED_CONTEXT_FIXTURE_NOT_AI')
        self.assertEqual(self.family.pack('maya', 'unmatched word', parent_id=self.parent)['records'], [])
        packed = self.pack()
        summary = next(row for row in packed['records'] if row['record_kind'] == 'PAST_SESSION_CONTEXT')
        self.assertEqual(summary['source_refs'], [ref(seed)])
        self.assertEqual([row['id'] for row in packed['evidence']],
                         [before['id'], seed['id'], after['id']])

    def test_sibling_live_excluded_and_future_sessions_never_supply_context(self):
        _, seed, _ = self.exchange()
        for sid, child, ended in [('sibling', 'sam', True), ('current', 'maya', False),
                                  ('excluded', 'maya', True), ('future', 'maya', True)]:
            self.begin(sid, child)
            self.turn('question', 'Tablets in this other discussion.', 'PARENT', 10, sid=sid)
            self.turn('answer', 'A private answer from another conversation.', 'CHILD', 11,
                      sid=sid, owner=child)
            if ended:
                self.end(sid)
        # The future record is still in an ended session; date validation must
        # protect the request independently of its status and keyword match.
        from sqlalchemy import update
        from src.family.models import sources
        with self.repo.transaction() as connection:
            connection.execute(update(sources).where(sources.c.session_id == 'future').values(
                occurred_at=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()))
        packed = self.pack(exclude_session='excluded')
        self.assertIn(seed['id'], {row['id'] for row in packed['evidence']})
        self.assertEqual({row['origin_session_id'] for row in packed['records']}, {'past'})

    def test_compiler_cannot_receive_shared_parents_turn_from_a_siblings_session(self):
        self.begin('matching')
        own = self.turn('own', 'Tablets could stay at school on weekends.', 'PARENT', 1, sid='matching')
        self.end('matching')
        self.begin('sibling', 'sam')
        other = self.turn('other', own['text'], 'PARENT', 2, sid='sibling')
        self.end('sibling')
        self.begin('current')
        self.turn('current', own['text'], 'CHILD', 3, sid='current')
        self.end('current')
        for _ in range(3):
            job=self.repo.claim_job('exchange-family')
            self.assertIsNotNone(job)
            if job['scope']=='session:current':
                break
            self.repo.publish(job,dict(entities=[],claims=[],links=[],supersedes=[]),'EMPTY_TEST_COMPILER')
        self.assertEqual(job['scope'],'session:current')
        packet = self.repo.job_input(job)
        self.assertIn(own['id'], {row['id'] for row in packet['reference_sources']})
        self.assertNotIn(other['id'], json.dumps(packet))
        with self.assertRaisesRegex(ContextError, 'SOURCE_NOT_FOUND'):
            self.repo.begin('exchange-family', 'cross-child', self.parent, 'maya', 'Tablets',
                            from_source_id=other['id'])

    def test_specific_topic_does_not_match_generic_dialogue_or_old_notes(self):
        self.exchange()
        self.family.note(dict(kind='PARENT_NOTE', subject_id='maya',
                              text='Before practice, ask whether she should change her violin strings.'))
        self.family.note(dict(kind='PHILOSOPHY', text='Give her time to change her own mind.'))
        pack = self.family.pack('maya', 'Should we change the soccer referee decision after kickoff?',
                                parent_id=self.parent)
        self.assertEqual([row['kind'] for row in pack['evidence']], ['PHILOSOPHY'])

    def test_confirmed_topic_change_hides_old_history_without_fetching_new_memory(self):
        _, tablets, _ = self.exchange()
        self.begin('soccer')
        soccer = self.turn('soccer', 'Soccer referees could change a decision before kickoff.', 'CHILD', 1, sid='soccer')
        self.end('soccer')
        app = self.family.rehearsal
        sid = app.begin_context(dict(adult_script_consent=True, child_id='maya', topic='Tablets'))['session_id']
        self.assertIn(tablets['id'], {row['id'] for row in app.engine.state.historical_evidence})
        app.ingest(sid, authored_event(sid,'tablets','We would have to leave them at school.'))
        event = authored_event(sid,'soccer','Should soccer referees be able to change a decision after kickoff?')
        event.update(start_ms=1000,end_ms=2000)
        app.ingest(sid, event)
        app.engine.confirm_discussion_change('soccer', 2000)
        app.refresh_context()
        from src.ede.context import coaching_context
        self.assertIn(tablets['id'],{r['id'] for r in app.engine.state.historical_evidence})
        shown = coaching_context(app.engine.state.snapshot(2000))['historical_evidence']
        self.assertNotIn(tablets['id'],{r['id'] for r in shown})
        self.assertNotIn(soccer['id'],{r['id'] for r in shown})
        app.control(sid,'end')
        sid=app.begin_context(dict(adult_script_consent=True,child_id='maya',topic='Soccer referees'))['session_id']
        self.assertIn(soccer['id'],{r['id'] for r in app.engine.state.historical_evidence})

    def test_uncertain_or_wrong_owner_neighbors_are_not_replaced_with_distant_turns(self):
        self.begin()
        self.turn('distant-before', 'Do we need a different rule?', 'PARENT', 1)
        self.turn('uncertain', 'I am not sure what was said.', 'PARENT', 2, score=.1)
        seed = self.turn('seed', 'Tablets could stay at school.', 'CHILD', 3)
        self.turn('wrong-owner', 'The other child said this.', 'CHILD', 4, owner='sam')
        self.turn('distant-after', 'Let us talk about that later.', 'PARENT', 5)
        self.end()
        self.assertEqual([row['id'] for row in self.pack()['evidence']], [seed['id']])

    def test_correction_deletion_and_consent_change_the_exact_exchange(self):
        before, seed, after = self.exchange()
        initial = self.pack()
        changed = self.family.note(dict(record_id=before['id'], revision=1,
            text='Who would disagree with that rule?'))
        corrected = self.pack()
        self.assertNotEqual(initial['version'], corrected['version'])
        self.assertNotIn(before['text'], json.dumps(corrected))
        refs = [item for row in corrected['source_manifest'] for item in row['source_refs']]
        self.assertIn(ref(changed), refs)
        self.assertNotIn(ref(before), refs)
        self.family.erase(dict(record_id=after['id'], revision=1))
        deleted = self.pack()
        self.assertNotIn(after['text'], json.dumps(deleted))
        self.assertNotIn(after['id'], json.dumps(deleted))
        self.family.erase(dict(record_id=seed['id'], revision=1))
        self.assertEqual(self.pack()['records'], [])
        self.family.onboard(dict(context_consent_active=False))
        with self.assertRaisesRegex(ContextError, 'CONTEXT_CONSENT_REQUIRED'):
            self.pack()

    def test_neighbor_and_existing_packet_limits_still_bound_large_histories(self):
        self.begin()
        rows = [self.turn(str(index), 'A recorded statement '+str(index),
                          'CHILD' if index % 3 == 1 else 'PARENT', index)
                for index in range(60)]
        self.end()
        seeds = {row['id'] for row in rows[1::3]}
        neighbors = surrounding_source_ids(rows, seeds, {row['id'] for row in rows})
        self.assertLessEqual(len(neighbors), MAX_NEIGHBORS)
        packed = self.family.pack('maya', parent_id=self.parent,
            preferred_source_refs=[ref(row) for row in rows if row['id'] in seeds])
        self.assertLessEqual(len(packed['source_manifest']), 24)
        self.assertLessEqual(sum(len(row['text']) for row in packed['evidence']), 14000)
        self.assertLessEqual(len(json.dumps(packed, sort_keys=True)), 60000)

    def test_large_neighbors_cannot_displace_match_or_expand_character_budget(self):
        self.begin()
        self.turn('before', 'A preceding question. '+ 'context ' * 1000, 'PARENT', 1)
        seed = self.turn('seed', 'Tablets: '+ 'reason ' * 1100, 'CHILD', 2)
        self.turn('after', 'A following question. '+ 'context ' * 1000, 'PARENT', 3)
        self.end()
        packed = self.pack()
        self.assertEqual([row['id'] for row in packed['evidence']], [seed['id']])
        self.assertEqual(packed['evidence'][0]['text'], seed['text'])
        self.assertLessEqual(sum(len(row['text']) for row in packed['evidence']), 14000)


if __name__ == '__main__':
    unittest.main()
