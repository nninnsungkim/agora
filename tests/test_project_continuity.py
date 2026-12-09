"""Project handoff and choice contracts without sending family data to a model."""
import importlib.util
from unittest import SkipTest, TestCase
from unittest.mock import Mock

if importlib.util.find_spec('sqlalchemy') is None:
    raise SkipTest('Optional Family Context dependencies are required.')

from src.family.repository import ContextError, Repository
from src.companion_recording import CompanionRecording
from src.ede.context import coaching_context
from src.family.inquiry import project_markdown_lines
from src.family.models import project_notes
from src.family.project_directions import project_packet
from src.family.service import FamilyService
from tests.test_companion_recording import ReadySpeech
from tests.test_family_context import authored_event


class ProjectContinuityTests(TestCase):
    def setUp(self):
        self.repo = Repository('sqlite:///:memory:', initialize=True)
        self.addCleanup(self.repo.close)
        self.app = FamilyService(self.repo, 'family-example')
        self.addCleanup(self.app.close)
        self.app.onboard(dict(context_consent_active=True, parent_name='Lee', child_name='Parker', child_id='parker'))
        self.projects = self.app.projects

    def test_live_handoff_uses_child_revision_and_leaves_session_running(self):
        engine = self.app.rehearsal
        session = engine.begin_context(dict(input_kind='SYNTHETIC_TEXT', adult_script_consent=True))['session_id']
        engine.ingest(session, authored_event(session, 'parent', 'Which part did you like?', speaker='PARENT'))
        engine.ingest(session, authored_event(session, 'child', 'I want to see if the cups make different sounds.'))
        request = dict(session_id=session, goal='Compare sounds from two cups', finish_when='Make two distinct sounds')
        pending, = self.projects.conversation_ideas(request)['turns']
        receipt = dict(request, source_id=pending['source_id'], revision=pending['revision'])
        self.app.note(dict(record_id=pending['source_id'], revision=pending['revision'], text='I want to compare three cups.'))
        with self.assertRaisesRegex(ContextError, 'PROJECT_IDEA_CHANGED'):
            self.projects.start_from_conversation(receipt)
        corrected, = self.projects.conversation_ideas(request)['turns']
        saved_request = dict(receipt, revision=corrected['revision'])
        project = self.projects.start_from_conversation(saved_request)
        self.assertEqual(project, self.projects.start_from_conversation(saved_request))
        self.assertEqual(project['origin_evidence'][0]['text'], 'I want to compare three cups.')
        self.assertEqual(engine.phase, 'live')
        self.assertEqual(self.repo.session(self.app.family_id, session)['project_id'], project['id'])
        self.app.erase(dict(record_id=corrected['source_id'], revision=corrected['revision']))
        self.assertEqual(self.projects.overview(project['child_id'])['projects'][0]['origin_evidence'], [])

    def test_project_recording_handoff_checks_the_child_and_current_attempt(self):
        app = FamilyService(self.repo, self.app.family_id, family_voice=True, transcribe=ReadySpeech())
        self.addCleanup(app.close)
        child = 'parker'
        sibling = self.repo.add_person(app.family_id, 'CHILD', 'Jordan', 'jordan')
        project = app.projects.start(dict(child_id=child, request_id='project', goal='Make a fair game',
                                          finish_when='Both players can still win.'))
        project_id = project['id']
        args = dict(child_id=child, project_id=project_id)
        bridge = CompanionRecording(app.rehearsal, app.rehearsal)
        with self.assertRaisesRegex(ValueError, 'PROJECT_NOT_RESUMABLE'):
            bridge.prepare(dict(args, child_id=sibling['id']))
        preview = bridge.prepare(args)
        request = dict(starter={'id':preview['starter_id']}, input_kind='ADULT_AUDIO', adult_script_consent=True)
        updated = app.projects.add_note(dict(project_id=project_id, kind='ATTEMPT', request_id='first-try',
            text='The leader stayed ahead.', next_step='Test a shortcut.'))
        with self.assertRaisesRegex(ValueError, 'changed'):
            bridge.start(request)
        preview = bridge.prepare(args)
        request['starter']['id'] = preview['starter_id']
        with self.assertRaisesRegex(ValueError, 'agrees'):
            bridge.start(dict(request, adult_script_consent=False))
        started = bridge.start(request)
        state = app.rehearsal.engine.state
        self.assertEqual(self.repo.session(app.family_id, started['session_id'])['project_id'], project_id)
        packet = coaching_context(state.snapshot(0))
        self.assertEqual(packet['project_context']['last_attempt']['text'], updated['steps'][0]['evidence']['text'])
        self.assertFalse(packet['session_evidence'])
        self.assertNotIn('project_context', coaching_context(dict(state.snapshot(0), discussion_boundary={'turn_id':'pivot'})))
        app.rehearsal.engine.controls(context_consent_active=False)
        self.assertNotIn('project_context', coaching_context(state.snapshot(0)))

    def test_suggestions_use_feedback_and_only_the_selected_choice_is_saved(self):
        child = next(person['id'] for person in self.app.library()['people'] if person['kind'] == 'CHILD')
        project = self.projects.start(dict(child_id=child, request_id='create', goal='Make two sounds', finish_when='Hear both'))
        data = dict(project_id=project['id'])
        attempt, = self.projects.add_note(dict(data, kind='ATTEMPT', request_id='one',
            text='The two paper cups sounded alike.'))['steps']
        self.projects.add_note(dict(data, kind='FEEDBACK', request_id='first-comment',
            reviewed_step_id=attempt['id'], text='Tap the same place on each cup.'))

        def respond(packet, **_):
            latest = packet['attempts'][-1]
            return dict(options=[dict(title='Move the tap', action='Tap the rim and then the base.',
                question='Does where you tap change the sound?', evidence_ids=[latest['id']]),
                dict(title='Hold the tap steady', action='Tap the same spot on each cup.',
                question='What changes when you tap the same spot?', evidence_ids=[latest['parent_feedback'][-1]['id']])])

        self.projects.provider = Mock()
        self.projects.provider.request.side_effect = respond
        initial = self.projects.directions(data)['options']
        self.assertEqual(initial, self.projects.directions(data)['options'])
        self.projects.provider.request.assert_called_once()
        self.assertIsNone(self.projects.overview(child)['projects'][0]['next_step'])
        self.projects.add_note(dict(data, kind='FEEDBACK', request_id='next-comment',
            reviewed_step_id=attempt['id'], text='Keep cups on the same table.'))
        with self.assertRaisesRegex(ContextError, 'PROJECT_DIRECTION_CHANGED'):
            self.projects.choose_direction(dict(data, option_id=initial[0]['id']))
        fresh = self.projects.directions(data)['options']
        self.assertEqual(self.projects.provider.request.call_args.args[0]['attempts'][0]['parent_feedback'][-1]['text'],
                         'Keep cups on the same table.')
        try_one = dict(data, option_id=fresh[0]['id'])
        selected = self.projects.choose_direction(try_one)
        self.assertEqual(self.projects.choose_direction(try_one), selected)
        self.assertEqual(selected['next_step'], fresh[0]['action'])
        self.assertEqual(len(selected['steps']), 1)
        self.app.onboard(dict(context_consent_active=False))
        with self.assertRaisesRegex(ContextError, 'CONTEXT_CONSENT_REQUIRED'):
            self.projects.choose_direction(try_one)

    def test_retired_reaction_notes_are_read_only_project_history(self):
        project = self.projects.start(dict(child_id='parker', request_id='project', goal='Make a game',
                                           finish_when='Someone can start without help'))
        step, = self.projects.add_note(dict(project_id=project['id'], kind='ATTEMPT', request_id='v1',
                                           text='Drew a first board on paper.'))['steps']
        legacy = dict(id='former-observation', family_id=self.app.family_id, project_id=project['id'],
                      reviewed_step_id=step['id'], kind='OBSERVATION', text='A player needed a hint.',
                      recorded_at='2026-11-26T10:00:00+00:00', milestone_met=False)
        with self.repo.transaction(write=True) as connection:
            connection.execute(project_notes.insert().values(**legacy))
        reopened, = self.projects.overview('parker')['projects']
        note, = reopened['steps'][0]['observations']
        self.assertEqual(note['text'], legacy['text'])
        self.assertIn(legacy['text'], '\n'.join(project_markdown_lines(reopened, lambda _: '')))
        packet = project_packet(reopened, 'en')
        self.assertNotIn('latest_observation', packet)
        self.assertEqual(packet['attempts'][0]['parent_feedback'], [])
        with self.assertRaisesRegex(ContextError, 'INVALID_PROJECT_STEP'):
            self.projects.add_note(dict(legacy, request_id='new'))
