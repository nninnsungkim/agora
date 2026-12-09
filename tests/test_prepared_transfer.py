"""Curated local-routing fixtures. The child turns and pre-session plans are authored."""
from copy import deepcopy
from statistics import median
from time import perf_counter_ns
import unittest

from src.ede.child_signals import definition_for
from src.ede.prepared_cards import active_investigations, choose_investigation
from src.live_coach_context import _reading_for_discussion
from src.plan_background import preparation_readings
from src.session_preparation import _input, material_from_output
from tests.test_coaching_preparation import event
from tests.test_durable_guidance import ready


# Neither the preparation nor these topics need to be registered in the matcher.
# Each includes a different phrasing that the supplied aliases cannot cover.
CASES = [
    ('magnet', 'What could our magnet pick up?',
     [['magnet', 'horseshoe magnet'], ['pulls', 'sticks to'], ['every metal', 'all metals']],
     'Would your rule work for a metal can as well as a steel washer?',
     ['My horseshoe magnet sticks to all metals.', 'I think the magnet pulls every metal.'],
     ['I guess the magnet pulls everything shiny.'],
     ['The magnet never sticks to all metals.', 'Every metal pulls the magnet.', 'The magnet pulls my toy cart.']),
    ('footprint', 'How could we tell who left the muddy prints?',
     [['biggest print', 'widest track'], ['came from', 'belongs to'], ['heaviest animal', 'heaviest one']],
     'Could two animals leave different prints even if they weigh the same?',
     ['The widest track belongs to the heaviest one.', 'Maybe the biggest print came from the heaviest animal.'],
     ['The mud with fat marks came from whoever weighs more.'],
     ['The biggest print never came from the heaviest animal.', 'I said the biggest print came from the heaviest animal.',
      'The biggest print came from the heaviest animal unless the mud is wetter.']),
    ('bus', 'Who gets the last bus seat?', [['give', 'offer'], ['seat', 'last spot'], ['whoever got here first', 'first person here']],
     'If somebody has to leave the line for a minute, where would they return?',
     ["I'd give the last spot to whoever got here first.", 'I think we should offer the seat to the first person here.'],
     ['Whoever showed up earliest should get to sit.'],
     ["I wouldn't give the seat to whoever got here first.", 'The first person here wants to offer the seat.',
      "I'd give the last spot to my bag."]),
    ('echo', 'Which room would you pick to hear an echo?',
     [['empty room', 'bare hall'], ['louder echo', 'bigger echo']],
     'What would change if we hung one thick curtain in your room?',
     ['Maybe the bare hall has a bigger echo.', 'I think the empty room has a louder echo.'],
     ['The sound bounces back way more when there is nothing in there.'],
     ['The empty room has no louder echo.', 'A bigger echo in the bare hall?', 'The empty room has a louder bell.']),
    ('ink', '종이에 쓴 글씨가 왜 번졌을까?', [['물이', '빗물이'], ['글씨', '잉크'], ['번지게 해', '퍼지게 해']],
     '같은 종이에서 한쪽 글씨만 먼저 말려 보면 어떻게 될까?',
     ['빗물이 잉크를 퍼지게 해.', '음 물이 글씨를 번지게 해.'],
     ['비 맞으니까 쓴 게 옆으로 흘러.'],
     ['물이 잉크를 안 번지게 해.', '글씨가 물을 번지게 해.', '빗물이 바닥을 적셔.']),
]


def option_for(case):
    name, _, units, move, *_ = case
    anchors = dict(magnet='magnet', footprint='muddy prints', bus='bus seat', echo='echo', ink='잉크')
    return dict(id='fixture-' + name, compare=move, title=name, approach='CHECK', when_to_use=name,
                scope_terms=[anchors[name], *(['글씨'] if name == 'ink' else [])],
                skip_when='Already explored', distinction=move, possibilities=[
                    dict(units=units, kind='COUNTEREXAMPLE', question=move, already=['tested both ideas'])])


def snapshot(parent, child):
    p = {**event('parent', parent, role='PARENT', start=500), 'transcript_status': 'FINAL'}
    c = {**event('child', child, start=1000), 'transcript_status': 'FINAL'}
    return dict(latest_turn=c, controls={}, now_ms=1110, session_evidence=[p,c], display_history=[])


def measure(passes=1):
    hits = useful = misses = false = distractors = 0
    samples = []
    for case in CASES:
        name, parent, _, move, positive, novel_positive, negative = case
        options = active_investigations({'prepared_investigations':[option_for(case)]},
                                       'ko' if name == 'ink' else 'en')
        for text in positive + novel_positive + negative:
            snap = snapshot(parent, text)
            for _ in range(passes):
                start = perf_counter_ns()
                matched = choose_investigation(snap, options)
                samples.append((perf_counter_ns() - start) / 1000)
            if text in negative:
                distractors += 1
                false += bool(matched)
            else:
                useful += 1
                hits += bool(matched and matched['move'] == move)
                misses += not matched
    return dict(matches=hits, opportunities=useful, unhandled=misses, incorrect=false, distractors=distractors,
                selection_median_us=round(median(samples), 1),
                selection_p95_us=round(sorted(samples)[(len(samples)*95 - 1)//100], 1))


class PreparedTransferTests(unittest.TestCase):
    def test_planned_help_follows_question_target_and_skips_used_work(self):
        from src.ede.prepared_cards import choose_stuck_help

        wording = 'What if you slide a scrap under the paper bridge before adding coins?'
        route = dict(id='prepared-a1234567890bcdef',
                     help_trigger=dict(question='How can we stop the paper bridge from bending?',
                                       intent='METHOD', cues=['paper bridge', 'bending']),
                     small_hint=wording, scope_terms=['paper bridge'],
                     possibilities=[dict(already=['put a scrap under the bridge'])])

        def offer(parent, child='I dunno.', history=None, proposal=route):
            engine = ready()
            self.addCleanup(engine.close)
            engine.state.session_brief = {'prepared_investigations':[proposal], 'stuck_help':[wording]}
            if history:
                engine.push(event('earlier', history, start=750))
            engine.push(event('asked', parent, role='PARENT', start=1200))
            engine.push(event('asks_help', child, start=1950))
            return choose_stuck_help(engine.state.turns['asks_help'], engine.state)

        match = offer('How could we fix the paper bridge before it starts bending?')
        self.assertEqual(match['move'], wording)
        self.assertEqual(match['id'], 'stuck_help_' + route['id'])
        self.assertEqual(match['evidence_turn_ids'], ['asked', 'asks_help'])
        self.assertEqual(offer('Do you want to try a coin?',
            'How do we stop the paper bridge from bending?')['evidence_turn_ids'], ['asks_help'])
        self.assertEqual(offer('Do you want to try a coin?',
            "I don't know how to stop the paper bridge from bending.")['evidence_turn_ids'], ['asks_help'])
        self.assertNotEqual(offer('Where is the paper bridge bending?')['move'], wording)
        self.assertIsNone(offer('How do we stop the paper bridge from bending?',
            'Where is the paper bridge bending?'))
        self.assertNotEqual(offer('How do we stop the paper bridge from bending?',
            history='We put a scrap under the bridge earlier.')['move'], wording)
        self.assertNotEqual(offer('How do we stop the paper bridge from bending?',
            proposal={**route, 'help_trigger':None})['move'], wording)

    def test_planned_korean_help_can_distinguish_cause_from_location(self):
        from src.ede.prepared_cards import choose_stuck_help

        route = {'id':'prepared-1234567890abcdef',
            'help_trigger':{'question':'왜 종이컵 벽이 쉽게 찌그러질까?', 'intent':'CAUSE',
                            'cues':['종이컵','벽']},
            'small_hint':'종이컵 벽과 바닥을 손가락으로 살짝 눌러 보면 뭐가 느껴져?'}
        for question, expected in [('왜 이 종이컵 벽은 힘없이 찌그러질까?', True),
                                   ('어디에서 종이컵 벽이 찌그러졌어?', False)]:
            engine = ready()
            self.addCleanup(engine.close)
            engine.state.language='ko'
            engine.state.session_brief={'prepared_investigations':[route]}
            engine.push(event('parent', question, role='PARENT', start=1000))
            engine.push(event('help', '모르겠어.', start=1600))
            match = choose_stuck_help(engine.state.turns['help'], engine.state)
            self.assertEqual(match['move'] == route['small_hint'], expected)

    def test_prepared_comparison_needs_an_uncovered_child_claim(self):
        example = CASES[0]
        route = option_for(example)
        branch = route['possibilities'][0]
        branch['contrast'] = dict(same='Same magnet', change='Material', first_case='Steel washer',
                                  second_case='Aluminum can')
        branch['already'] = ['used a steel washer and a metal can']
        snap = snapshot(example[1], 'The magnet from our fridge today sticks to all metals.')
        self.assertEqual(choose_investigation(snap, [route])['move'], example[3])
        scoped = snapshot('What will our horseshoe magnet pick up?', snap['latest_turn']['text'])
        contextual = {**route, 'scope_terms':['horseshoe magnet']}
        self.assertEqual(choose_investigation(scoped, [contextual])['evidence_turn_ids'], ['parent','child'])
        self.assertIsNone(choose_investigation(snap, [route, {**route, 'id':'another'}]))
        self.assertIsNone(choose_investigation(snapshot(example[1], 'The magnet is on our fridge. '
            'Tape sticks to all metals.'), [route]))
        self.assertIsNone(choose_investigation(snapshot(example[1], 'The metal pulls our magnet.'), [route]))
        self.assertIsNone(choose_investigation(snapshot(example[1], 'The magnet never sticks to all metals.'), [route]))
        snap['session_evidence'].insert(0, {**event('prior','We used a steel washer and a metal can.',
            role='PARENT',start=100), 'transcript_status':'FINAL'})
        self.assertIsNone(choose_investigation(snap, [route]))
        complete = snapshot(example[1], example[4][0])
        branch['contrast'] = None
        self.assertIsNone(choose_investigation(complete, [route]))

    def test_generated_hint_needs_the_current_question_and_cites_it(self):
        from src.ede.prepared_cards import choose_stuck_help

        hint = 'Would those oak leaves count if their edges were smooth?'
        generated = dict(id='prepared-1234567890abcdef', small_hint=hint,
                         scope_terms=['oak leaves', 'tree'])
        for question, qualifies in (
            ('Which oak leaves would count for this comparison?', True),
            ('Where could we buy oak leaves for this comparison?', False),
            ('Where would you get an acorn from?', False),
        ):
            with self.subTest(question=question):
                engine = ready()
                self.addCleanup(engine.close)
                engine.state.session_brief = {'prepared_investigations':[generated],
                    'stuck_help':[hint]}
                engine.push(event('asked', question, role='PARENT', start=1000))
                engine.push(event('help', 'I dunno.', start=1500))
                option = choose_stuck_help(engine.state.turns['help'], engine.state)
                self.assertEqual(option['move'] == hint, qualifies)
                if qualifies:
                    self.assertEqual(option['evidence_turn_ids'], ['asked','help'])

    def test_five_unseen_topics_and_missed_paraphrases(self):
        result = measure()
        self.assertEqual([result[key] for key in ('matches', 'opportunities', 'unhandled', 'incorrect', 'distractors')],
                         [10, 15, 5, 0, 15])

    def test_prepared_prefix_cannot_outvote_ambiguity_coverage_or_correction(self):
        case = CASES[0]
        first = option_for(case)
        snap = snapshot(case[1], case[4][0])
        self.assertIsNone(choose_investigation(snap, [first, dict(first, id='other')], prepared=first))
        snap['display_history'] = [dict(prepared_investigation_id=first['id'])]
        self.assertIsNone(choose_investigation(snap, [first]))
        snap = snapshot('We already tested both ideas.', case[4][0])
        self.assertIsNone(choose_investigation(snap, [first], prepared=first))
        self.assertIsNone(choose_investigation(snapshot(case[1], case[6][0]), [first], prepared=first))

    def test_worker_can_issue_a_paraphrase_using_the_exact_final_child_turn(self):
        from src.coaching_jobs import CoachingJobs
        for case in CASES:
            with self.subTest(topic=case[0]):
                engine = ready()
                self.addCleanup(engine.close)
                engine.reasoner.reference_delivery = engine.reference_delivery = True
                engine.reasoner.replacement_enabled = engine.replacement_enabled = True
                engine.reasoner.delivery_interval_ms = 20000
                engine.state.language = 'ko' if case[0] == 'ink' else 'en'
                item = option_for(case)
                engine.state.session_brief = dict(prepared_investigations=[item])
                jobs = CoachingJobs(engine)
                self.addCleanup(jobs.close)
                engine.push(event('intro', case[1], role='PARENT', start=1000))
                engine.push(event('heard', case[4][0], start=1400))
                jobs.pump(1501)
                card = engine.state.active_card
                self.assertEqual(card['guidance']['message'], case[3])
                self.assertEqual(card['guidance']['evidence_turn_ids'], ['heard'])
                self.assertEqual(card['prepared_investigation_id'], item['id'])
                self.assertIsNone(jobs.future)

    def test_rich_schema_and_source_bound_reading_with_bilingual_vocabulary(self):
        brief = dict(title='Lunar phases', opening='What would you like to know about lunar phases?')
        readings = preparation_readings(brief)
        fact_id = readings[0]['id']
        self.assertEqual(fact_id, _input(brief, [])['session_brief']['readings'][0]['id'])
        packet = dict(investigations=[])
        for i, approach in enumerate(('FOLLOW', 'CHECK', 'CHANGE')):
            item = option_for(CASES[i]); del item['id']
            item.update(approach=approach, cue_phrases=[], covered_phrases=[], small_hint='Which piece first?',
                        extension='What would change?', leave_to_child='Choose what to compare.',
                        vocabulary=[dict(term_en='orbit', term_ko='궤도', en='An orbit is a path around another object.',
                                         ko='궤도는 다른 천체 주위를 도는 길이야.')],
                        fact_questions=[dict(question='What makes the bright shape look different?', reading_id=fact_id),
                                        dict(question='When did we visit the Moon?', reading_id='invented')])
            item['possibilities'] = [deepcopy(item['possibilities'][0]) for _ in range(3)]
            packet['investigations'].append(item)
        material = material_from_output(packet, readings)
        self.assertEqual(sum(len(o['possibilities']) for o in material), 9)
        self.assertTrue(all([f['reading_id'] for f in o['fact_questions']] == [fact_id] for o in material))
        self.assertEqual(definition_for('What does orbit mean?', material), material[0]['vocabulary'][0]['en'])
        self.assertEqual(definition_for('궤도가 뭐야?', material, 'ko'), material[0]['vocabulary'][0]['ko'])
        engine = ready()
        self.addCleanup(engine.close)
        engine.state.session_brief = dict(brief, prepared_investigations=material)
        engine.push(event('ask', 'What makes the bright shape look different?', start=900))
        shown = _reading_for_discussion(engine, [])
        self.assertEqual(shown, [dict(readings[0], evidence_turn_ids=['ask'])])
        engine.push(event('unrelated', 'When did we visit the Moon?', start=1300))
        self.assertFalse(_reading_for_discussion(engine, []))
        glossary = packet['investigations'][0]['vocabulary']
        current = dict(glossary=glossary, investigations=[{k:v for k,v in r.items() if k!='vocabulary'}
                                                          for r in packet['investigations']])
        with self.assertRaises(ValueError):
            material_from_output(dict(current,glossary=[]), readings)
        updated = material_from_output(current, readings)
        self.assertEqual([o['vocabulary'] for o in updated], [glossary, [], []])

    def test_semantic_similarity_cannot_authorize_reversed_actors_or_reported_speech(self):
        from src.ede.prepared_semantics import eligible_speech, possible_order_conflict
        self.assertFalse(eligible_speech('The first person wants to offer their place.'))
        self.assertFalse(eligible_speech('The chick never followed the duck.'))
        self.assertFalse(eligible_speech('아니, 토끼는 쫓아가지 않았어.'))
        self.assertTrue(possible_order_conflict('The duck followed the chick.', 'The chick followed the duck.'))
        self.assertTrue(possible_order_conflict('여우가 토끼를 따라갔어.', '토끼가 여우를 따라갔어.'))

    def test_prepared_fact_follows_the_question_meaning_and_excludes_topic_only_answers(self):
        engine = ready()
        self.addCleanup(engine.close)
        route = dict(fact_questions=[dict(reading_id='lunar-phases', question='What makes the Moon look different?')])
        engine.state.session_brief = dict(opening='Why do we see lunar phases?', prepared_investigations=[route])
        engine.push(event('q1','How come the Moon looks different?', start=1000))
        self.assertEqual([f['id'] for f in _reading_for_discussion(engine,[])], ['lunar-phases'])
        for n, question in enumerate(['How many lunar phases are there?', 'When do lunar phases change?',
                                      'Why does Earth look different?', "Why doesn't the Moon look different?"]):
            engine.push(event(f'no-{n}',question, start=1500+500*n))
            self.assertEqual(_reading_for_discussion(engine,[]), [])
        engine.state.language = 'ko'
        route['fact_questions'] = [dict(reading_id='lunar-phases', question='달의 모양은 왜 바뀔까?')]
        engine.push(event('ko','어째서 달의 모양은 바뀔까？', start=4000))
        self.assertEqual([f['evidence_turn_ids'] for f in _reading_for_discussion(engine,[])], [['ko']])
        engine.push(event('ko-no','달의 모양은 언제 바뀔까?', start=4500))
        self.assertFalse(_reading_for_discussion(engine,[]))
        route['fact_questions'][0]['question'] = '달 모양이 바뀌는 이유가 뭘까?'
        engine.push(event('ko2','달 모양이 왜 바뀌는 거야?',start=5000))
        self.assertEqual([f['evidence_turn_ids'] for f in _reading_for_discussion(engine,[])], [['ko2']])

    def test_faq_paraphrase_requires_unique_source_role_order_and_quantity(self):
        from src.live_coach_context import _faq_readings
        faq = dict(question='What makes 2 beetles follow the ant?', reading_id='observation')
        brief = dict(prepared_investigations=[dict(fact_questions=[faq])])
        self.assertEqual(_faq_readings(brief,'Why do 2 beetles follow the ant?')[0], {'observation'})
        for words in ['Why do 3 beetles follow the ant?', 'Why does the ant follow 2 beetles?',
                      'Why do 2 moths follow the ant?']:
            self.assertFalse(_faq_readings(brief,words)[0])
        brief['prepared_investigations'][0]['fact_questions'].append(dict(faq,reading_id='another'))
        self.assertFalse(_faq_readings(brief,'How come 2 beetles follow the ant?')[0])


def edge_delivery(generated=None):
    """Drive the live web page using a fresh isolated family per fixture and no network models."""
    from contextlib import ExitStack, closing
    from threading import Thread
    from uuid import uuid4
    from unittest.mock import patch
    from playwright.sync_api import sync_playwright, expect
    from src.ede.guided_reasoner import GuidedReasoner
    from src.family.companion import CompanionPilot
    from src.family.repository import Repository
    from src.family.service import FamilyService
    from src.iphone_experiment import create_server
    from tests.test_fast_live_worklist import Provider
    from tests.test_guided_events import event as wire_turn

    results = []
    with sync_playwright() as pw, closing(pw.chromium.launch(channel='msedge', headless=True)) as browser:
        for case in CASES:
            topic, parent, _, move, positives, *_ = case
            material = [option_for(case)]
            if generated is not None:
                if topic not in generated:
                    continue
                material, matched = generated[topic]
                move, positives = matched['card'], [matched['text']]
            key = uuid4().hex
            provider = Provider()
            with patch('src.ede.guided_reasoner.OpenAIReasoner', return_value=provider):
                reasoner = GuidedReasoner(allow_paid_api=False, fast_live=True, enable_search=False)
            provider.release.set()
            with ExitStack() as stack:
                repo = stack.enter_context(closing(Repository('sqlite:///:memory:', initialize=True)))
                family = stack.enter_context(closing(FamilyService(repo, 'prepared-fixture', reasoner=reasoner)))
                family.onboard(dict(context_consent_active=True, parent_name='Parent', child_name='Child', child_id='c'))
                family.companion = CompanionPilot(family, 'c')
                app = family.rehearsal
                server = stack.enter_context(create_server('127.0.0.1', 0, key, app))
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                stack.callback(thread.join, 3)
                stack.callback(server.shutdown)
                url = f'http://127.0.0.1:{server.server_port}'
                page = stack.enter_context(closing(browser.new_page(viewport=dict(width=1440, height=900))))
                page.goto(url+'/library#local-key='+key)
                page.locator('[data-view="conversation"]').click(timeout=5000)
                page.locator('#topic').fill(parent)
                with page.expect_response('**/start') as started:
                    page.get_by_role('button', name='Start text conversation', exact=True).click()
                sid = started.value.json()['session_id']
                expect(page.locator('#live-coach-root')).to_be_visible()
                with app.engine.lock:
                    app.engine.state.language = 'ko' if topic == 'ink' else 'en'
                    app.engine.state.session_brief = dict(language=app.engine.state.language, title=topic,
                        opening=parent, prepared_investigations=material)
                    app.coaching_jobs.refresh_prepared_investigations()
                if generated is not None:
                    assert app.coaching_jobs.prepared_index_work.result(timeout=30) is not None
                api = pw.request.new_context(base_url=url, extra_http_headers={'X-Agora-Key':key})
                stack.callback(api.dispose)
                for role, words in [('PARENT', parent), ('CHILD', positives[0])]:
                    t = app.now()
                    payload = wire_turn(sid, event_id=role, event_type='TRANSCRIPT_FINAL', turn_id=role,
                        speaker=role, speaker_id=role.lower(), role_source='MANUAL_INPUT', text=words,
                        start_ms=max(0,t-20), end_ms=t, speaker_confidence=1)
                    response = api.post('/events', data=payload)
                    assert response.ok, response.text()
                expect(page.locator('#coaching')).to_contain_text(move, timeout=5000)
                for _ in range(50):
                    rows = [row for row in app.engine.state.display_history
                            if row.get('prepared_investigation_id') in {o['id'] for o in material}
                            and row.get('rendered_at_ms') is not None]
                    if rows:
                        break
                    page.wait_for_timeout(20)
                assert rows and not provider.fast_packets, (topic, rows, provider.fast_packets)
                results.append(dict(topic=topic, card=move, final_to_edge_ack_ms=rows[0]['delivery_timing']['final_to_display_ms']))
    return results


if __name__ == '__main__':
    import sys
    import json
    print(json.dumps(edge_delivery() if '--edge' in sys.argv else measure(passes=100),
                     ensure_ascii=False, indent=2))
