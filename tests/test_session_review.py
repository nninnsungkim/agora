"""Finished-session behavior with authored model responses."""
import importlib.util
from threading import Event
import unittest

if importlib.util.find_spec('sqlalchemy') is None:
    raise unittest.SkipTest('Install requirements-family.txt for application storage tests.')

from src.family.repository import Repository
from src.family.service import FamilyService
from src.family.companion import CompanionPilot
from src.family.review_plan import open_follow_up
from tests.test_family_context import authored_event


class ReviewProvider:
    def __init__(self):
        self.requests = []

    def request(self, packet, *, task, **options):
        self.requests.append((task, packet))
        return dict(state_version=packet['state_version'], keep_doing={
            'message': 'You asked what would change their mind. They offered a second explanation.',
            'evidence_turn_ids': ['p1', 'c1'],
        }, try_next_time={
            'message': 'Ask which result each explanation would predict.',
            'evidence_turn_ids': ['c1'],
        }, revisit=None)


class ReviewReasoner:
    mode = 'REVIEW_FIXTURE'

    def __init__(self):
        self.provider = ReviewProvider()

    def reason(self, snapshot):
        from src.ede.contracts import empty_guidance
        return empty_guidance(snapshot)

    contract = 'guidance.v1.1'


class SessionReviewTests(unittest.TestCase):
    def setUp(self):
        self.repo = Repository('sqlite:///:memory:', initialize=True)
        self.addCleanup(self.repo.close)
        self.reasoner = ReviewReasoner()
        self.family = FamilyService(self.repo, 'local', reasoner=self.reasoner)
        self.addCleanup(self.family.close)
        self.family.onboard(dict(context_consent_active=True, parent_name='Parent', child_name='Child'))
        self.app = self.family.rehearsal
        self.sid = self.app.begin_context(dict(adult_script_consent=True, topic='The wet window'))['session_id']

    def add(self, turn_id, text, speaker, start, **overrides):
        event = authored_event(self.sid, turn_id, text, speaker)
        self.app.ingest(self.sid, dict(event, start_ms=start, end_ms=start + 250, **overrides))

    def add_exchange(self):
        self.add('p1', 'What would change your mind?', 'PARENT', 0)
        self.add('c1', 'Maybe water is coming from the room instead.', 'CHILD', 300)

    def test_a_child_moment_requires_a_clear_child_turn(self):
        from src.ede.session_review import generate_review, review_input

        self.add_exchange()
        packet = review_input(self.app.engine.state)
        provider = self.reasoner.provider
        old_request = provider.request

        def answer(snapshot, **options):
            result = old_request(snapshot, **options)
            result['child_moment'] = dict(skill='CRITICAL_THINKING', message='The child offered another explanation.',
                                         evidence_turn_ids=evidence)
            return result

        provider.request = answer
        evidence = ['c1']
        moment = generate_review(provider, packet)['child_moment']
        self.assertEqual(moment['evidence'][0]['text'], 'Maybe water is coming from the room instead.')
        evidence = ['p1']
        sections = generate_review(provider, packet)
        self.assertNotIn('child_moment', sections)
        self.assertIn('keep_doing', sections)

    def prepare_follow_up(self):
        child = self.repo.session(self.family.family_id, self.sid)['child_id']
        self.family.companion = CompanionPilot(self.family, child)
        self.add_exchange()
        self.app.control(self.sid, 'end')
        question = 'Would the window stay dry if we opened it for a while?'
        def review(packet, **options):
            return dict(state_version=packet['state_version'], keep_doing=None, try_next_time=None,
                        revisit=dict(message=question, evidence_turn_ids=['c1']))
        self.reasoner.provider.request = review
        self.app.session_review(self.sid)
        future = self.app.review.get('future')
        if future:
            future.result(timeout=2)
        shown = self.app.session_review(self.sid)
        self.assertTrue(shown['can_plan_follow_up'])
        self.assertNotIn('follow_up_sources', shown)
        request = dict(session_id=self.sid, section='revisit')
        return child, question, request

    def test_follow_up_opens_unsaved_plan_bound_to_original_evidence(self):
        child, question, request = self.prepare_follow_up()
        choice = open_follow_up(self.app, request)['choice']
        self.assertEqual(open_follow_up(self.app, request)['choice'], choice)
        self.assertEqual(choice['opening'], question)
        self.assertEqual(self.family.plans.listing(dict(child_id=child)), {'plans': []})
        plan_request = dict(child_id=child, starter={'id': choice['id']})
        saved = self.family.plans.save(plan_request)['plan']
        self.assertEqual(saved['opening'], question)
        source = self.repo.source(self.family.family_id, saved['source_refs'][0]['source_id'])
        self.assertEqual(source['data']['turn_id'], 'c1')
        self.assertEqual(saved['source_refs'][0]['revision'], source['revision'])
        with self.assertRaises(ValueError):
            open_follow_up(self.app, dict(request, session_id='another-session'))
        self.family.erase(dict(record_id=source['id'], revision=source['revision']))
        self.assertEqual(self.family.plans.listing(dict(child_id=child)), {'plans': []})
        with self.assertRaises(ValueError):
            open_follow_up(self.app, request)

    def test_follow_up_rechecks_source_revision_before_opening(self):
        child, _, request = self.prepare_follow_up()
        original = next(s for s in self.family.library()['sources'] if s['data']['turn_id'] == 'c1')
        # Simulate a second process updating the database while our review stays in memory.
        self.repo.put_source(self.family.family_id, external_key=original['external_key'],
                             text_value='Condensation might come from indoors.', kind='TRANSCRIPT',
                             subject_id=child, session_id=self.sid, data=original['data'],
                             expected_revision=original['revision'])
        with self.assertRaisesRegex(ValueError, 'no longer available'):
            open_follow_up(self.app, request)

    def test_follow_up_rejects_a_different_child_or_withdrawn_consent(self):
        child, _, request = self.prepare_follow_up()
        self.repo.add_person(self.family.family_id, 'CHILD', 'Other child', 'sibling')
        self.family.companion.child_id = 'sibling'
        with self.assertRaises(ValueError):
            open_follow_up(self.app, request)
        self.family.companion.child_id = child
        self.family.onboard(dict(context_consent_active=False))
        with self.assertRaises(ValueError):
            open_follow_up(self.app, request)

    def test_finished_session_uses_full_final_transcript_once_and_shows_original_quotes(self):
        self.add_exchange()
        for number in range(2, 19):
            self.add(f'c{number}', f'An observation about the window, detail {number}.',
                     'CHILD', 1500 + number * 300)
        self.app.ingest(self.sid, authored_event(self.sid, 'pending', 'And maybe',
                                               kind='TRANSCRIPT_PARTIAL'))
        self.assertEqual(self.app.session_review(self.sid)['status'], 'UNAVAILABLE')
        self.assertTrue(self.app.control(self.sid, 'end')['session_review_available'])
        self.assertEqual(self.reasoner.provider.requests, [])
        self.app.session_review(self.sid)
        future = self.app.review.get('future')
        if future:
            future.result(timeout=2)
        first = self.app.session_review(self.sid)
        self.assertEqual(first['status'], 'READY')
        self.assertEqual(self.app.session_review(self.sid), first)
        self.assertEqual(len(self.reasoner.provider.requests), 1)
        task, packet = self.reasoner.provider.requests[0]
        self.assertEqual(task, 'SESSION_REVIEW')
        self.assertEqual([turn['turn_id'] for turn in packet['transcript']],
                         ['p1', *(f'c{number}' for number in range(1, 19))])
        self.assertEqual(first['sections']['keep_doing']['evidence'][1]['text'],
                         'Maybe water is coming from the room instead.')

        record = next(item for item in self.family.library()['sources'] if item['data']['turn_id'] == 'c1')
        self.family.note(dict(record_id=record['id'], revision=record['revision'], text='Corrected words.'))
        self.assertEqual(self.app.session_review(self.sid)['status'], 'UNAVAILABLE')

    def test_withdrawing_consent_discards_an_in_flight_review(self):
        self.add_exchange()
        self.app.control(self.sid, 'end')
        started = Event()
        release = Event()
        self.addCleanup(release.set)
        request = self.reasoner.provider.request

        def delayed(*args, **options):
            started.set()
            release.wait(timeout=5)
            return request(*args, **options)

        self.reasoner.provider.request = delayed
        self.assertEqual(self.app.session_review(self.sid)['status'], 'PENDING')
        self.assertTrue(started.wait(timeout=2))
        future = self.app.review['future']
        self.family.onboard(dict(context_consent_active=False))
        release.set()
        future.result(timeout=2)
        self.assertEqual(self.app.session_review(self.sid)['status'], 'UNAVAILABLE')

    def test_invalid_evidence_never_reaches_parent(self):
        self.add_exchange()
        self.app.control(self.sid, 'end')
        self.reasoner.provider.request = lambda packet, **kwargs: dict(
            state_version=packet['state_version'], keep_doing=None, revisit=None,
            try_next_time=dict(message='Unverifiable model output.', evidence_turn_ids=['missing']))
        response = self.app.session_review(self.sid)
        future = self.app.review.get('future')
        if future:
            with self.assertRaises(ValueError):
                future.result(timeout=2)
            response = self.app.session_review(self.sid)
        self.assertEqual(response['status'], 'FAILED')
        self.assertNotIn('sections', response)

    def test_valid_revisit_survives_unrelated_bad_facilitator_attribution(self):
        from src.ede.session_review import generate_review, review_input
        self.add_exchange()
        packet = review_input(self.app.engine.state)
        self.reasoner.provider.request = lambda *_, **kwargs: dict(
            state_version=packet['state_version'], child_moment=None, try_next_time=None,
            keep_doing=dict(message='Unsupported parent move.', evidence_turn_ids=['c1','p1']),
            revisit=dict(message='What would change if the room were dry?',evidence_turn_ids=['c1']))
        sections = generate_review(self.reasoner.provider,packet)
        self.assertEqual(set(sections),{'revisit'})
        self.assertEqual(sections['revisit']['evidence'][0]['turn_id'],'c1')
