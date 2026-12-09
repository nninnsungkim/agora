"""Offline feed ranking, provenance and delivery through the family session entry point."""
import importlib.util
import unittest
from datetime import timedelta
from threading import Event
from unittest.mock import Mock, patch

if importlib.util.find_spec('sqlalchemy') is None:
    raise unittest.SkipTest('Optional Family Context dependencies are required.')

from src.ede.context import coaching_context
from src.session_preparation import opening_guide
from src.family.companion import CompanionPilot
from src.family.compiler import prepare_output
from src.family.companion_fixture import MAP_EVIDENCE, PILOT_CHILD, PILOT_FAMILY, seed_companion_fixture
from src.family.inquiry import live_context
from src.family.repository import Repository, ref, stable
from src.family.service import FamilyService
from src.family.session_feed import recent_selections, recommendations, revisited_sources
from src.session_starters import SessionWorkshop
from src.session_starters import continuation_identity
from src.timely_sessions import TimelySessions
from tests.test_timely_sessions import TODAY


STORY = dict(publisher='NASA', url='https://science.nasa.gov/example-planet-map/',
             title='Space telescope maps a planet in reflected light', published_on=TODAY.isoformat(), summary='')


class SessionFeedTests(unittest.TestCase):
    def setUp(self):
        self.day = TODAY
        self.release = Event()
        def public_feed():
            if not self.release.wait(5):
                raise OSError('Test feed timed out.')
            return [STORY]
        self.fetch = Mock(side_effect=public_feed)
        self.desk = TimelySessions(fetch=self.fetch, today=lambda: self.day)
        self.addCleanup(self.desk.close)
        self.addCleanup(self.release.set)
        self.repo = Repository('sqlite:///:memory:', initialize=True)
        self.addCleanup(self.repo.close)
        self.service = FamilyService(self.repo, PILOT_FAMILY, timely_sessions=self.desk)
        self.addCleanup(self.service.close)
        seed_companion_fixture(self.service)
        self.app = self.service.rehearsal
        self.pilot = self.service.companion = CompanionPilot(self.service, PILOT_CHILD)

    def refresh(self):
        self.pilot.inbox({})
        self.release.set()
        self.desk.pending.result(timeout=3)
        return self.pilot.inbox({})

    def test_first_recommendations_are_playable_with_no_family_history(self):
        works = []
        for language in ('en','ko'):
            with self.subTest(language=language):
                workshop = SessionWorkshop(timely_sessions=self.desk)
                feed = recommendations(workshop, 'new-child', [], [], language=language)
                offered = feed['items']
                works.append([item['catalog_id'] for item in offered])
                self.assertEqual(len(offered), 3)
                self.assertEqual(len({choice['genre'] for choice in offered}), 3)
                self.assertEqual([r['id'] for r in feed['rows']], ['discover'])
                for choice in offered:
                    self.assertEqual(choice['source_refs'], [])
                    brief = workshop.prepare({'id':choice['id']}, child_id='new-child')
                    self.assertEqual(opening_guide(brief)['opening'], choice['opening'])
                    self.assertTrue(brief['session_guide']['wrap_up'])
                    self.assertEqual(brief['inquiry_route_source'], 'PLANNED')
                    self.assertEqual({route['kind'] for route in brief['inquiry_routes']}, {'QUESTION','ACTION'})
                after = recommendations(SessionWorkshop(), 'new-child', [], works[-1][:1], language=language)
                self.assertNotIn(works[-1][0], [choice['catalog_id'] for choice in after['items']])
        self.assertEqual(*works)
        self.fetch.assert_not_called()

    def test_news_refresh_preserves_the_parents_explicit_revision(self):
        warm = self.pilot.inbox({})
        self.assertEqual(warm['timely_status'], 'REFRESHING')
        reply = self.pilot.reply(dict(text='Could a dog smell where we should turn?', request_id='custom-idea'))
        chosen = reply['messages'][-1]
        before = self.service.recommend_starters(PILOT_CHILD)['items']
        self.release.set()
        self.desk.pending.result(timeout=3)
        result = self.pilot.inbox({})
        self.assertIn(result['timely_status'], ('READY','EMPTY'))
        self.assertEqual(chosen, result['messages'][-1])
        after = self.service.recommend_starters(PILOT_CHILD)
        self.assertEqual([it['catalog_id'] for it in before], [it['catalog_id'] for it in after['items']])
        self.assertFalse(any(it['id'].startswith('NT_') for row in after['rows'] for it in row['items']))
        self.fetch.assert_called_once_with()

    def test_evidence_scoped_public_choice_reaches_preparation_coach_and_correction(self):
        feed = self.service.recommend_starters(PILOT_CHILD)
        choice = next(row for section in feed['rows'] if section['id']=='topic' for row in section['items'])
        self.assertTrue(choice['source_refs'])
        selection = {'id': choice['id']}
        brief = self.app.prepare_starter(selection, child_id=PILOT_CHILD)
        self.assertEqual(brief['feed_starter_id'], choice['catalog_id'])
        self.assertEqual(brief['content_revision'], choice['content_revision'])
        self.assertTrue(brief['session_guide']['wrap_up'])
        preparation = self.app.preparation_inputs(brief, child_id=PILOT_CHILD)
        self.assertTrue(preparation['is_current']())
        self.assertTrue(any(ref in choice['source_refs'] for r in preparation['context'] for ref in r['source_refs']))
        self.repo.add_person(PILOT_FAMILY, 'CHILD', 'Sibling', 'sibling')
        with self.assertRaisesRegex(ValueError, 'has changed'):
            self.app.prepare_starter(selection, child_id='sibling')
        self.app.begin_context(dict(adult_script_consent=True, input_kind='SYNTHETIC_TEXT',
                                    child_id=PILOT_CHILD, starter=selection))
        packet = coaching_context(self.app.engine.state.snapshot(0))
        self.assertEqual(packet['session_brief']['opening'], choice['opening'])
        self.assertTrue(any(item['text'] == MAP_EVIDENCE for item in packet['historical_evidence']))
        self.assertEqual(packet['session_evidence'], [])
        narrow = live_context(self.repo, PILOT_FAMILY, self.app.context_session, None,
                              preferred_source_refs=choice['source_refs'])
        self.assertIn(MAP_EVIDENCE, [r['text'] for r in narrow['records']])
        sid = self.app.engine.state.session_id
        self.app.forget()
        self.app.session_starters.clear()
        self.app.restore(sid)
        restored = coaching_context(self.app.engine.state.snapshot(0))
        self.assertEqual(restored['session_brief']['feed_starter_id'], brief['feed_starter_id'])
        evidence = choice['source_refs'][0]
        self.service.note(dict(record_id=evidence['source_id'], revision=evidence['revision'],
                               text='The earlier account was mistaken.'))
        self.assertIsNone(self.pilot.current_choice(choice['id']))
        self.assertIsNone(self.app.engine.state.session_brief)
        newer = self.service.recommend_starters(PILOT_CHILD)
        self.assertFalse(any(evidence in c['source_refs'] for row in newer['rows'] for c in row['items']))

    def test_selected_personalized_plan_opens_its_exact_displayed_question(self):
        choices = self.service.recommend_starters(PILOT_CHILD)['rows']
        puzzle = next(section for section in choices if section['id']=='topic')['items'][1]
        selection = {'id': puzzle['id']}
        brief = self.app.prepare_starter(selection, child_id=PILOT_CHILD)
        self.assertEqual(brief['feed_starter_id'], puzzle['catalog_id'])
        self.assertEqual(brief['opening'], puzzle['opening'])
        preparation = self.app.preparation_inputs(brief, child_id=PILOT_CHILD)
        self.assertTrue(preparation['is_current']())
        started = self.app.begin_context(dict(adult_script_consent=True, input_kind='SYNTHETIC_TEXT',
                                              child_id=PILOT_CHILD, starter=selection))
        self.assertEqual(started['session_brief']['opening'], puzzle['opening'])
        evidence = puzzle['source_refs'][0]
        self.service.note(dict(record_id=evidence['source_id'], revision=evidence['revision'], text='I meant the bus.'))
        self.assertFalse(preparation['is_current']())
        self.assertIsNone(self.app.engine.state.session_brief)

    def test_only_an_actual_start_affects_recent_choices_and_expires_the_news_offer(self):
        # English-only time-limited selections remain available from the
        # separate news service. Its selector still expires after a week.
        desk = self.desk
        desk.recommend(set())
        self.release.set()
        desk.pending.result(timeout=3)
        choice = desk.recommend(set())['timely'][0]
        self.assertEqual(choice['source']['url'], STORY['url'])
        self.assertEqual(recent_selections(self.repo, PILOT_FAMILY, PILOT_CHILD), [])
        self.app.begin_context(dict(adult_script_consent=True, input_kind='SYNTHETIC_TEXT',
                                    child_id=PILOT_CHILD, starter={'id': choice['id']}))
        self.assertIn(choice['id'], recent_selections(self.repo, PILOT_FAMILY, PILOT_CHILD))
        self.day += timedelta(days=7)
        with self.assertRaisesRegex(ValueError, 'no longer available'):
            self.app.prepare_starter({'id': choice['id']}, child_id=PILOT_CHILD)

    def test_an_activity_interest_changes_the_format_beyond_topic_matching(self):
        workshop = SessionWorkshop()
        topic = dict(text='Dinosaurs', record_kind='INTEREST_TOPIC', source_refs=[dict(source_id='topic', revision=1)])
        activity = dict(text='Testing and measuring', record_kind='INTEREST_ACTIVITY',
                        source_refs=[dict(source_id='activity', revision=1)])
        before = recommendations(workshop, 'child', [topic], [])
        after = recommendations(workshop, 'child', [topic, activity], [])
        self.assertIn('animals', before['items'][0]['topic_tags'])
        self.assertIn('animals', after['items'][0]['topic_tags'])
        self.assertIn('experiment', after['items'][0]['activity_tags'])
        self.assertFalse(any(r['id']=='activity' for r in before['rows']))
        activity_row, = [r for r in after['rows'] if r['id']=='activity']
        self.assertTrue(any('animals' not in c['topic_tags'] for c in activity_row['items']))
        for card in activity_row['items']:
            self.assertIn('experiment', card['activity_tags'])
            self.assertEqual(card['feed_lane'], 'adjacent')
            self.assertEqual(card['source_refs'], activity['source_refs'])

    def test_only_child_led_activity_is_offered_and_start_reuses_its_evidence(self):
        service = FamilyService(self.repo, 'continuation-family')
        self.addCleanup(service.close)
        service.onboard(dict(context_consent_active=True, child_name='Ari', child_id='ari'))
        parent = stable('continuation-family', 'owner')
        wording = 'Leave the flashlight here. I want to check the shadow again tomorrow.'
        invitation = 'Compare the shadow before school and when you get home.'
        for kind in ('NEXT_INQUIRY', 'CHILD_LED_INQUIRY'):
            self.repo.begin(service.family_id, kind, parent, 'ari', 'Moving shadows')
            turn = self.repo.put_source(service.family_id, external_key=kind, kind='TRANSCRIPT',
                subject_id='ari', session_id=kind, text_value=(wording if kind=='CHILD_LED_INQUIRY'
                    else 'The shadow moved across the mat. Can we do something else?'),
                data=dict(speaker='CHILD', transcript_status='FINAL', input_kind='SYNTHETIC_TEXT'))
            self.repo.checkpoint(service.family_id, kind, {}, status='ENDED')
            job = self.repo.claim_job(service.family_id)
            article = dict(subject_id='ari', entity_id=None, kind=kind, text=invitation, basis='INFERRED',
                           source_refs=[ref(turn)], valid_from=None, valid_to=None)
            output = prepare_output(dict(claims=[article], entities=[], links=[], supersedes=[]),
                                    self.repo.job_input(job), f'{service.family_id}:{job["scope"]}')
            self.repo.publish(job, output, 'AUTHORED_FIXTURE')
            picks = [item for item in service.recommend_starters('ari')['items'] if item['kind']=='continuation']
            if kind=='NEXT_INQUIRY':
                self.assertEqual(picks, [])
        choice, = picks
        self.assertEqual(choice['opening'], invitation)
        self.assertEqual(choice['source_refs'], [ref(turn)])
        started = service.rehearsal.begin_context(dict(adult_script_consent=True,
            input_kind='SYNTHETIC_TEXT', child_id='ari', starter={'id':choice['id']}))
        state = service.rehearsal.engine.state
        self.assertIn(turn['id'], {source['id'] for source in state.historical_evidence})
        self.assertTrue(any(link['from_id']==started['session_id'] and link['to_id']==turn['id']
                            and link['relation']=='CONTINUES' for link in service.library()['links']))
        self.assertNotIn(choice['id'], {item['id'] for item in service.recommend_starters('ari')['items']})
        self.assertIn(choice['catalog_id'], recent_selections(self.repo,service.family_id,'ari'))
        from src.family.starter_context import starter_context
        korean = recommendations(SessionWorkshop(),'ari',
            starter_context(self.repo,service.family_id,'ari',for_feed=True),
            recent_selections(self.repo,service.family_id,'ari'),language='ko')
        self.assertNotIn('continue',[r['id'] for r in korean['rows']])
        service.rehearsal.forget()
        service.rehearsal.session_starters.clear()
        service.rehearsal.restore(started['session_id'])
        state = service.rehearsal.engine.state
        self.assertIn(turn['id'], {source['id'] for source in state.historical_evidence})
        service.note(dict(record_id=turn['id'], revision=1, text='I am done comparing shadows.'))
        self.assertIsNone(state.session_brief)
        self.assertNotIn(wording, [source['text'] for source in state.historical_evidence])

    def test_an_explicit_later_return_is_scoped_to_child_and_current_source(self):
        context = self.service._starter_context(PILOT_CHILD)
        library = self.service.library()
        source = next(row for row in library['sources'] if row['text'] == MAP_EVIDENCE)
        parent = next(person['id'] for person in library['people'] if person['kind'] == 'PARENT')
        def revisits(child):
            return revisited_sources(self.repo, PILOT_FAMILY, child, context)
        with patch('src.family.repository.now', return_value=source['occurred_at']):
            self.repo.begin(PILOT_FAMILY, 'same-day', parent, PILOT_CHILD, 'Pick up the map', source['id'])
        self.assertFalse(revisits(PILOT_CHILD))
        self.repo.begin(PILOT_FAMILY, 'later', parent, PILOT_CHILD, 'Pick up the map', source['id'])
        self.assertEqual(revisits(PILOT_CHILD), {source['id']})
        self.repo.add_person(PILOT_FAMILY, 'CHILD', 'Sibling', 'sibling')
        self.assertFalse(revisits('sibling'))
        self.service.erase(dict(record_id=source['id'], revision=source['revision']))
        self.assertFalse(revisits(PILOT_CHILD))

    def test_started_legacy_return_with_no_catalog_key_keeps_its_identity_across_languages(self):
        source = next(s for s in self.service.library()['sources'] if s['text'] == MAP_EVIDENCE)
        parent = next(p['id'] for p in self.service.library()['people'] if p['kind'] == 'PARENT')
        self.repo.begin(PILOT_FAMILY,'older-return',parent,PILOT_CHILD,'Maps',source['id'])
        self.repo.checkpoint(PILOT_FAMILY,'older-return',
            {'session_brief':{'origin':'FAMILY_CONTINUATION','starter_id':'SI_'+'1'*24}}, status='ENDED')
        selected = recent_selections(self.repo,PILOT_FAMILY,PILOT_CHILD)
        self.assertIn(continuation_identity(PILOT_CHILD,[ref(source)]),selected)
        self.service.set_language({'language':'ko'})
        self.assertNotIn('continue',[r['id'] for r in self.service.recommend_starters(PILOT_CHILD)['rows']])
