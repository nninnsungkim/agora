"""Project admission, work evidence, and completion under simulated dates."""
import importlib.util
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import SkipTest, TestCase
from unittest.mock import patch

if importlib.util.find_spec('sqlalchemy') is None:
    raise SkipTest('Optional Family Context dependencies are required.')

from src.family.inquiry import InquiryProjects
from src.family.project_artifacts import attachment
from src.family.repository import ContextError, Repository
from src.family.service import FamilyService


class ProjectChallengesTests(TestCase):
    def setUp(self):
        self.repo = Repository('sqlite:///:memory:', initialize=True)
        self.addCleanup(self.repo.close)
        self.app = FamilyService(self.repo, 'challenge-family')
        self.addCleanup(self.app.close)
        self.app.onboard(dict(context_consent_active=True, parent_name='Pat', child_name='Sam', child_id='sam'))
        self.projects = self.app.projects
        self.child = dict(child_id='sam')

    def invitation(self, day):
        with patch('src.family.inquiry.now', return_value=f'2026-11-{day:02}T17:00:00+00:00'):
            return self.projects.invitation(self.child)

    def start(self, name):
        return self.projects.start(dict(self.child, request_id=name, goal=name, finish_when='Show a result.'))

    def note(self, project, kind, **fields):
        return self.projects.add_note(dict(project_id=project['id'], kind=kind, request_id=kind, **fields))

    def test_expiry_and_dismissal_never_rotate_the_catalog_by_time_alone(self):
        first = self.invitation(1)['offer']
        self.assertEqual(first['kind'], 'MAKE')
        self.assertEqual(self.invitation(2)['offer'], first)
        self.assertIsNone(self.invitation(5)['offer'])
        self.assertIsNone(self.invitation(14)['offer'])
        with patch('src.family.inquiry.now', return_value='2026-11-14T17:00:00+00:00'):
            with self.assertRaisesRegex(ContextError, 'PROJECT_OFFER_EXPIRED'):
                self.projects.start(dict(self.child, offer_id=first['id']))
        self.assertIsNone(self.invitation(29)['offer'])
        self.projects.dismiss_offer(dict(offer_id=first['id']))
        self.assertIsNone(self.invitation(29)['offer'])

    def test_recorded_practice_changes_the_next_offer_without_waiting_fourteen_days(self):
        first = self.invitation(1)['offer']
        with patch('src.family.inquiry.now', return_value='2026-11-01T18:00:00+00:00'):
            project = self.projects.start(dict(self.child, offer_id=first['id']))
            milestone = self.note(project, 'MILESTONE', text='Revise a clue after a test.', focus='CREATIVITY')['milestones'][0]
            self.note(project, 'ATTEMPT', text='Sam replaced the hint with a drawing.',
                      milestone_id=milestone['id'], milestone_met=True)
        self.assertIsNone(self.invitation(2)['offer'])
        with patch('src.family.inquiry.now', return_value='2026-11-02T16:00:00+00:00'):
            result = self.note(project, 'RESULT', text='A first-time player understood the new drawing.', confirmed=True)
        second = self.invitation(2)['offer']
        self.assertEqual(second['kind'], 'STORY')
        self.assertEqual(self.invitation(3)['offer'], second)
        self.projects.remove_step(dict(project_id=project['id'], step_id=result['steps'][-1]['id']))
        self.assertIsNone(self.invitation(3)['offer'])
        with patch('src.family.inquiry.now', return_value='2026-11-03T16:00:00+00:00'):
            self.note(project, 'PAUSE')
        with patch('src.family.inquiry.now', return_value='2026-11-03T18:00:00+00:00'):
            with self.assertRaisesRegex(ContextError, 'PROJECT_OFFER_EXPIRED'):
                self.projects.start(dict(self.child, offer_id=second['id']))
        self.projects.dismiss_offer(dict(offer_id=second['id']))
        self.assertIsNone(self.invitation(22)['offer'])

    def test_one_active_even_when_threads_start_or_an_older_result_is_removed(self):
        def try_start(name):
            try:
                return self.start(name)
            except ContextError as error:
                return str(error)

        with ThreadPoolExecutor(max_workers=2) as executor:
            first, second = list(executor.map(try_start, ('First', 'Second')))
        active, = [entry for entry in (first, second) if isinstance(entry, dict)]
        self.assertIn('PROJECT_ALREADY_ACTIVE', (first, second))
        self.assertEqual(self.invitation(1)['active']['id'], active['id'])
        self.note(active, 'ATTEMPT', text='First try happened.')
        done = self.note(active, 'RESULT', text='We checked the result.', confirmed=True)
        newer = self.start('Another project')
        reopened = self.projects.remove_step(dict(project_id=active['id'], step_id=done['steps'][-1]['id']))
        self.assertEqual(reopened['status'], 'PAUSED')
        with self.assertRaisesRegex(ContextError, 'PROJECT_ALREADY_ACTIVE'):
            self.note(active, 'RESUME')
        self.assertEqual(self.note(newer, 'PAUSE')['status'], 'PAUSED')
        self.assertEqual(self.note(active, 'RESUME')['status'], 'ACTIVE')
        self.assertEqual(self.invitation(2)['active']['id'], active['id'])

    def test_attachment_remains_private_and_is_erased_with_its_version(self):
        data = dict(filename='draft.md', base64=b64encode(b'# Draft\nA clue.').decode('ascii'))
        with self.assertRaisesRegex(ContextError, 'INVALID_PROJECT_ARTIFACT'):
            attachment(dict(data, filename='../draft.md'))
        with self.assertRaisesRegex(ContextError, 'INVALID_PROJECT_ARTIFACT'):
            attachment(dict(data, filename='draft.png'))
        project = self.start('Write a story')
        attempt = self.note(project, 'ATTEMPT', text='First draft', artifact=data)
        step, = attempt['steps']
        self.assertNotIn('base64', step['artifact'])
        with self.repo.transaction() as connection:
            _, packet = self.projects._direction_packet(connection, project['id'], 'en')
        self.assertNotIn('attached_text_excerpt_or_diff', packet['attempts'][0])
        self.assertEqual(packet['attempts'][0]['work_sample'], dict(kind='TEXT', file_changed_since_prior=None))
        packet = dict(project_id=project['id'], step_id=step['id'])
        self.assertEqual(self.projects.artifact(packet)['base64'], data['base64'])
        other = FamilyService(self.repo, 'other-family')
        self.addCleanup(other.close)
        other.onboard(dict(context_consent_active=True))
        with self.assertRaisesRegex(ContextError, 'PROJECT_ARTIFACT_NOT_FOUND'):
            other.projects.artifact(packet)
        self.projects.remove_step(packet)
        with self.assertRaisesRegex(ContextError, 'PROJECT_ARTIFACT_NOT_FOUND'):
            self.projects.artifact(packet)

    def test_independent_sqlite_connections_serialize_project_admission(self):
        with TemporaryDirectory() as temp:
            url = 'sqlite:///'+(Path(temp)/'shared.db').as_posix()
            first = Repository(url, initialize=True)
            second = Repository(url)
            family = FamilyService(first, 'shared-family')
            try:
                family.onboard(dict(context_consent_active=True, child_name='Sam', child_id='sam'))
                ready = Barrier(2)

                def start(repo):
                    ready.wait(timeout=5)
                    try:
                        return InquiryProjects(repo, 'shared-family').start(dict(self.child,
                            request_id=str(repo), goal='Make a game', finish_when='Play one round.'))['status']
                    except ContextError as error:
                        return str(error)

                with ThreadPoolExecutor(max_workers=2) as executor:
                    self.assertCountEqual(executor.map(start, (first, second)), ['ACTIVE', 'PROJECT_ALREADY_ACTIVE'])
            finally:
                family.close()
                first.close()
                second.close()
