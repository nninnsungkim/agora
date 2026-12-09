from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from evaluations.coaching_loop import fast_moments as f


class FixedMomentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = f.load_moments()

    def test_fixed_family_sources_are_distinct_from_tutor_transfer_and_sealed_reserve(self):
        self.assertEqual(len(self.rows), 65)
        family = [r for r in self.rows.values() if r['setting'] == 'family_development']
        self.assertEqual(len(family), 63)
        self.assertFalse(any(r['signal'] in ('quiet_thinking', 'help_requested') for r in family))
        tutor = self.rows['angles-tutor-transfer/124']
        self.assertEqual(tutor['prefix'][0]['turn_id'], 't121')
        self.assertEqual(tutor['prefix'][-1]['text'], 'I think I need some help.')
        younger = self.rows['veggie-patch-family-transfer/5']
        self.assertEqual((younger['setting'], younger['signal']), ('early_childhood_family_transfer','help_requested'))
        self.assertEqual([r['speaker'] for r in younger['prefix']], ['PARENT','CHILD','PARENT','OTHER','CHILD'])
        self.assertTrue(all(r['start_ms'] is None and r['end_ms'] is None for r in younger['prefix']))
        self.assertNotIn('t4', [t['turn_id'] for t in f.capture_fast_packet(younger['prefix'])['session_evidence']])

    def test_live_card_packets_never_get_future_dialogue_or_evaluator_notes(self):
        packets = 0
        with patch('socket.socket.connect', side_effect=AssertionError('Network disabled')):
            for key, row in self.rows.items():
                packet = f.capture_fast_packet(row['prefix'])
                n = int(key.split('/')[1])
                self.assertEqual(row['prefix'][-1]['turn_id'], f't{n}')
                if packet:
                    packets += 1
                    self.assertTrue(all(int(t['turn_id'][1:]) <= n for t in packet['session_evidence']))
                    self.assertNotIn(row['note'], json.dumps(packet))
        self.assertEqual(packets, 64)

    def ballots(self, n):
        selected = [k for k,r in self.rows.items() if r['setting']=='family_development'][:n]
        selected += ['angles-tutor-transfer/124','veggie-patch-family-transfer/5']
        responses = [dict(id=k, prefix_sha256=self.rows[k]['prefix_sha256'], status='WAIT', message=None)
                     for k in selected]
        form = f.quality_ballot(self.rows, responses)
        human = dict(deepcopy(form), rater='test human', rater_kind='HUMAN')
        judge = dict(deepcopy(form), rater='test model', rater_kind='MODEL_JUDGE')
        for i,k in enumerate(selected):
            human['items'][k]['helpful'] = judge['items'][k]['helpful'] = bool(i%2)
        return form,human,judge

    def test_gate_excludes_transfer_and_missing_or_tampered_ratings(self):
        form,human,judge = self.ballots(49)
        result = f.calibrate(form,human,judge)
        self.assertEqual((result['paired_family_moments'], result['paired_transfer_excluded']), (49,2))
        self.assertFalse(result['calibrated_for_this_set'])
        key = next(iter(human['items']))
        human['items'][key]['helpful'] = None
        self.assertEqual(f.calibrate(form,human,judge)['paired_family_moments'], 48)
        judge['items'][key]['decision_sha256'] = 'wrong'
        with self.assertRaises(ValueError):
            f.calibrate(form,human,judge)

    def test_strict_threshold_and_undefined_kappa(self):
        form,human,judge = self.ballots(50)
        self.assertTrue(f.calibrate(form,human,judge)['calibrated_for_this_set'])
        for row in list(judge['items'].values())[:10]:
            row['helpful'] = not row['helpful']
        result = f.calibrate(form,human,judge)
        self.assertEqual(result['cohen_kappa'], .6)
        self.assertFalse(result['calibrated_for_this_set'])
        for ballot in (human,judge):
            for row in ballot['items'].values():
                row['helpful'] = True
        self.assertIsNone(f.calibrate(form,human,judge)['cohen_kappa'])
