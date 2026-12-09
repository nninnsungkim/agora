from copy import deepcopy
from unittest import TestCase

from src.catalog_preparation import PUBLIC_CATALOG_PREPARATION, attach_catalog_preparation
from src.ede.prepared_cards import reusable_material
from src.plan_background import preparation_readings
from src.session_library import prepare_library
from src.session_preparation import SessionPreparation
from src.session_starters import SessionWorkshop


class PreparationFixture:
    def __init__(self, output):
        self.output = output
        self.calls = []

    def request(self, packet, *, task, **options):
        self.calls.append(task)
        return self.output


class CatalogPreparationTests(TestCase):
    def test_reviewed_editions_skip_prepare_calls_and_keep_their_citations(self):
        from src.catalog_preparation import _editions

        workshop = SessionWorkshop()
        for key, row in _editions().items():
            with self.subTest(edition=key):
                old = prepare_library(key)
                new = workshop.prepare({'id':key})
                pack = new['prepared_investigations']
                self.assertEqual(len(pack), 3)
                self.assertEqual(new['plan_preparation']['origin'], PUBLIC_CATALOG_PREPARATION)
                self.assertEqual(new['background_facts'], old['background_facts'])
                allowed = {r['id'] for r in preparation_readings(new, new['language'])}
                cited = {fact['reading_id'] for option in pack for fact in option['fact_questions']}
                self.assertTrue(cited and cited <= allowed)
                on_demand = [{k:v for k,v in option.items() if k != 'answer_units'} for option in row['investigations']]
                provider = PreparationFixture(dict(glossary=[], investigations=on_demand))
                worker = SessionPreparation(provider)
                try:
                    baseline = worker.start(old, binding={'child_id':'first'})
                    worker._records[baseline]['future'].result(timeout=3)
                    self.assertEqual(worker.status(baseline)['status'], 'READY')
                    prepared = worker.start(new, binding={'child_id':'first'})
                    second = worker.start(new, context=[dict(text='Private family words')],
                                          binding={'child_id':'second'})
                    self.assertEqual(worker.status(prepared)['status'], 'READY_AUTHORED')
                    self.assertNotEqual(prepared, second)
                    self.assertEqual(worker.result(prepared), pack)
                    self.assertEqual(worker.result(second), pack)
                    self.assertEqual(provider.calls, ['PRESESSION_PREPARATION'])
                finally:
                    worker.close()

    def test_different_revision_or_listening_edition_cannot_borrow_the_pack(self):
        workshop = SessionWorkshop()
        published = workshop.prepare({'id':'AG053'})
        for brief in (dict(prepare_library('AG053'), catalog_revision=published['catalog_revision'],
                           content_revision='stale'), workshop.prepare({'id':'AG053-listen'}),
                      workshop.prepare({'id':'AG004'})):
            self.assertNotIn('prepared_investigations', attach_catalog_preparation(brief))
        changed = deepcopy(workshop.prepare({'id':'AG053'}))
        changed['prepared_investigations'][0]['compare'] = 'This is a private revision.'
        self.assertNotEqual(changed['prepared_investigations'],
                            workshop.prepare({'id':'AG053'})['prepared_investigations'])

    def test_live_selector_separates_a_matching_spoon_question_from_other_uses_of_cold(self):
        options = SessionWorkshop().prepare({'id':'AG002'})['prepared_investigations']

        def matches(text):
            turn = dict(turn_id='c1', text=text, speaker='CHILD', speaker_id='child',
                        start_ms=0, end_ms=1000, confidence=.98, source='MANUAL_TEXT')
            return [row['id'] for strong, row in reusable_material(options, [turn], []) if strong]

        self.assertEqual(matches('The metal spoon feels colder even though the thermometer is right here.'),
                         [options[0]['id']])
        self.assertEqual(matches('Why does the freezer feel colder by the door?'), [])
        self.assertEqual(matches(options[0]['compare']), [])

    def test_live_worker_issues_catalog_questions_before_first_model_request(self):
        from src.iphone_experiment import Rehearsal
        from tests.test_opening_prepared_material import reasoner_with_opening_fixture

        for key, language in (('AG002', 'en'), ('AG002-ko', 'ko')):
            with self.subTest(language=language):
                reasoner = reasoner_with_opening_fixture()
                app = Rehearsal(reasoner=reasoner)
                try:
                    result = app.begin(True, 'SYNTHETIC_TEXT', '', starter={'id':key}, language=language)
                    app.engine.controls(context_consent_active=True)
                    app.coaching_jobs.pump(0)
                    cards = app.engine.presentation(0)['guidance_stack']
                    self.assertEqual(result['preparation']['status'], 'READY_AUTHORED')
                    self.assertEqual(len(cards), 3)
                    self.assertEqual([r['guidance']['message'] for r in cards], [r['compare'] for r in
                                     result['session_brief']['prepared_investigations']])
                    self.assertTrue(all(row['opening_material'] and not row['guidance']['evidence_turn_ids']
                                        for row in cards))
                    self.assertEqual(reasoner.provider.requests, [])
                finally:
                    if app.coaching_jobs:
                        app.coaching_jobs.close()
                    app.session_preparer.close()

    def test_answer_retires_only_its_card_at_the_confirmed_turn(self):
        from src.iphone_experiment import Rehearsal
        from tests.test_guided_events import event
        from tests.test_opening_prepared_material import reasoner_with_opening_fixture

        reasoner = reasoner_with_opening_fixture()
        app = Rehearsal(reasoner=reasoner)
        self.addCleanup(app.session_preparer.close)
        sid = app.begin(True, 'SYNTHETIC_TEXT', '', starter={'id':'AG053'})['session_id']
        self.addCleanup(app.coaching_jobs.close)
        app.engine.controls(context_consent_active=True)
        app.coaching_jobs.pump(0)
        stack = app.engine.presentation(0)['guidance_stack']
        self.assertEqual(len(stack), 3)

        def speak(key, text, at, kind='TRANSCRIPT_FINAL', revision=1):
            app.engine.push(event(sid, event_id=f'{key}-{kind}', turn_id=key, event_type=kind,
                text=text, source='MANUAL_TEXT', speaker='CHILD', speaker_id='child', role_source='MANUAL_INPUT',
                start_ms=at-400, end_ms=at, received_at_ms=at+45, transcript_version=revision))

        speak('reverse', 'We sit down, then we get a tray.', 500)
        speak('possibly', 'Maybe we get a tray and then sit down.', 1000)
        speak('unanswered', 'We get a tray and then talk.', 1500)
        spoken = 'We get a tray, then the teacher checks our table, and I got to my seat and could start eating.'
        speak('answer', spoken, 2000, kind='TRANSCRIPT_PARTIAL')
        self.assertEqual(len(app.engine.presentation(2045)['guidance_stack']), 3)
        speak('answer', spoken.replace('could start','started'), 2400, revision=2)
        removed = app.engine.state.presentation_events[-1]
        self.assertEqual((removed['action'], removed['reason'], removed['display_id'],
                          removed['at_ms'], removed['evidence_turn_ids']),
                         ('CLEAR','ANSWERED',stack[-1]['display_id'],2445,['answer']))
        self.assertEqual(len(app.engine.presentation(2445)['guidance_stack']), 2)
        self.assertEqual(reasoner.provider.requests, [])
