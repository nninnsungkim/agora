"""Evidence and isolation for the session starter projection."""
import importlib.util
import unittest

if importlib.util.find_spec('sqlalchemy') is None:
    raise unittest.SkipTest('Optional Family Context dependencies are required.')

from src.family.compiler import CompilerWorker
from src.family.inquiry import InquiryProjects
from src.family.repository import ContextError, Repository, ref
from src.family.starter_context import starter_context


class StarterCompiler:
    mode = 'AUTHORED_FIXTURE_NOT_AI'

    def __init__(self, source_kinds):
        self.source_kinds = source_kinds

    def compile(self, packet):
        claims = []
        for source in packet['sources']:
            kind = self.source_kinds.get(source['id'])
            if kind:
                claims.append(dict(
                    subject_id=source['subject_id'], entity_id=None, kind=kind,
                    text=source['text'], basis='INFERRED' if kind == 'NEXT_INQUIRY' else 'OBSERVED',
                    source_refs=[ref(source)], valid_from=source['occurred_at'], valid_to=None,
                ))
        return dict(entities=[], claims=claims, links=[], supersedes=[])


class StarterContextTests(unittest.TestCase):
    def setUp(self):
        self.repo = Repository('sqlite:///:memory:', initialize=True)
        self.addCleanup(self.repo.close)
        self.repo.configure('family-a', True)
        self.source_kinds = {}
        for kind, identifier in [('PARENT', 'alex'), ('CHILD', 'maya'), ('CHILD', 'sam')]:
            self.repo.add_person('family-a', kind, identifier.title(), identifier)

    def add_source(self, key, text, *, child='maya', claim=None, session=None, confidence=.99, occurred_at=None):
        data = {}
        if session:
            data.update(speaker='CHILD', transcript_status='FINAL', asr_confidence=confidence, input_kind='SYNTHETIC_TEXT')
        source = self.repo.put_source('family-a', external_key=key, text_value=text, subject_id=child,
                                      kind='TRANSCRIPT' if session else 'PARENT_NOTE', session_id=session, data=data,
                                      occurred_at=occurred_at)
        if claim:
            self.source_kinds[source['id']] = claim
        return source

    def compile(self):
        worker = CompilerWorker(self.repo, StarterCompiler(self.source_kinds), family='family-a')
        while worker.run_once():
            pass
        self.assertTrue(all(job['status'] == 'DONE' for job in self.repo.listing('family-a')['jobs']))

    def test_balances_child_interests_and_reliable_completed_conversation(self):
        topic = self.add_source('topic', 'She keeps looking for dinosaur tracks.', claim='INTEREST_TOPIC')
        activity = self.add_source('activity', 'She likes comparing small differences.', claim='INTEREST_ACTIVITY')
        self.add_source('sibling', 'Sam looks for dinosaur eggs.', child='sam', claim='INTEREST_TOPIC')
        self.repo.begin('family-a', 'ended', 'alex', 'maya', 'Dinosaur tracks')
        turn = self.add_source('turn', 'What if the dinosaur tracks were made on different days?', session='ended')
        self.add_source('uncertain', 'I saw dinosaur bones in the shed.', session='ended', confidence=.1)
        self.repo.checkpoint('family-a', 'ended', {}, status='ENDED')
        self.repo.begin('family-a', 'open', 'alex', 'maya', 'Dinosaur tracks')
        self.add_source('live', 'Why are these dinosaur tracks upside down?', session='open')
        self.compile()

        records = starter_context(self.repo, 'family-a', 'maya')
        self.assertEqual({row['record_kind'] for row in records},
                         {'INTEREST_TOPIC', 'INTEREST_ACTIVITY', 'RECENT_CHILD_TURN'})
        self.assertCountEqual([row['source_refs'][0] for row in records], [ref(topic), ref(activity), ref(turn)])
        relevant = starter_context(self.repo, 'family-a', 'maya', 'Dinosaur tracks')
        self.assertCountEqual([row['source_refs'][0] for row in relevant], [ref(topic), ref(turn)])
        self.assertEqual(starter_context(self.repo, 'family-a', 'maya', 'How do magnets work?'), [])

    def test_material_interest_prefers_relevance_then_the_date_it_was_observed(self):
        topic = self.add_source('recent-space', 'Maya likes inventing spacecraft missions.', claim='INTEREST_TOPIC',
                        occurred_at='2026-11-24T00:00:00+00:00')
        recent = self.add_source('recent-print', 'Maya likes printing leaf patterns on paper.',
                                 claim='INTEREST_ACTIVITY', occurred_at='2026-11-22T00:00:00+00:00')
        self.add_source('older-uploaded-later', 'Maya liked printing leaf patterns with paint.',
                        claim='INTEREST_ACTIVITY', occurred_at='2026-11-08T00:00:00+00:00')
        self.compile()
        records = starter_context(self.repo, 'family-a', 'maya', material={'visible_materials': ['Leaf patterns']})
        self.assertEqual([row['source_refs'] for row in records], [[ref(recent)], [ref(topic)]])
        book = {'visible_materials': ['Book'], 'printed_book': {'title': 'Fox and Crow'}}
        self.assertEqual([row['source_refs'] for row in starter_context(self.repo, 'family-a', 'maya', material=book)],
                         [[ref(recent)]])

    def test_photo_context_selects_evidence_of_experience_without_guessing_ability(self):
        self.add_source('sibling', 'Sam made a clay dragon.', child='sam', claim='CHILD_CONTEXT')
        self.add_source('unrelated', 'She read a whole novel.', claim='CHILD_CONTEXT')
        activity = self.add_source('play', 'She loves making people laugh.', claim='INTEREST_ACTIVITY')
        clay = self.add_source('clay', 'She has made clay figures that stand on two feet.', claim='CHILD_CONTEXT')
        self.compile()
        material = {'visible_materials': ['Clay']}
        selected = lambda: [row['source_refs'] for row in starter_context(self.repo, 'family-a', 'maya', material=material)]
        self.assertEqual(selected(), [[ref(activity)], [ref(clay)]])
        self.repo.erase_source('family-a', clay['id'], clay['revision'])
        self.assertEqual(selected(), [[ref(activity)]])
        self.assertEqual(starter_context(self.repo, 'family-a', 'sam', material={'visible_materials': ['String']}), [])

    def test_correction_deletion_and_withdrawal_remove_historical_inputs(self):
        interest = self.add_source('interest', 'Maya asked about making catapults.', claim='INTEREST_TOPIC')
        self.compile()
        self.assertTrue(starter_context(self.repo, 'family-a', 'maya', 'Catapult'))
        corrected = self.repo.put_source('family-a', external_key='interest', text_value='Maya asked about kites.',
                                         subject_id='maya', kind='PARENT_NOTE', expected_revision=interest['revision'])
        self.assertEqual(starter_context(self.repo, 'family-a', 'maya', 'Catapult'), [])
        self.compile()
        kite = starter_context(self.repo, 'family-a', 'maya', 'Kites')
        self.assertEqual(kite[0]['source_refs'], [ref(corrected)])
        self.repo.erase_source('family-a', corrected['id'], corrected['revision'])
        self.assertEqual(starter_context(self.repo, 'family-a', 'maya'), [])
        self.repo.configure('family-a', False)
        with self.assertRaisesRegex(ContextError, 'CONTEXT_CONSENT_REQUIRED'):
            starter_context(self.repo, 'family-a', 'maya')

    def test_ready_inquiry_disappears_when_its_project_is_complete(self):
        self.repo.begin('family-a', 'origin', 'alex', 'maya', 'Paper bridge')
        self.add_source('inquiry', 'Could I build a paper bridge for my bus?', session='origin', claim='NEXT_INQUIRY')
        self.repo.checkpoint('family-a', 'origin', {}, status='ENDED')
        self.compile()

        records = starter_context(self.repo, 'family-a', 'maya')
        self.assertIn('NEXT_INQUIRY', [row['record_kind'] for row in records])
        projects = InquiryProjects(self.repo, 'family-a')
        candidate = projects.overview('maya')['suggestion']
        project_id = projects.start(dict(child_id='maya', candidate_id=candidate['id'],
                                         goal='Make a paper bridge', finish_when='It holds the bus.'))['id']
        self.repo.begin('family-a', 'work', 'alex', 'maya', 'Paper bridge', project_id=project_id)
        attempt = self.add_source('attempt', 'The bridge sags in the middle.', session='work')
        result = self.add_source('result', 'The bridge holds the bus now.', session='work')
        self.repo.checkpoint('family-a', 'work', {}, status='ENDED')
        self.assertTrue(starter_context(self.repo, 'family-a', 'maya', 'Bridge'))
        projects.record(dict(project_id=project_id, **ref(attempt), kind='ATTEMPT', next_step='Fold both sides.'))
        projects.record(dict(project_id=project_id, **ref(result), kind='RESULT', confirmed=True))
        self.assertEqual(starter_context(self.repo, 'family-a', 'maya', 'Bridge'), [])
