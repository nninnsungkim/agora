"""Shared-language ranking from current source evidence; no model or network calls."""
from unittest import TestCase, SkipTest
from unittest.mock import Mock, patch
from importlib.util import find_spec

if find_spec('sqlalchemy') is None:
    raise SkipTest('Optional Family Context dependencies are required.')

from src.family.feed_tags import today_conditions
from src.family.repository import Repository, ref
from src.family.service import FamilyService
from src.family.session_feed import recommendations
from src.family.starter_context import starter_context
from src.session_catalog import ACTIVITIES, TOPICS, catalog_items
from src.session_starters import SessionWorkshop


def ids(feed):
    return [(row['id'], [card['catalog_id'] for card in row['items']]) for row in feed['rows']]


class FeedRowsTests(TestCase):
    def test_revisit_requires_affirmative_child_words_or_an_actual_parent_return(self):
        workshop = SessionWorkshop()
        context = dict(record_kind='CHILD_LED_INQUIRY',text='Can we look into maps again?',
                       basis='INFERRED',source_refs=[dict(source_id='source',revision=1)])
        for words, expected in [('Why is the hill missing?',False),('Do we have to do this again?',False),
                                ("I don't want to look at this again.",False),('Can we try it again tomorrow? Actually, no.',False),
                                ('Can we try it again tomorrow?',True),
                                ('왜 이쪽엔 언덕이 없지?',False),('내일 다시 해 볼래.',True),('다시 하기 싫어.',False)]:
            with self.subTest(child=words):
                feed = recommendations(workshop,'a',[dict(context,child_anchor=words)],[])
                self.assertEqual(any(r['id']=='continue' for r in feed['rows']),expected)
        unexplored = dict(context,record_kind='OPEN_QUESTION',child_anchor='')
        self.assertFalse(any(r['id']=='continue' for r in recommendations(workshop,'a',[unexplored],[])['rows']))
        parent = recommendations(workshop,'a',[unexplored],[],revisited={'source'})
        self.assertIn('You chose',parent['rows'][0]['items'][0]['reason'])

    def test_every_admitted_topic_and_activity_can_be_ranked_in_both_editions(self):
        workshop = SessionWorkshop()
        for labels, field in ((TOPICS,'topic_tags'),(ACTIVITIES,'activity_tags')):
            for tag in {tag for item in catalog_items('en') for tag in item[field]}:
                with self.subTest(tag=tag):
                    en = recommendations(workshop,'a',[],[],today=tag)
                    ko = recommendations(workshop,'a',[],[],language='ko',today=tag)
                    self.assertEqual(ids(en),ids(ko))
                    self.assertEqual(en['today']['status'],'applied')
                    self.assertTrue(all(tag in card[field] for card in en['rows'][0]['items']))
                    self.assertRegex(ko['rows'][0]['items'][0]['session_type'],'[가-힣]')
                    self.assertIn(tag,labels)

    def test_age_and_language_leave_work_order_unchanged_even_with_korean_evidence(self):
        context = [dict(record_kind='INTEREST_TOPIC', text='요즘 우주선에 관심이 있어요.',
                        source_refs=[dict(source_id='topic', revision=1)]),
                   dict(record_kind='INTEREST_ACTIVITY', text='비교하는 걸 좋아해요.',
                        source_refs=[dict(source_id='activity',revision=2)])]
        workshop = SessionWorkshop()
        baseline = ids(recommendations(workshop,'a',context,[],age=5))
        for age in (None,9,11):
            for lang in ('en','ko'):
                with self.subTest(age=age,language=lang):
                    feed = recommendations(workshop,'a',context,[],age=age,language=lang)
                    self.assertEqual(ids(feed), baseline)
                    first = feed['rows'][0]['items'][0]
                    self.assertIn('space',first['topic_tags'])
                    self.assertIn('compare',first['activity_tags'])
                    self.assertTrue(first['reason'])

    def test_today_is_temporary_and_keeps_explicit_exclusions(self):
        workshop = SessionWorkshop()
        before = ids(recommendations(workshop,'a',[],[]))
        for words in ('not games, observe', '승부 말고 눈으로 확인하는 걸로'):
            today = recommendations(workshop,'a',[],[],today=words)
            self.assertEqual(today['today'],dict(text=words,status='applied'))
            self.assertEqual([row['id'] for row in today['rows']], ['today'])
            for card in today['rows'][0]['items']:
                self.assertIn('observe',card['activity_tags'])
                self.assertNotIn('games',card['topic_tags'])
        unsupported = recommendations(workshop,'a',[],[],today='Kintsugi')
        self.assertEqual(unsupported['rows'], [])
        self.assertEqual(unsupported['today'],dict(text='Kintsugi',status='unmatched'))
        self.assertEqual(ids(recommendations(workshop,'a',[],[])),before)
        self.assertEqual(today_conditions('건축 말고 만들기')[1], {'design'})

    def test_topics_and_activities_are_separate_even_for_small_or_empty_catalogs(self):
        workshop = Mock(timely_sessions=None)
        workshop.bind_feed_item.side_effect=lambda item,child,refs:dict(item,id='SI_'+item['id'])
        context = [dict(record_kind=k,text=t,source_refs=[dict(source_id=k,revision=1)])
                   for k,t in [('INTEREST_TOPIC','games'),('INTEREST_ACTIVITY','compare')]]
        supplied = [dict(catalog_id=i,id=i,genre='dilemmas',kind='conundrum',title=i,opening=i,
                         topic_tags=[t],activity_tags=[a])
                    for i,t,a in [('both','games','compare'),('topic','games','design'),
                                  ('activity','food','compare'),('neither','history','design')]]
        with patch('src.family.session_feed.catalog_items',return_value=supplied):
            feed = recommendations(workshop,'a',context,[])
        self.assertEqual(ids(feed), [('topic',['both','topic']),('activity',['activity']),('discover',['neither'])])
        self.assertEqual(feed['rows'][0]['items'][0]['source_refs'],context[0]['source_refs']+context[1]['source_refs'])
        self.assertEqual(feed['rows'][1]['items'][0]['source_refs'],context[1]['source_refs'])
        self.assertFalse(feed['rows'][2]['items'][0]['reason'])
        for n in range(3):
            with patch('src.family.session_feed.catalog_items',return_value=supplied[:n]):
                feed = recommendations(workshop,'a',[],[])
                self.assertEqual(len(feed['items']),n)
                self.assertEqual(len({c['catalog_id'] for c in feed['items']}),n)

    def test_dated_evidence_survives_prompt_limit_and_honors_correction_deletion_and_siblings(self):
        repo = Repository('sqlite:///:memory:',initialize=True)
        self.addCleanup(repo.close)
        service = FamilyService(repo,'two-children')
        self.addCleanup(service.close)
        service.onboard(dict(context_consent_active=True,child_name='Ari',child_id='ari'))
        repo.add_person(service.family_id,'CHILD','Kai','kai')
        def note(key, text, kind, day, *, child='ari', backing=None):
            data = dict(origin='FAMILY_NOTEBOOK',memory_kind=kind,basis='PARENT_REPORTED')
            if backing:
                data['source_refs'] = [ref(backing)]
            return repo.put_source(service.family_id,external_key=key,text_value=text,subject_id=child,
                kind='PARENT_NOTE',occurred_at=f'{day}T12:00:00+00:00',data=data)
        def activity_cards():
            group = next(r for r in service.recommend_starters('ari')['rows'] if r['id']=='activity')
            return [c for c in group['items'] if 'compare' in c['activity_tags']]
        original = note('old','Comparing two rules','INTEREST_ACTIVITY','2024-02-01')
        copy = note('later-copy','Likes comparing rules','INTEREST_ACTIVITY','2025-01-02',backing=original)
        note('sib','Comparing the rules','INTEREST_ACTIVITY','2025-01-03',child='kai')
        for i, text in enumerate(('Games','Animals','Food','Weather')):
            note(str(i),text,'INTEREST_TOPIC',f'2025-01-0{i+3}')
        packet = service._starter_context('ari')
        records = starter_context(repo,service.family_id,'ari',for_feed=True)
        self.assertLessEqual(len(packet),3)
        self.assertGreater(len(records),len(packet))
        self.assertFalse(any('days' in r for r in packet))
        self.assertTrue(any(ref(copy) in r['source_refs'] and r['days']==['2024-02-01'] for r in records))
        one_day = activity_cards()[0]
        self.assertNotIn('different days',one_day['reason'])
        second = note('independent','Comparing a different set of rules','INTEREST_ACTIVITY','2025-01-07')
        two_days = activity_cards()[0]
        self.assertIn('different days',two_days['reason'])
        self.assertIn(ref(original),two_days['source_refs'])
        self.assertIn(ref(second),two_days['source_refs'])
        service.note(dict(record_id=second['id'],revision=1,text='Designing something new'))
        self.assertFalse(any(ref(second) in c['source_refs'] for c in activity_cards()))
        service.erase(dict(record_id=original['id'],revision=1))
        remaining = service.recommend_starters('ari')
        self.assertFalse(any(ref(original) in c['source_refs'] or ref(copy) in c['source_refs']
            for row in remaining['rows'] for c in row['items']))
        service.onboard(dict(context_consent_active=False))
        with self.assertRaises(ValueError):
            service.recommend_starters('ari')

    def test_recent_subject_and_familiar_activity_use_different_evidence(self):
        workshop = SessionWorkshop()
        def evidence(kind, text, days):
            return dict(record_kind=kind, text=text, days=days,
                        source_refs=[dict(source_id=text,revision=1)])
        context = [evidence('INTEREST_TOPIC','space',['2024-01-01','2024-01-02']),
                   evidence('INTEREST_TOPIC','school',['2025-03-03']),
                   evidence('INTEREST_ACTIVITY','compare',['2025-04-03']),
                   evidence('INTEREST_ACTIVITY','experiment',['2025-01-01','2025-01-02'])]
        result = {row['id']:row['items'] for row in recommendations(workshop,'a',context,[])['rows']}
        self.assertIn('school', result['topic'][0]['topic_tags'])
        self.assertIn('experiment', result['activity'][0]['activity_tags'])
