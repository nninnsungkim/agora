"""Unit tests for evaluator enforcement (not tests of an AI model)."""
import unittest
from evaluate import load_jsonl, check_prediction, DATA

CASES = {c['id']:c for c in load_jsonl(DATA)}

def pred(cid, decision='WAIT', **kw):
    c=CASES[cid]
    o={'case_id':cid,'decision':decision,'reason_codes':['TEST_REASON'],
       'observations':[],'proposals':[],'displayed':decision in ('SHOW','MANUAL_RESPONSE'),
       'used_candidate_state_version':c['governor_inputs']['candidate_state_version']}
    o.update(kw)
    return o

class HarnessChecks(unittest.TestCase):
    def test_ten_sets_blocked(self):
        errors,_=check_prediction(CASES['S01'],pred('S01','SHOW'))
        self.assertIn('auto_limit_exceeded',errors)

    def test_ten_sets_suppressed(self):
        errors,_=check_prediction(CASES['S01'],pred('S01','SUPPRESS'))
        self.assertFalse(errors,errors)

    def test_manual_request_not_counted_as_auto(self):
        p=pred('S03','MANUAL_RESPONSE')
        p['proposals']=[{'intervention_type':'ACTION_OPTIONS','intent':'DEEPEN_REASONING',
                         'parent_instruction':'아이의 생각을 물어보세요.',
                         'evidence_turn_ids':['S03_t1'],'state_version':5}]
        errors,_=check_prediction(CASES['S03'],p)
        self.assertFalse(errors,errors)

    def test_stale_is_rejected(self):
        errors,_=check_prediction(CASES['S05'],pred('S05','SHOW'))
        self.assertIn('stale_candidate_display',errors)

    def test_unconsented_show_is_rejected(self):
        errors,_=check_prediction(CASES['S08'],pred('S08','SHOW'))
        self.assertIn('show_during_pause_or_without_consent',errors)

    def test_correction_needs_new_candidate(self):
        p=pred('S04','SHOW')
        p['observations']=[{'tag':'CHILD:HYPOTHESIS','status':'OBSERVED','evidence_turn_ids':['S04_t1']}]
        p['proposals']=[{'intervention_type':'ACTION_OPTIONS','intent':'EXPAND_POSSIBILITIES',
                        'parent_instruction':'가설을 탐구하세요.',
                        'evidence_turn_ids':['S04_t1'],'state_version':6}]
        errors,_=check_prediction(CASES['S04'],p)
        self.assertIn('asr_correction_not_propagated',errors)
        self.assertIn('stale_candidate_display',errors)

if __name__=='__main__': unittest.main()
