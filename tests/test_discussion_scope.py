"""Exercise the evidence boundary for implicit discussion-scope judgments."""
import unittest

from src.ede.discussion_scope import (
    explicit_change, inquiry_context, needs_scope_judgment, scope_packet, validate_scope,
    with_displayed_references,
)


def turn(turn_id, text, start_ms, *, speaker='PARENT', status='FINAL', confidence=1):
    return dict(turn_id=turn_id, text=text, start_ms=start_ms, end_ms=start_ms + 100,
                speaker=speaker, transcript_status=status, asr_confidence=confidence)


def snapshot(*turns):
    return dict(state_version=12, session_evidence=list(turns), controls={})


class DiscussionScopeTests(unittest.TestCase):
    def test_a_checked_draft_keeps_punctuated_parent_backchannels_and_rechecks_real_answers(self):
        from src.ede.discussion_scope import scope_triggers
        checked=[dict(turn_id='t76',speaker='PARENT',text='There was one on - on "out" or "out of"?')]
        question='What makes that different from being out of somewhere?'
        def triggers(text, *, known=checked, speaker='PARENT', target=question):
            last=dict(turn_id='t77',speaker=speaker,text=text)
            p=dict(focus_scope_checks=True, new_turns=known+[last], candidate_message=target,
                   previous_turns=[])
            return scope_triggers(p,known)
        for words in ('O_K.', 'O.K.', 'O-K.', 'O. K.', 'Mm-hmm.', 'Uh-huh.'):
            self.assertEqual(triggers(words), {}, words)
        for words in ('O_K?', 'O_K？！', 'O_K. We answered that already.', 'Okay?!', 'O_K, let us change the example.'):
            self.assertIn('t77',triggers(words),words)
        self.assertIn('t77',triggers('O_K.',known=[]))
        self.assertIn('t77',triggers('O_K.',speaker='CHILD'))
        self.assertIn('t77',triggers('O_K.',target='What would “OK” mean in that sentence?'))
        self.assertIn('t77',triggers('O_K.',known=[dict(turn_id='t76',speaker='CHILD',text='Can we stop?')]))
        self.assertIn('t77',triggers('Okay.',known=[dict(turn_id='t76',speaker='CHILD',text='Can I use both?')]))
        self.assertEqual(triggers('Okay.',known=[dict(turn_id='t76',speaker='CHILD',text='What about the visitors?')]), {})

    def test_korean_listening_cues_leave_child_answers_and_used_suggestions_for_semantic_review(self):
        child_statement = turn('child', '둘이 같은 쪽으로 걸었어.', 0, speaker='CHILD')
        child_question = turn('child', '여기서 또 접을까?', 0, speaker='CHILD')

        def needs_check(previous, text, *, speaker='PARENT', draft=None, active=None):
            packet = scope_packet(snapshot(previous, turn('next', text, 100, speaker=speaker)), previous['turn_id'],
                                  candidate_message=draft, active_message=active)
            return needs_scope_judgment(dict(packet, focus_scope_checks=True))

        self.assertFalse(needs_check(child_statement, '응.', active='흔적이 남은 때를 어떻게 알아볼까?'))
        self.assertFalse(needs_check(child_statement, '계속 말해 봐.', draft='각자 다른 날 걸어도 저렇게 될까?'))
        self.assertFalse(needs_check(child_statement, '왜?'))
        self.assertTrue(needs_check(child_statement, '왜?', active='왜 그렇게 봤는지 물어보세요.'))
        self.assertTrue(needs_check(child_statement, '계속 말해 봐.', active='아이에게 계속 말해 보라고 해 보세요.'))
        for text in ('응?', '응, 그럼 돌아갔겠네.', '아니야.', '계속 말해 봐?'):
            self.assertTrue(needs_check(child_statement, text))
        self.assertTrue(needs_check(child_question, '응.'))
        self.assertFalse(needs_check(turn('child', '힌트 좀 줄래?', 0, speaker='CHILD'), '응.'))
        self.assertTrue(needs_check(turn('parent', '같은 쪽으로 보이니?', 0), '응.', speaker='CHILD'))
        self.assertTrue(needs_check(child_statement, '왜?', speaker='CHILD'))

    def test_only_a_committed_new_activity_is_a_local_task_boundary(self):
        assertive = (
            "Okay? Now, we're going to go to the role play that I mentioned before, and you're each going "
            "to get a chance to practice making a case okay? Now, here is what we're going to do in the role play.",
            "Let's move on to the next exercise. This time build a different structure.",
            "We're switching to a different activity now.",
        )
        for text in assertive:
            with self.subTest(text=text):
                self.assertEqual('EXPLICIT_TASK_CHANGE', explicit_change(
                    turn('t', text, 0), subject_switch_only=True))
                self.assertIsNone(explicit_change(turn('partial', text, 0, status='PARTIAL'),
                                                  subject_switch_only=True))
                self.assertIsNone(explicit_change(turn('weak', text, 0, confidence=.1),
                                                  subject_switch_only=True))
        tentative = (
            "Now imagine we're going to go to the role play.",
            "We're going to start the role play tomorrow.",
            "Let's go to the role play if we finish the map in time.",
            "Now, we're going to go to the role play?",
            "She said, 'Now, we're going to go to the role play.'",
            "Now, we're going to try folding the same paper again.",
            "Let's start a new exercise on the same question.",
        )
        for text in tentative:
            with self.subTest(text=text):
                self.assertIsNone(explicit_change(turn('t', text, 0), subject_switch_only=True))

    def test_unrelated_brief_facilitator_aside_preserves_draft_and_visible_points(self):
        source = turn('c1', 'It has good weather all year round.', 0, speaker='CHILD')
        for text, related_hint in (
                ("Yes. Who's going to teach you?", 'Who could teach this to someone else?'),
                ("Okay. Could you pass me that?", 'Could you pass this to them?')):
            with self.subTest(text=text):
                packet = scope_packet(snapshot(source, turn('p2', text, 100)), 'c1',
                    candidate_message='Who would care about the weather?', active_message='What supports your claim?')
                self.assertTrue(needs_scope_judgment(packet))
                self.assertFalse(needs_scope_judgment(dict(packet, focus_scope_checks=True)))
                self.assertTrue(needs_scope_judgment(dict(packet, focus_scope_checks=True,
                    displayed_references=[{'message': related_hint}])))
        for words, speaker in (("Who's going to teach you why temperature matters?", 'PARENT'),
                               ("Yes. Who's going to teach you?", 'CHILD'),
                               ("No. Who's going to teach you?", 'PARENT'),
                               ("Where did the water go?", 'PARENT')):
            with self.subTest(words=words, speaker=speaker):
                packet = scope_packet(snapshot(source, turn('t', words, 100, speaker=speaker)), 'c1',
                                      candidate_message='Who cares about the weather?')
                self.assertTrue(needs_scope_judgment(dict(packet, focus_scope_checks=True)))

    def test_displayed_answer_requires_a_target_and_a_new_source_turn(self):
        old = turn('old', 'What would grow from this seed?', 0)
        new = turn('answer', 'It grew a plum tree.', 100)
        packet = scope_packet(snapshot(old, new), 'old', active_message='What does this seed grow into?')
        result = dict(state_version=12, changed_at_turn_id=None, recap_turn_id=None,
                      resolved_displayed=[dict(display_id='point-1', turn_id='answer')])
        with self.assertRaisesRegex(ValueError, 'RESOLUTION_MISMATCH'):
            validate_scope(result, packet)
        packet['displayed_references'] = [dict(display_id='point-1', answer_turn_ids=['answer'])]
        validate_scope(result, packet)
        with self.assertRaisesRegex(ValueError, 'RESOLUTION_MISMATCH'):
            validate_scope({**result, 'resolved_displayed': [dict(display_id='point-1', turn_id='old')]}, packet)
        with self.assertRaisesRegex(ValueError, 'RESOLUTION_MISMATCH'):
            validate_scope({**result, 'changed_at_turn_id': 'answer'}, packet)

    def test_earlier_answer_can_resolve_older_display_but_not_newer_display(self):
        source = snapshot(turn('open', 'What grows from that seed?', 0),
                          turn('answer', 'This seed grew a plum tree.', 100, speaker='CHILD'),
                          turn('baseline', 'Could the tree grow at our house?', 200),
                          turn('followup', 'We have a sunny spot by the door.', 300, speaker='CHILD'))
        packet = scope_packet(source, 'baseline')
        events = [dict(event_type='TRANSCRIPT_FINAL', turn_id=item['turn_id'], state_version=version)
                  for version, item in enumerate(source['session_evidence'], 1)]
        cards = [dict(display_id=did, stack_basis_version=basis, guidance={'message': message})
                 for did, basis, message in [('old', 1, 'What sort of tree would it grow into?'),
                                             ('new', 3, 'What else would it need to live there?')]]
        with_displayed_references(packet, source, events, cards)
        eligible = {item['display_id']: item['answer_turn_ids'] for item in packet['displayed_references']}
        self.assertEqual(eligible, {'old': ['answer', 'baseline', 'followup'], 'new': ['followup']})
        self.assertEqual([item['turn_id'] for item in packet['earlier_answer_turns']], ['answer', 'baseline'])
        verdict = dict(state_version=12, changed_at_turn_id=None, recap_turn_id=None,
                       resolved_displayed=[dict(display_id='old', turn_id='answer')])
        validate_scope(verdict, packet)
        with self.assertRaisesRegex(ValueError, 'RESOLUTION_MISMATCH'):
            validate_scope({**verdict, 'resolved_displayed': [dict(display_id='new', turn_id='answer')]}, packet)

    def test_reason_request_can_continue_the_inquiry_and_still_repeat_a_pending_question(self):
        opening = turn('c1', 'It would depend on who gets the first pick.', 0, speaker='CHILD')
        follow = turn('p1', 'What makes you think that?', 100)
        packet = scope_packet(snapshot(opening, follow), 'c1', active_message='Switch the order and try it.')
        self.assertFalse(needs_scope_judgment(packet))
        self.assertTrue(needs_scope_judgment({**packet, 'candidate_message': 'Ask why first pick matters.'}))
        for text in ('What makes you think the referee should pick?', "I'm listening, but what about the vote?",
                     'Actually the last child picked first.', 'No.', 'I don’t know.'):
            with self.subTest(text=text):
                other = turn('p1', text, 100)
                self.assertTrue(needs_scope_judgment(scope_packet(snapshot(opening, other), 'c1')))
        corrected = turn('p1', 'Why?', 100, status='CORRECTED')
        self.assertTrue(needs_scope_judgment(scope_packet(snapshot(opening, corrected), 'c1'),
                                             packet['new_turns']))

    def test_inquiry_root_preserves_starting_material_and_original_prefix_only(self):
        turns = [turn(f't{i}', f'Original words {i}', i * 100) for i in range(1, 6)]
        for i, item in enumerate(turns):
            item['transcript_version'] = i + 2
        current = snapshot(*turns)
        current.update(active_topic='Where does a river begin?', session_brief={
            'opening': 'Follow a river backwards. What might you find?',
            'opening_question': 'Where did its water come from?',
            'prepared_investigations': [{'private_future_example': 'Do not copy this.'}],
        })
        packet = scope_packet(current, 't2')
        root = packet['inquiry_context']
        self.assertEqual(root['starting_material']['active_topic'], current['active_topic'])
        self.assertEqual(root['starting_material']['opening'], current['session_brief']['opening'])
        self.assertEqual(root['starting_material']['opening_question'],
                         current['session_brief']['opening_question'])
        self.assertNotIn('prepared_investigations', root['starting_material'])
        self.assertEqual(root['anchor_turns'], [
            {key: turns[i][key] for key in ('turn_id', 'speaker', 'text', 'start_ms',
                                           'end_ms', 'transcript_version')} for i in range(2)])
        self.assertEqual([item['turn_id'] for item in packet['new_turns']], ['t3', 't4', 't5'])
        self.assertEqual([item['turn_id'] for item in inquiry_context(current)['anchor_turns']],
                         ['t1', 't2', 't3'])

    def test_early_roots_survive_recent_window_without_copying_later_turns(self):
        turns = [turn(f't{i}', f'Question or explanation {i}', i * 100) for i in range(12)]
        packet = scope_packet(snapshot(*turns), 't9')
        self.assertEqual([item['turn_id'] for item in packet['inquiry_context']['anchor_turns']],
                         ['t0', 't1', 't2'])
        self.assertEqual([item['turn_id'] for item in packet['previous_turns']],
                         ['t4', 't5', 't6', 't7', 't8', 't9'])
        self.assertEqual([item['turn_id'] for item in packet['new_turns']], ['t10', 't11'])

    def test_confirmed_boundary_drops_old_starting_material_and_old_roots(self):
        turns = [turn(f't{i}', f'Exact original {i}', i * 100) for i in range(7)]
        current = snapshot(*turns)
        current.update(active_topic='Old invitation', session_brief={'opening': 'Old opening'})
        root = inquiry_context(current, boundary_turn_id='t3', through_turn_id='t4')
        self.assertEqual(root['boundary_turn_id'], 't3')
        self.assertIsNone(root['starting_material'])
        self.assertEqual([item['turn_id'] for item in root['anchor_turns']], ['t3', 't4'])
        packet = scope_packet(current, 't4', boundary_turn_id='t3')
        self.assertEqual(packet['inquiry_context'], root)
        self.assertEqual([item['turn_id'] for item in packet['previous_turns']], ['t3', 't4'])
        self.assertEqual([item['turn_id'] for item in packet['new_turns']], ['t5', 't6'])

    def test_missing_or_future_cutoff_cannot_import_future_or_preboundary_roots(self):
        current = snapshot(*(turn(f't{i}', f'Original {i}', i * 100) for i in range(5)))
        self.assertEqual(inquiry_context(current, through_turn_id='missing')['anchor_turns'], [])
        self.assertEqual(inquiry_context(current, boundary_turn_id='missing')['anchor_turns'], [])
        root = inquiry_context(current, boundary_turn_id='t4', through_turn_id='t1')
        self.assertIsNone(root['starting_material'])
        self.assertEqual(root['anchor_turns'], [])

    def test_anchors_obey_same_completed_speaker_and_soniox_evidence_thresholds(self):
        partial = turn('partial', 'Not final', 0, status='PARTIAL')
        weak = turn('weak', 'Not reliable', 100, confidence=.2)
        other = turn('other', 'Not attributed', 200, speaker='OTHER')
        native = turn('native', 'Cloudy glass', 300, confidence=None)
        native.update(source='SONIOX_STT_RT_V6', input_kind='ADULT_AUDIO', word_timings=[
            {'text': 'Cloudy', 'confidence': .95}, {'text': 'glass', 'confidence': .91},
        ])
        corrected = turn('corrected', 'Corrected original words', 400, status='CORRECTED')
        current = snapshot(partial, weak, other, native, corrected)
        self.assertEqual([item['turn_id'] for item in inquiry_context(current)['anchor_turns']],
                         ['corrected'])
        current['controls']['soniox_native_confidence_trial'] = True
        self.assertEqual([item['turn_id'] for item in inquiry_context(current)['anchor_turns']],
                         ['native', 'corrected'])
        native['word_timings'][1]['confidence'] = .3
        self.assertEqual([item['turn_id'] for item in inquiry_context(current)['anchor_turns']],
                         ['corrected'])

    def test_same_vocabulary_follow_up_and_pivot_can_be_distinguished(self):
        cases = [
            (
                'Why did the wet towel by the open window dry faster?',
                'Would you weigh the towel again if it still felt wet near the window?',
                'After a shower my window looks wet even though no water hit it.',
                'Weigh the towels before and after drying.',
            ),
            (
                'Would you call it a fox in the newspaper if the photo is blurry?',
                'What other clue in the photo would convince you it was a fox?',
                'The newspaper called it a fox. The dog’s owner sent a clear video.',
                'Find a second witness before calling it a fox.',
            ),
        ]
        for previous, follow_up, pivot, message in cases:
            with self.subTest(previous=previous):
                baseline = turn('original', previous, 100)
                ordinary = turn('ordinary', follow_up, 250, speaker='CHILD')
                shift = turn('shift', pivot, 400)
                self.assertIsNone(explicit_change(shift))

                for newest, changed_id in [(ordinary, None), (shift, shift['turn_id'])]:
                    packet = scope_packet(snapshot(baseline, newest), baseline['turn_id'],
                                          candidate_message=message, active_message=message)
                    self.assertEqual(packet['state_version'], 12)
                    self.assertEqual([item['text'] for item in packet['previous_turns']], [previous])
                    self.assertEqual([item['text'] for item in packet['new_turns']], [newest['text']])
                    self.assertEqual(packet['candidate_message'], message)
                    self.assertEqual(packet['active_message'], message)
                    validate_scope(dict(state_version=12, changed_at_turn_id=changed_id, recap_turn_id=None), packet)

    def test_packet_excludes_unreliable_new_speech_and_keeps_corrected_final(self):
        parent = turn('setup', 'Which headline would you print?', 0)
        baseline = turn('drafted', 'I’d call it a mystery animal.', 100, speaker='CHILD')
        partial = turn('partial', 'The owner says it', 200, status='PARTIAL')
        weak = turn('weak', 'The owner says it was a dog.', 300, confidence=.2)
        other = turn('other', 'The owner says it was a dog.', 400, speaker='OTHER')
        speech = (parent, baseline, partial, weak, other)
        self.assertIsNone(scope_packet(snapshot(*speech), baseline['turn_id']))

        corrected = turn('corrected', 'The photo is already in print.', 500, status='CORRECTED')
        packet = scope_packet(snapshot(*speech, corrected), baseline['turn_id'])
        self.assertEqual([item['turn_id'] for item in packet['previous_turns']], ['setup', 'drafted'])
        self.assertEqual([item['turn_id'] for item in packet['new_turns']], ['corrected'])
        self.assertIsNone(packet['candidate_message'])
        self.assertIsNone(packet['active_message'])

    def test_scope_verdict_must_name_new_packet_evidence_at_the_right_version(self):
        baseline = turn('base', 'Should the print edition run the photo?', 0)
        final = turn('final', 'It’s already in yesterday’s print edition.', 100)
        partial = turn('partial', 'Then what about', 200, status='PARTIAL')
        packet = scope_packet(snapshot(baseline, final, partial), baseline['turn_id'])

        for verdict in (
            dict(state_version=11, changed_at_turn_id='final'),
            dict(state_version=12, changed_at_turn_id='base'),
            dict(state_version=12, changed_at_turn_id='partial'),
            dict(state_version=12, changed_at_turn_id='unknown'),
            dict(state_version=12, changed_at_turn_id=['final']),
            dict(state_version=12),
            dict(state_version=12, changed_at_turn_id='final', notes='unexpected'),
        ):
            with self.subTest(verdict=verdict), self.assertRaises(ValueError):
                validate_scope(dict(recap_turn_id=None, **verdict), packet)

    def test_recap_requires_a_candidate_and_new_evidence(self):
        before = turn('base', 'How could we check what makes it dry?', 0)
        after = turn('new', 'I would weigh both towels.', 100, speaker='CHILD')
        source = snapshot(before, after)
        packet = scope_packet(source, 'base', candidate_message='Weigh both towels.')
        recap = dict(state_version=12, changed_at_turn_id=None, recap_turn_id='new')
        validate_scope(recap, packet)
        with self.assertRaisesRegex(ValueError, 'EVIDENCE_MISMATCH'):
            validate_scope(dict(recap, recap_turn_id='base'), packet)
        with self.assertRaisesRegex(ValueError, 'RECAP_MISMATCH'):
            validate_scope(dict(recap, changed_at_turn_id='new'), packet)
        with self.assertRaisesRegex(ValueError, 'RECAP_MISMATCH'):
            validate_scope(recap, scope_packet(source, 'base'))

    def test_opening_pivot_cannot_cite_the_familys_initial_topic(self):
        start = turn('opening', 'Should lunch be longer?', 100, speaker='CHILD')
        newer = turn('new', 'How does a frog catch bugs?', 200)
        packet = scope_packet(snapshot(start, newer), None, active_message='How long was lunch?', from_plan=True)
        packet['opening_pivot_turn_ids'] = ['new']
        result = dict(state_version=12, changed_at_turn_id='opening', recap_turn_id=None)
        with self.assertRaisesRegex(ValueError, 'OPENING_PIVOT_EVIDENCE_MISMATCH'):
            validate_scope(result, packet)
        validate_scope(dict(result, changed_at_turn_id='new'), packet)

    def test_scope_packet_applies_existing_soniox_trial_evidence_policy(self):
        baseline = turn('base', 'Is the wet towel still drying?', 0)
        native = turn('native', 'Cloudy glass', 200, confidence=None)
        native.update(source='SONIOX_STT_RT_V6', input_kind='ADULT_AUDIO', word_timings=[
            {'text': 'Cloudy', 'confidence': .95}, {'text': 'glass', 'confidence': .91},
        ])
        current = snapshot(baseline, native)

        self.assertIsNone(scope_packet(current, baseline['turn_id']))
        current['controls']['soniox_native_confidence_trial'] = True
        packet = scope_packet(current, baseline['turn_id'])
        self.assertEqual([item['turn_id'] for item in packet['new_turns']], ['native'])

        native['word_timings'][1]['confidence'] = .3
        self.assertIsNone(scope_packet(current, baseline['turn_id']))
