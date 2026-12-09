"""The first questions use parent choices after consent without making a memory claim."""
import importlib.util
from threading import Barrier
import unittest
from unittest.mock import patch

if importlib.util.find_spec('sqlalchemy') is None:
    raise unittest.SkipTest('Optional Family Context dependencies are required.')

from src.family.companion import CompanionPilot
from src.family.repository import ContextError, Repository
from src.family.service import FamilyService
from src.soniox_live import SonioxLiveSpeech


class FamilyOnboardingTests(unittest.TestCase):
    def setUp(self):
        self.repo = Repository('sqlite:///:memory:', initialize=True)
        self.addCleanup(self.repo.close)
        self.family = self.open_family()

    def open_family(self):
        speech = SonioxLiveSpeech(allow_paid_api=False, audio_enabled=True)
        family = FamilyService(self.repo, 'onboarding', family_voice=True, transcribe=speech)
        self.addCleanup(family.close)
        family.companion = CompanionPilot(family, 'onboarding-child')
        return family

    def setup(self, age, interest, **fields):
        return self.family.onboard(dict(context_consent_active=True,
            first_session=dict(age=age, interest=interest), **fields))

    def test_choices_shape_first_recommendations_without_becoming_history(self):
        self.family.set_language({'language':'ko'})
        profile = self.setup(9, 'space')
        self.assertEqual({p['name'] for p in profile['people']}, {'보호자', '아이'})
        self.assertEqual(profile['sources'], [])
        self.assertEqual(profile['claims'], [])
        inbox = self.family.companion.inbox({})
        self.assertEqual(inbox['child_age'], 9)
        choices = inbox['messages'][0]['choices']
        self.assertEqual(len(choices), 3)
        self.assertIn('space', choices[0]['topic_tags'])
        self.assertTrue(choices[0]['id'].endswith('-ko'))
        self.assertTrue(all(choice['source_refs'] == [] for choice in choices))
        duplicate = self.setup(4, 'stories')
        self.assertEqual(duplicate['people'], profile['people'])
        self.assertEqual(self.family.companion.inbox({})['child_age'], 9)
        restarted = self.open_family().companion.inbox({})
        self.assertEqual(restarted['child_age'], 9)
        self.assertTrue(all(row['id'] == 'discover' for row in restarted['feed_rows']))
        self.assertIsNone(self.open_family().companion.first_interest)

    def test_invalid_profile_and_name_rollback_before_consent(self):
        for age, interest, fields in ((True, 'space', {}), (9, 'other', {}), (4, 'space', {'child_name':'x'*101})):
            with self.subTest(age=age, interest=interest):
                with self.assertRaises(ContextError):
                    self.setup(age, interest, **fields)
                self.assertFalse(self.repo.status('onboarding')['consent'])
                self.assertIsNone(self.family.companion.first_interest)
        with self.assertRaises(ContextError):
            self.family.onboard(dict(context_consent_active=False, first_session=dict(age=4, interest='stories')))
        self.assertFalse(self.repo.status('onboarding')['consent'])

    def test_optional_answers_and_child_interest_use_published_choices_independently_of_age(self):
        self.setup(None, '')
        no_answers = self.family.companion.inbox({})
        self.assertTrue(no_answers['feed_rows'])
        self.assertEqual(len(no_answers['messages'][0]['choices']), 3)
        self.family.onboard(dict(context_consent_active=False))
        self.assertIsNone(self.family.companion.first_interest)
        self.setup(4, 'stories')
        young = self.family.companion.inbox({})['messages'][0]['choices']
        self.assertIn('stories', young[0]['topic_tags'])
        self.assertEqual(len(young), 3)
        self.family.set_child_age(dict(child_id='onboarding-child', age=11))
        self.assertEqual(self.family.companion.inbox({})['messages'][0]['choices'], young)

    def test_recording_readiness_overlaps_checks_with_no_session_or_audio(self):
        self.setup(9, 'space')
        together = Barrier(2, timeout=3)

        def audio(language, *, verify):
            self.assertTrue(verify)
            together.wait()
            return {'enabled': True, 'connection_check': {'audio_bytes_sent': 0}}

        def coaching():
            together.wait()
            return {'enabled': True}

        with patch.object(self.family.rehearsal, 'speech_readiness', side_effect=audio), \
                patch.object(self.family, 'coaching_readiness', side_effect=coaching):
            ready = self.family.recording_readiness({'coaching': True})
        self.assertEqual(ready['audio']['connection_check']['audio_bytes_sent'], 0)
        self.assertTrue(ready['coaching']['enabled'])
        self.assertIsNone(self.family.rehearsal.engine)
