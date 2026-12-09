from copy import deepcopy
import json
import unittest

from src.ede.discussion_scope import compact_scope_evidence
from src.session_preparation import PILOT_PREPARATION_SCHEMA, SessionPreparation, material_from_output


class ScopeEvidenceTransferTests(unittest.TestCase):
    def test_round_trip_keeps_order_speakers_versions_and_exact_original_words(self):
        turns = [dict(turn_id=f't{i}', speaker='PARENT' if i % 2 else 'CHILD',
                      text=f'Where would we look? {i}', start_ms=i * 500, end_ms=i * 500 + 499,
                      transcript_version=1 + (i % 2)) for i in range(9)]
        groups = dict(previous_turns=turns[:6], new_turns=turns[6:], earlier_answer_turns=turns[2:5])
        packet = dict(state_version=10, inquiry_context={'anchor_turns': turns[:3]}, **groups,
                      displayed_references=[dict(display_id='d8', answer_turn_ids=['t6','t8'])])
        original = deepcopy(packet)
        packed = compact_scope_evidence(packet)
        rows = {t[0]:dict(zip(packed['turn_columns'], t, strict=True)) for t in packed['turns']}
        self.assertEqual(len(rows), 9)
        self.assertEqual([rows[k] for k in packed['inquiry_context']['anchor_turns']], turns[:3])
        for key in groups:
            self.assertEqual([rows[k] for k in packed[key]], packet[key])
        self.assertEqual(packed['displayed_references'], packet['displayed_references'])
        self.assertEqual(packet, original)
        self.assertLess(len(json.dumps(packed)), len(json.dumps(original)))
        # A competing version of a turn cannot replace the original in the table.
        packet['new_turns'] = [{**turns[0], 'transcript_version': 4, 'text':'I meant tomorrow.'}]
        self.assertIs(compact_scope_evidence(packet), packet)
        packet['new_turns'] = [{**turns[8], 'future_metadata': True}]
        self.assertIs(compact_scope_evidence(packet), packet)


class PreparationTransferTests(unittest.TestCase):
    def test_reusable_material_is_independent_of_claim_polarity(self):
        from src.ede.prepared_cards import reusable_material
        plan = dict(approach='CHECK', title='How to check an echo',
            distinction='Distance from the wall can affect what you hear.',
            compare='Try clapping close to the wall and far from it. What do you hear?',
            leave_to_child='Choose where to stand and what to listen for.',
            when_to_use='When wondering how distance affects the echo.',
            skip_when='Already tried clapping in both places.',
            extension=None,
            resource=dict(kind='TRY', anchor_terms=['echo', 'wall'], focus_terms=['distance', 'close', 'far'],
                cases=dict(same='same clap and wall', change='distance to wall',
                           first_case='clap close to the wall', second_case='clap far from the wall'),
                already=['clapped close to the wall and far']),
            fact_questions=[dict(reading_id='echo-reading', question='What is an echo?')])
        other = {**plan, 'title':'Second', 'distinction':'Another condition.',
                 'compare':'Try talking close to the wall. What do you hear?'}
        invalid = {**plan, 'title':'Third', 'distinction':'Another possibility.',
                   'compare':'What would happen next?'}
        pool = material_from_output(dict(investigations=[plan, other, invalid], glossary=[]),
                                    [dict(id='echo-reading')], pilot=True)
        self.assertEqual(len(pool), 2)
        self.assertNotIn('possibilities', pool[0])
        self.assertEqual(pool[0]['compare'], plan['compare'])
        self.assertEqual(pool[0]['fact_questions'], plan['fact_questions'])
        def turns(text, parent='What did you notice about the echo?'):
            return [dict(turn_id='p', speaker='PARENT', speaker_id='p', text=parent),
                    dict(turn_id='c', speaker='CHILD', speaker_id='c', text=text)]
        for claim in ('The echo was louder close to the wall.', 'The echo was quieter far from the wall.',
                      "I don't think distance from the wall matters."):
            found = reusable_material(pool[:1], turns(claim), [])
            self.assertEqual([(strong, row['id']) for strong, row in found], [(True, pool[0]['id'])])
        self.assertFalse(reusable_material(pool[:1], turns('My shoes are too small.'), []))
        self.assertFalse(reusable_material(pool[:1], turns('I clapped close to the wall and far from it.'), []))
        self.assertFalse(reusable_material(pool[:1], turns('The echo was louder close to the wall.'),
                                           [dict(prepared_investigation_id=pool[0]['id'])]))
        self.assertFalse(reusable_material(pool[:1], turns('The echo sounds weird.'), [])[0][0])
        self.assertFalse(reusable_material(pool[:1], turns('That one first?'), []))
        self.assertEqual([row['id'] for strong, row in reusable_material(pool[:1], turns('That one first?'), [],
                            for_reasoner=True) if not strong], [pool[0]['id']])

    @staticmethod
    def output():
        options = []
        for i, approach in enumerate(('CHECK', 'CHANGE', 'FOLLOW')):
            options.append(dict(approach=approach, title=f'Route {i}', distinction=f'Distinction {i}',
                leave_to_child='Which case to try first', when_to_use='When there is a proposed explanation',
                skip_when='Already tried the comparison', small_hint='Draw each possibility.',
                extension='What would you change next?', scope_terms=['bridge'],
                branch=dict(units=[['the bridge'], ['slides']], kind='COUNTEREXAMPLE',
                            question=f'What would case {i} tell you?', already=['tested it']),
                fact_questions=[dict(question='What does the source say?',reading_id='unknown')]))
        return dict(investigations=options, glossary=[])

    def test_normal_start_connects_each_move_to_the_live_matcher_and_local_source_filter(self):
        payload=self.output()
        calls=[]
        class Provider:
            session_budget = object()
            def request(self, packet, **options):
                calls.append(options)
                return deepcopy(payload)
        worker=SessionPreparation(Provider())
        self.addCleanup(worker.close)
        token=worker.start(dict(title='A bridge', opening='What keeps the bridge steady?'))
        worker._records[token]['future'].result(timeout=5)
        self.assertEqual(worker.status(token)['status'],'READY')
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0]['output_schema'], PILOT_PREPARATION_SCHEMA)
        self.assertEqual(calls[0]['reasoning_effort'],'low')
        self.assertLess(calls[0]['max_output_tokens'],3000)
        for prior, row in zip(payload['investigations'], worker.result(token), strict=True):
            self.assertEqual(row['compare'], prior['branch']['question'])
            self.assertEqual(row['possibilities'], [prior['branch']])
            self.assertEqual(row['fact_questions'], [])
            self.assertEqual(row['skip_when'], prior['skip_when'])
        self.assertEqual(worker.result(token), material_from_output(payload, pilot=True))
        payload['investigations'][1]['approach']='CHECK'
        two_checks=material_from_output(payload,pilot=True)
        self.assertEqual([r['approach'] for r in two_checks], ['CHECK','CHECK','FOLLOW'])
        self.assertNotEqual(two_checks[0]['compare'], two_checks[1]['compare'])
        payload['investigations'][1]['branch']['question']=two_checks[0]['compare']
        with self.assertRaises(ValueError):
            material_from_output(payload,pilot=True)

    def test_preparation_keeps_a_complete_question_and_drops_clipped_siblings(self):
        payload = self.output()
        original = material_from_output(payload, pilot=True)
        for index in (0, 2):
            payload['investigations'][index]['branch']['question'] = 'What would you try if the'
        self.assertEqual(material_from_output(payload, pilot=True), [original[1]])
        payload['investigations'][1]['branch']['question'] = 'What if it'
        self.assertEqual(material_from_output(payload, pilot=True), [])

    def test_specific_hint_and_counterexample_survive_preparation_unchanged(self):
        fields = dict(small_hint='Could one beam hold while the other bends?',
                      help_trigger=dict(question='Why did the beam bend?', cues=['beam', 'bend'], intent='CAUSE'))
        cases = dict(same='same beam and supports', change='number of pennies',
                     first_case='3 pennies', second_case='8 pennies')
        for pilot in (True, False):
            with self.subTest(pilot=pilot):
                payload = self.output()
                route = payload['investigations'][0]
                route.update(fields)
                route['branch']['question'] = 'What might happen to that beam with 8 pennies instead of 3?'
                route['branch']['contrast'] = deepcopy(cases)
                if not pilot:
                    payload['glossary'] = [dict(term_en='beam', term_ko='들보', en='A bar that carries a load.',
                                                 ko='무게를 받치는 가로 부재.')]
                    for item in payload['investigations']:
                        branch = item.pop('branch')
                        item.update(compare=branch['question'], cue_phrases=[], covered_phrases=[],
                                    possibilities=[branch, deepcopy(branch), deepcopy(branch)])
                before = deepcopy(payload)
                result = material_from_output(payload, pilot=pilot)[0]
                self.assertEqual(result['small_hint'], fields['small_hint'])
                self.assertEqual(result['help_trigger'], fields['help_trigger'])
                self.assertEqual(result['possibilities'][0]['contrast'], cases)
                self.assertEqual(payload, before)

    def test_new_optional_fields_fail_closed_and_archived_ids_keep_their_shape(self):
        payload = self.output()
        old = material_from_output(payload, pilot=True)
        payload['investigations'][0].update(small_hint='What might catch the bridge?',
            help_trigger=dict(question='Why did the beam bend?', cues=['beam', 'the beam'], intent='CAUSE'))
        payload['investigations'][0]['branch']['contrast'] = dict(
            same='same table', change='nothing changed', first_case='A paper beam.', second_case='A paper beam!')
        result = material_from_output(payload, pilot=True)
        self.assertIsNone(result[0]['help_trigger'])
        self.assertIsNone(result[0]['possibilities'][0]['contrast'])
        self.assertEqual(result[1:], old[1:])
        self.assertNotIn('help_trigger', old[1])
        self.assertNotIn('contrast', old[1]['possibilities'][0])

    def test_generic_spoken_question_cannot_use_a_concrete_contrast_label(self):
        payload = self.output()
        branch = payload['investigations'][0]['branch']
        branch.update(question='What would happen next?', contrast=dict(
            same='same paper beam', change='number of pennies', first_case='3 pennies', second_case='8 pennies'))
        result = material_from_output(payload, pilot=True)
        self.assertIsNone(result[0]['possibilities'][0]['contrast'])
        self.assertEqual(result[0]['compare'], branch['question'])

    def test_elaborated_child_idea_nominates_optional_comparison_only_in_scope(self):
        from src.ede.prepared_cards import MOON_ROUTE, related_prepared_test
        def turns(wording):
            return [dict(speaker='PARENT', text='Which route should the Moon rover take?'),
                    dict(speaker='CHILD', text=wording)]
        def option(wording, history=()):
            return related_prepared_test(MOON_ROUTE,'en',turns(wording),history)
        test=option('The short route past those rocks looks faster to me today.')
        self.assertIn('slow down', test['optional_question'])
        self.assertTrue(test['skip_when'])
        self.assertIsNone(option('I could use it.'))
        self.assertIsNone(option('Which bird did we see?'))
        self.assertIsNone(related_prepared_test(MOON_ROUTE,'en',[
            dict(speaker='CHILD',text='Taking a short route to school sounds faster.')], []))
        self.assertIsNone(option('The short route sounds faster.', [
            dict(guidance=dict(message=test['optional_question']), rendered_at_ms=52)]))

    def test_optional_comparisons_respect_the_complete_claim_in_both_languages(self):
        from src.ede.prepared_cards import related_prepared_test
        from tests.test_prepared_transfer import CASES, option_for
        expanded = [
            'The horseshoe magnet on our fridge sticks to all metals in the drawer.',
            'The widest track in the mud belongs to the heaviest one.',
            'I would offer the last spot on the bus to the first person here.',
            'The empty room down the hall has a louder echo.',
            '빗물이 종이 위 잉크를 조금씩 퍼지게 해.',
        ]
        for case, new_words in zip(CASES, expanded, strict=True):
            name, opening, _, question, original, _, negatives = case
            plan = {'prepared_investigations':[option_for(case)]}
            for words, positive in [(s, True) for s in [*original,new_words]] + [(s, False) for s in negatives]:
                with self.subTest(topic=name, utterance=words):
                    match = related_prepared_test(plan,'ko' if name=='ink' else 'en', [
                        {'speaker':'PARENT','text':opening}, {'speaker':'CHILD','text':words}], [])
                    self.assertEqual(match['optional_question'] if match else None, question if positive else None)
