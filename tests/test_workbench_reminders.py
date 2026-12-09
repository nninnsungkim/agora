from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from src.family.repository import ContextError, Repository
from src.family.service import FamilyService
from src.family.workbench import Workbench
from tests.test_workbench_sessions import SourceRunner

CLAIM = {'claim':True,'utc_offset_minutes':-300}


class CountingRunner(SourceRunner):
    def __init__(self):
        self.calls = 0

    def run(self, *args):
        self.calls += 1
        return super().run(*args)


class WorkbenchReminderTests(TestCase):
    def setUp(self):
        self.stack = self.enterContext(ExitStack())
        data = Path(self.stack.enter_context(TemporaryDirectory()))
        self.url = 'sqlite:///' + (data/'family.db').as_posix()
        self.clock = '2026-12-03T20:00:00+00:00'
        self.workbench, self.runner = self.host()
        self.workbench.service.onboard(dict(context_consent_active=True, parent_name='Casey', child_name='Maya', child_id='maya'))
        self.workbench.repo.add_person('family','CHILD','Eli','eli')
        self.grant = self.workbench.open('maya')['grant']
        self.versions = [self.make('Build rain keys'), self.make('Change the note')]
        self.project = self.workbench.request(self.grant,'view',{})['project_id']

    def host(self):
        repo = self.stack.enter_context(closing(Repository(self.url,initialize=True)))
        family = self.stack.enter_context(closing(FamilyService(repo,'family')))
        runner = CountingRunner()
        workbench = self.stack.enter_context(closing(Workbench(family,runner,max_turns=5,reminder_clock=lambda:self.clock)))
        return workbench, runner

    def make(self, text):
        identifier = str(uuid4())
        self.workbench.request(self.grant,'send',dict(text=text,request_id=identifier))
        self.workbench.executor.submit(lambda:None).result(5)
        opened = self.workbench.request(self.grant,'preview/open',{'preview_id':identifier})
        self.workbench.request(self.grant,'preview/event',dict(ticket=opened['ticket'],event='ready'))
        return identifier

    @staticmethod
    def when(hour):
        return dict(due_at=f'2026-12-04T{hour}:00:00.000Z',local_time=f'2026-12-04T{int(hour)-5:02}:00',zone='America/New_York')

    def remind(self, **overrides):
        data = dict(id=str(uuid4()),text='  Try both notes when I get home.  ',preview_ids=self.versions,**self.when('21'))
        data.update(overrides)
        return data, self.workbench.request(self.grant,'reminders/save',data)

    def test_replay_restart_concurrent_delivery_snooze_and_open(self):
        original, receipt = self.remind()
        self.assertEqual(self.workbench.request(self.grant,'reminders/save',original),receipt)
        self.assertIsNone(self.workbench.request(self.grant,'reminders/list',CLAIM)['announcement'])
        self.clock = '2026-12-04T21:00:00+00:00'
        waiting = self.workbench.request(self.grant,'reminders/list',{'claim':False})
        self.assertIsNone(waiting['announcement'])
        self.assertEqual(waiting['items'][0]['text'],original['text'])
        self.assertIsNone(self.workbench.request(self.grant,'reminders/list',dict(CLAIM,utc_offset_minutes=0))['announcement'])
        second, runner = self.host()
        other_grant = second.open('maya')['grant']
        with ThreadPoolExecutor(max_workers=2) as threads:
            claims = [threads.submit(item.request, grant,'reminders/list',CLAIM)
                for item, grant in ((self.workbench,self.grant),(second,other_grant))]
            deliveries = [result['announcement'] for result in (claim.result() for claim in claims) if result['announcement']]
        self.assertEqual(deliveries,[dict(id=receipt['id'],revision=1)])
        first, = deliveries
        second.request(other_grant,'reminders/snooze',dict(first,**self.when('23')))
        with self.assertRaisesRegex(ContextError,'REMINDER_CHANGED'):
            self.workbench.request(self.grant,'reminders/dismiss',first)
        self.assertIsNone(second.request(other_grant,'reminders/list',CLAIM)['announcement'])
        self.clock = '2026-12-04T23:00:00+00:00'
        notice = second.request(other_grant,'reminders/list',CLAIM)['announcement']
        self.assertEqual(notice,dict(first,revision=2))
        self.assertIsNone(self.workbench.request(self.grant,'reminders/list',CLAIM)['announcement'])
        before = second.request(other_grant,'view',{})
        opened = second.request(other_grant,'reminders/open',notice)
        self.assertEqual(opened['view'],before)
        self.assertEqual(opened['preview_ids'],self.versions)
        self.assertEqual(second.request(other_grant,'reminders/list',{})['items'],[])
        self.assertEqual((self.runner.calls,runner.calls),(2,0))

    def test_scoping_off_project_delete_and_withdraw(self):
        first, _ = self.remind()
        second, _ = self.remind(text='Try again tomorrow.')
        payload = {'id':first['id'],'revision':1}
        eli = self.workbench.open('eli')['grant']
        parent = self.workbench.open_gallery()['grant']
        self.assertEqual(self.workbench.request(eli,'reminders/list',CLAIM)['items'],[])
        with self.assertRaisesRegex(ContextError,'REMINDER_CHANGED'):
            self.workbench.request(eli,'reminders/open',payload)
        with self.assertRaises(PermissionError):
            self.workbench.request(parent,'reminders/list',{})
        with self.assertRaisesRegex(ContextError,'WORKBENCH_PROJECT_NOT_FOUND'):
            self.workbench.request(eli,'reminders/off',{'project_id':self.project})
        self.workbench.request(self.grant,'reminders/off',{'project_id':self.project})
        for old in (first,second):
            self.workbench.request(self.grant,'reminders/save',old)
        self.assertEqual(self.workbench.request(self.grant,'reminders/list',{})['items'],[])
        self.remind()
        self.workbench.request(parent,'history/delete',{'project_id':self.project})
        self.assertEqual(self.workbench.request(self.grant,'reminders/list',{})['items'],[])
        newer = self.make('Build a new project')
        self.remind(preview_ids=[newer])
        self.workbench.service.onboard(dict(context_consent_active=False))
        self.workbench.service.onboard(dict(context_consent_active=True,parent_name='Casey',child_name='Maya',child_id='maya'))
        self.assertEqual(self.workbench.request(self.workbench.open('maya')['grant'],'reminders/list',{})['items'],[])

    def test_invalid_time_and_a_failed_edition_do_not_deliver(self):
        with self.assertRaisesRegex(ContextError,'INVALID_REMINDER_TIME'):
            self.remind(due_at='2026-12-04T21:00:00')
        with self.assertRaisesRegex(ContextError,'REMINDER_TIME_PASSED'):
            self.remind(due_at='2026-12-03T19:00:00.000Z',local_time='2026-12-03T14:00')
        self.remind()
        opened = self.workbench.request(self.grant,'preview/open',{'preview_id':self.versions[0]})
        self.workbench.request(self.grant,'preview/event',dict(ticket=opened['ticket'],event='failed'))
        self.clock = '2026-12-05T00:00:00+00:00'
        self.assertEqual(self.workbench.request(self.grant,'reminders/list',CLAIM),dict(items=[],announcement=None))

    def test_check_in_waits_for_interaction_and_declining_survives_restart(self):
        self.assertIsNone(self.workbench.request(self.grant,'view',{})['check_in'])
        opened = self.workbench.request(self.grant,'preview/open',{'preview_id':self.versions[-1]})
        self.workbench.request(self.grant,'preview/event',dict(ticket=opened['ticket'],event='interaction'))
        offer = self.workbench.request(self.grant,'view',{})['check_in']
        self.assertEqual(offer['preview_ids'],self.versions)
        self.assertEqual(self.workbench.request(self.grant,'reminders/list',CLAIM)['items'],[])
        eli = self.workbench.open('eli')['grant']
        with self.assertRaisesRegex(ContextError,'WORKBENCH_PROJECT_NOT_FOUND'):
            self.workbench.request(eli,'reminders/decline-check-in',{'project_id':self.project})
        self.workbench.request(self.grant,'reminders/decline-check-in',{'project_id':self.project})
        second, runner = self.host()
        new_grant = second.open('maya')['grant']
        self.assertIsNone(second.request(new_grant,'view',{})['check_in'])
        self.assertEqual(second.request(new_grant,'reminders/list',CLAIM)['items'],[])
        self.assertEqual(runner.calls,0)
