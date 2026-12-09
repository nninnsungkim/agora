"""Korean pilot content and provider contracts, exercised with authored replies only."""
from copy import deepcopy
from importlib.util import find_spec
import unittest

if find_spec('sqlalchemy') is None:
    raise unittest.SkipTest('Optional Family Context dependencies are required.')

from src.everyday_starters import everyday_catalog, prepare_everyday
from src.family.session_feed import recommendations
from src.session_preparation import SessionPreparation, opening_guide
from src.session_starters import SessionWorkshop
from tests.test_session_starters import Provider


class KoreanSessionContentTests(unittest.TestCase):
    def test_three_ready_plans_are_korean_ranked_and_source_bound(self):
        workshop = SessionWorkshop()
        refs = [dict(source_id='june-observation', revision=2)]
        context = [dict(text='요즘 우주선을 자주 그려요.', record_kind='INTEREST_TOPIC', source_refs=refs)]
        feed = recommendations(workshop, 'june', context, (), language='ko')
        self.assertEqual(len({item['id'] for item in feed['items']}), 3)
        self.assertIn('space', feed['items'][0]['topic_tags'])
        self.assertEqual(feed['items'][0]['source_refs'], refs)
        for item in feed['items']:
            brief = workshop.prepare({'id': item['id']}, child_id='june', sources_current=lambda current: current == refs)
            self.assertEqual(brief['language'], 'ko')
            self.assertEqual(brief['opening'], item['opening'])
            for text in (item['session_type'], brief['educational_opportunity'], brief['session_guide']['wrap_up']):
                self.assertRegex(text, '[가-힣]')
        with self.assertRaises(ValueError):
            workshop.prepare({'id': feed['items'][0]['id']}, child_id='june', sources_current=lambda _: False)
        english = recommendations(workshop, 'june', [], ())
        self.assertNotRegex(str([r['title'] for r in english['items']]), '[가-힣]')
        for item in everyday_catalog('ko'):
            self.assertEqual(prepare_everyday(item['id'])['language'], 'ko')

    def test_continuation_retains_original_evidence_in_a_different_language(self):
        workshop = SessionWorkshop()
        record = dict(text='Does the same map work from the other side?', record_kind='CHILD_LED_INQUIRY',
                      child_anchor='Can we try the map from the other side tomorrow?',
                      source_refs=[dict(source_id='original-question', revision=3)])
        item = recommendations(workshop, 'june', [record], (), language='ko')['items'][0]
        self.assertRegex(item['opening'], '[가-힣]')
        original = workshop.prepare({'id': item['id']}, child_id='june', sources_current=lambda _: True)
        self.assertEqual(original['parent_brief'], record['text'])
        self.assertEqual(item['source_refs'], record['source_refs'])

    def test_exact_topic_targeted_revision_and_provider_language(self):
        provider = Provider()
        workshop = SessionWorkshop(provider)
        exact = workshop.use_topic({'prompt': '멀리서 온 소리'}, child_id='june', language='ko')['brief']
        self.assertEqual(opening_guide(exact)['opening'], '여기서 뭐가 제일 궁금해?')
        source = dict(record_kind='INTEREST_TOPIC', text='I want to explore the Moon.', basis='SOURCE_STATEMENT',
                      source_refs=[dict(source_id='source-a', revision=1)])
        prior = prepare_everyday('EA102-ko')
        fields = ('title', 'opening', 'educational_opportunity', 'session_guide')
        candidate = {k: deepcopy(prior[k]) for k in fields}
        candidate['session_guide']['minutes'] = 5
        provider.result = dict(candidates=[candidate])
        request = dict(prompt='준비물 없이 5분으로 줄여 줘.', request_id='korean-edit-1')
        edited = workshop.generate(request, child_id='june', context=[source],
             previous_invitation=dict(id=prior['starter_id'], **prior), targeted_edit=True, language='ko')
        packet, options = provider.calls[0]
        self.assertEqual(packet['language'], 'ko')
        self.assertEqual(packet['previous_invitation']['opening'], prior['opening'])
        self.assertEqual(packet['child_context'][0]['text'], source['text'])
        self.assertNotIn('spoken English', options['prompt'])
        brief = edited['candidates'][0]['brief']
        self.assertEqual(brief['language'], 'ko')
        self.assertEqual(brief['session_guide']['minutes'], 5)
        self.assertEqual(brief['opening'], prior['opening'])
        with self.assertRaisesRegex(ValueError, 'different idea'):
            workshop.generate(request, child_id='june', context=[source],
                previous_invitation=dict(id=prior['starter_id'], **prior), targeted_edit=True)

    def test_background_preparation_uses_plan_language_without_translating_evidence(self):
        provider = Provider()
        provider.result = dict(investigations=[dict(distinction='비교할 단서 ' + str(i),
            compare=f'만약 바위가 {i}개라면 어디를 보여 줄래?', leave_to_child='기준을 골라요.',
            skip_when='아이가 이미 설명했을 때') for i in range(1, 4)])
        preparation = SessionPreparation(provider)
        self.addCleanup(preparation.close)
        brief = prepare_everyday('EA102-ko')
        token = preparation.start(brief, [dict(record_kind='INTEREST_TOPIC', text='Moon imagery', basis='SOURCE_STATEMENT')])
        preparation._records[token]['future'].result(timeout=5)
        packet, options = provider.calls[0]
        self.assertEqual(packet['session_brief']['language'], 'ko')
        self.assertEqual(packet['family_context'][0]['text'], 'Moon imagery')
        self.assertIn('natural Korean', options['prompt'])
        material = preparation.result(token)
        self.assertEqual(opening_guide(brief, material)['follow_up'], '만약 바위가 1개라면 어디를 보여 줄래?')

    def test_english_opener_is_never_saved_as_a_korean_generation(self):
        provider = Provider()
        workshop = SessionWorkshop(provider)
        request = dict(prompt='양말 게임', request_id='korean-language-mismatch')
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, '한국어 질문'):
                workshop.generate(request, language='ko')
        self.assertEqual(len(provider.calls), 1)
        self.assertFalse(workshop.rows)
