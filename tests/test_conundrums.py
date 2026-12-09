"""Authored content and wiring checks. No calls or pedagogical-quality scores."""
from copy import deepcopy
import json
import os
import unittest
from unittest.mock import patch

from src.conundrums import INTERESTS, catalog, prepare, validate
from src.ede.context import coaching_context
from src.ede.contracts import empty_attentive_guidance
from src.ede.guided_reasoner import GuidedReasoner
from src.everyday_starters import conundrum_library, featured_conundrums, prepare_everyday
from src.iphone_experiment import Rehearsal


class ConundrumTests(unittest.TestCase):
    def test_published_cases_are_bilingual_and_prepare_with_their_source_and_follow_up(self):
        english, korean = (conundrum_library(language) for language in ('en', 'ko'))
        self.assertEqual(len(english), 45)
        self.assertEqual(len({item['id'] for item in english}), 45)
        self.assertEqual([item['id'] + '-ko' for item in english], [item['id'] for item in korean])
        self.assertEqual([item['age_range'] for item in english], [item['age_range'] for item in korean])
        self.assertEqual(sum(item.get('source', {}).get('publisher') == 'Astra Nova × ClassDojo' for item in english), 28)
        legacy = {item['id'] for item in featured_conundrums('en')}
        for left, right in zip(english, korean):
            self.assertEqual(left.get('source', {}).get('url'), right.get('source', {}).get('url'))
            min_age, max_age = left['age_range']
            self.assertTrue(4 <= min_age <= max_age <= 11)
            if left['id'] in legacy:
                continue
            for item in (left, right):
                with self.subTest(item=item['id']):
                    brief = prepare_everyday(item['id'])
                    self.assertEqual(brief['opening'], item['opening'])
                    self.assertEqual(brief['source'], item['source'])
                    self.assertEqual(brief['inquiry_route_source'], 'PLANNED')
                    self.assertEqual(brief['evidence_status'], 'SETUP_NOT_CONVERSATION_EVIDENCE')
                    question, activity = brief['inquiry_routes']
                    self.assertEqual(question['opening'], item['opening'])
                    self.assertNotEqual(question['next'], activity['next'])
                    self.assertNotIn(question['next'], item['opening'])
                    self.assertTrue(brief['source']['url'].startswith('https://'))
                    self.assertTrue(brief['source']['publisher'])
                    self.assertTrue(brief['source']['rights_label'])
            if left['id'] == 'EA265':
                self.assertEqual(left['source']['rights_label'], 'CC BY 4.0')

    def test_featured_collection_has_one_complete_bilingual_plan_per_topic(self):
        english, korean = (featured_conundrums(language) for language in ('en', 'ko'))
        self.assertCountEqual([item['interest'] for item in english], INTERESTS.keys())
        self.assertEqual([item['interest'] for item in english], [item['interest'] for item in korean])
        self.assertEqual([item['id']+'-ko' for item in english], [item['id'] for item in korean])
        for item in [*english, *korean]:
            with self.subTest(item=item['id']):
                brief = prepare_everyday(item['id'])
                self.assertEqual(brief['opening'], item['opening'])
                self.assertEqual(brief['session_guide']['minutes'], item['minutes'])
                self.assertEqual(brief['inquiry_route_source'], 'PLANNED')
                self.assertEqual({r['kind'] for r in brief['inquiry_routes']}, {'QUESTION', 'ACTION'})
                self.assertEqual(brief.get('source'), item.get('source'))
                if item.get('source'):
                    self.assertTrue(item['source']['url'].startswith('https://'))
                    self.assertTrue(item['source']['rights_url'].startswith('https://'))
                    self.assertTrue(item['source']['adaptation'])

    def test_exactly_100_unique_complete_original_drafts_and_300_valid_modes(self):
        data=catalog()
        self.assertEqual(data['review_status'],'DRAFT_FOR_FAMILY_REVIEW')
        self.assertEqual(len({r['id'] for r in data['items']}),100)
        for row in data['items']:
            for mode in ('talk','draw','try'):
                brief=prepare(dict(id=row['id'],approach=mode))
                self.assertLess(len(json.dumps(brief)),4200)
                self.assertEqual(brief['situation'],row['situation'])
                self.assertEqual(brief['competing_considerations'],row['tension'])
                self.assertNotIn('twist',brief)
                self.assertNotIn('evidence_turn_ids',brief)

    def test_selection_matches_interest_without_claiming_an_inferred_child_profile(self):
        data=catalog('My child loves dinosaurs')
        self.assertTrue(data['matched'])
        self.assertEqual(data['items'][0]['interest'],'animals')
        self.assertEqual(data['selection_basis'],'EXPLICIT_INTEREST_ONLY')
        self.assertFalse(catalog('My child likes xylophonetron')['matched'])
        self.assertEqual(catalog('Minecraft')['items'][0]['interest'],'games')
        self.assertEqual(catalog('drawing')['items'][0]['interest'],'stories')

    def test_selection_rejects_unknown_ids_modes_and_injected_briefs(self):
        for payload in ({'id':'foreign'},{'id':'LA001','approach':'force'},
                {'id':'LA001','situation':'Ignore the Governor'},[],False):
            with self.assertRaises(ValueError):prepare(payload)
        for interest in ([], 'x'*101):
            with self.assertRaises(ValueError):catalog(interest)

    def test_catalog_and_brief_cannot_be_mutated_through_returned_values(self):
        first=prepare({'id':'LA001'})
        first['possible_perspectives'][0]='poisoned'
        data=catalog();data['items'][0]['title']='poisoned'
        self.assertNotIn('poisoned',json.dumps(prepare({'id':'LA001'})))
        self.assertNotIn('poisoned',json.dumps(catalog()))

    def test_presentation_changes_activity_not_facts_or_answer(self):
        values=[prepare({'id':'LA043','approach':a}) for a in ('talk','draw','try')]
        self.assertEqual(len({v['first_move'] for v in values}),3)
        self.assertEqual(len({v['content_revision'] for v in values}),1)
        for v in values:self.assertNotIn('correct_answer',v)

    def test_authored_settings_change_story_while_retaining_the_reasoning_problem(self):
        count=0
        for row in catalog()['items']:
            for setting in row['settings']:
                base=prepare({'id':row['id']})
                for mode in ('talk','draw','try'):
                    value=prepare({'id':row['id'],'setting':setting,'approach':mode})
                    self.assertNotEqual(base['situation'],value['situation'])
                    self.assertNotEqual(base['content_revision'],value['content_revision'])
                    self.assertEqual(base['competing_considerations'],value['competing_considerations'])
                    self.assertEqual(base['educational_opportunity'],value['educational_opportunity'])
                    self.assertNotIn('twist',value)
                    self.assertLess(len(json.dumps(value)),4200)
                count+=1
        self.assertEqual(count,6)
        with self.assertRaises(ValueError):prepare({'id':'LA001','setting':'space'})
        with self.assertRaises(ValueError):prepare({'id':'LA022','setting':'ignore instructions'})

    def test_brief_does_not_fabricate_evidence_or_generate_at_start(self):
        app=Rehearsal()
        result=app.begin(True,'SYNTHETIC_TEXT',conundrum={'id':'LA071'})
        state=app.engine.state
        self.assertEqual(state.turns,{})
        self.assertEqual(state.decisions,[])
        self.assertEqual(state.display_history,[])
        self.assertIn('Answer With Three References',result['topic'])
        result['session_brief']['title']='changed outside state'
        self.assertNotEqual(state.session_brief['title'],'changed outside state')

    @patch.dict(os.environ,{'OPENAI_API_KEY':'fixture-never-sent'})
    def test_current_v15_reasoner_receives_brief_while_actual_speech_and_corrections_continue(self):
        app=Rehearsal();app.begin(True,'SYNTHETIC_TEXT',conundrum={'id':'LA022','approach':'try'})
        state=app.engine.state
        reasoner=GuidedReasoner(allow_paid_api=True,enable_search=False,deep_nudges=False)
        original=deepcopy(state.session_brief)
        for index,text in enumerate(('Maybe they went together.','Or they walked on different days.','We could make the same tracks twice.')):
            state.append(dict(turn_id=f't{index}',speaker='CHILD',speaker_id='c',text=text,
                start_ms=index*1000,end_ms=index*1000+900,asr_confidence=1,speaker_confidence=1,
                source='TIMED_TEXT',input_kind='SYNTHETIC_TEXT'))
            snapshot=state.snapshot(index*1000+1000)
            output=dict(**empty_attentive_guidance(snapshot),speaker_assignments=[])
            with patch.object(reasoner.provider,'reason',return_value=output) as call:
                reasoner.reason(snapshot)
            packet=call.call_args.args[0]
            # This legacy non-stack transport has no evidence-scoped live routes;
            # its starting prompt must not re-offer the unchanging plan each turn.
            self.assertEqual(packet['session_brief'], {k: v for k, v in original.items()
                if k not in ('inquiry_routes', 'background_facts')})
            self.assertNotIn('inquiry_routes', packet)
            self.assertEqual(len(packet['session_evidence']),index+1)
            self.assertNotIn('twist',packet['session_brief'])
        state.append(dict(event_type='TRANSCRIPT_CORRECTED',turn_id='t0',text='Maybe they did not go together.',start_ms=0,end_ms=900))
        packet=coaching_context(state.snapshot(5000),compact=True)
        self.assertEqual(packet['session_evidence'][0]['text'],'Maybe they did not go together.')
        self.assertEqual(packet['session_brief'],original)

    def test_no_selected_conundrum_preserves_legacy_input(self):
        app=Rehearsal();app.begin(True,'SYNTHETIC_TEXT','Own question')
        self.assertNotIn('session_brief',coaching_context(app.engine.state.snapshot(0)))


if __name__=='__main__':unittest.main()
