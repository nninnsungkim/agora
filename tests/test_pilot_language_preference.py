"""Persist the household setting independently of the recording and plan lifetimes."""
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

if find_spec('sqlalchemy') is None:
    raise unittest.SkipTest('Optional Family Context dependencies are required.')

from src.family.repository import ContextError, Repository
from src.family.service import FamilyService
from src.family.assistant import HistoryAssistant


class FamilyLanguageTests(unittest.TestCase):
    def test_history_search_and_answer_follow_family_language_and_keep_source_words(self):
        helper = HistoryAssistant.__new__(HistoryAssistant)
        helper.planner = Mock()
        helper.reader = Mock()
        helper.planner.reason.return_value = dict(query='급식',since=None,until=None)
        with closing(Repository('sqlite:///:memory:',initialize=True)) as repo, closing(FamilyService(repo,'one',assistant=helper)) as family:
            family.onboard(dict(context_consent_active=True))
            note = family.note(dict(kind='PARENT_NOTE', text='급식 줄에서 먼저 온 친구는 누구야?'))
            helper.reader.reason.return_value = dict(answer='급식 순서를 이야기했습니다.',source_ids=[note['id']])
            for language in ('ko','en'):
                family.set_language(dict(language=language))
                result=family.ask(dict(question='급식에 관한 메모'))
                self.assertEqual(helper.planner.reason.call_args.args[0]['language'],language)
                context=helper.reader.reason.call_args.args[0]
                self.assertEqual(context['language'],language)
                self.assertEqual(result['sources'][0]['text'],context['sources'][0]['text'])
                self.assertEqual(result['sources'][0]['text'],note['text'])

    def test_new_household_restart_isolation_and_withdrawal(self):
        with TemporaryDirectory() as folder:
            url = 'sqlite:///' + (Path(folder) / 'pilot.db').as_posix()
            with closing(Repository(url, initialize=True)) as repo, closing(FamilyService(repo, 'one')) as family:
                self.assertEqual(family.library()['language'], 'en')
                with self.assertRaises(ContextError):
                    family.set_language({'language':'fr'})
                with self.assertRaises(ContextError):
                    family.set_language({'language':'ko','family_id':'two'})
                self.assertEqual(family.set_language({'language':'ko'}), {'language':'ko'})
                self.assertFalse(family.library()['consent'])
                self.assertEqual(family.onboard(dict(context_consent_active=True, child_name='서진'))['language'], 'ko')
            with closing(Repository(url)) as repo, closing(FamilyService(repo, 'one')) as family:
                self.assertEqual(family.library()['language'], 'ko')
                self.assertEqual(repo.language('two'), 'en')
                child = next(p['id'] for p in family.library()['people'] if p['kind']=='CHILD')
                started = family.rehearsal.begin_context(dict(child_id=child, adult_script_consent=True))
                self.assertEqual(started['language'], 'ko')
                with self.assertRaises(ContextError):
                    family.set_language({'language':'en'})
                family.rehearsal.control(started['session_id'], 'end')
                self.assertEqual(family.set_language({'language':'en'}), {'language':'en'})
                family.set_language({'language':'ko'})
                family.onboard(dict(context_consent_active=False))
                self.assertEqual(family.library()['language'], 'en')
