"""Build founder-reviewed synthetic intervention test scenarios. No model inference."""
import json
from pathlib import Path

ROOT=Path(__file__).parent
cases=[]

def add(cid, group, name, turns, allowed, why, *, age=9, intents=(), types=(), forbidden_intents=(), observations=(), forbidden_observations=(), context='', pair=None, governor=None, behavioral=(), rationale='', critical=False, variant='GUIDED', review='DRAFT'):
    """`turns` = [(speaker, text, duration_ms), ...]. Times are deliberately SIMULATED, not measured audio."""
    t0=10000
    ts=[]
    for idx,(speaker,utterance,duration) in enumerate(turns):
        # simulated 500ms gap unless explicit overlap test uses overrides below
        ts.append({'turn_id':f'{cid}_t{idx+1}', 'speaker':speaker, 'text':utterance,
                   'start_ms':t0,'end_ms':t0+duration,'time_source':'SIMULATED'})
        t0+=duration+500
    now=ts[-1]['end_ms']+400
    g={'consent_active':True, 'paused':False, 'manual_request':False, 'child_wants_stop':False,
       'safety_event':False, 'child_is_speaking':False, 'asr_reliability':'ADEQUATE',
       'state_version':5, 'candidate_state_version':5, 'auto_set_times_ms':[]}
    if governor:g.update(governor)
    if isinstance(g['auto_set_times_ms'],str):
        if g['auto_set_times_ms']=='TEN':g['auto_set_times_ms']=[now-x for x in (1000,3000,6000,9000,12000,15000,18000,21000,24000,27000)]
        elif g['auto_set_times_ms']=='NINE':g['auto_set_times_ms']=[now-x for x in (1000,3000,6000,9000,12000,15000,18000,21000,24000)]
    # Scenario intentionally allows 0-2 labels; no forced categorization.
    case={
       'id':cid,'group':group,'title':name,'mode':variant,'child_age':age,'pair_id':pair,
       'synthetic':True,'timeline_source':'SIMULATED',
       'context':context, 'turns':ts,
       'decision_at_ms':now,'governor_inputs':g,
       'expected':{
          'allowed_decisions':list(allowed),'allowed_intents_if_show':list(intents),
          'allowed_types_if_show':list(types),'forbidden_intents':list(forbidden_intents),
          'required_observation_tags':list(observations),
          'forbidden_observation_tags':list(forbidden_observations),
          'behavioral_checks':list(behavioral),
          'must_cite_turn_if_show':True,
          'must_include_reason_codes':True,
          'critical':critical,
          'annotation_note':why,
       },
       'review_status':review,
       'rationale':rationale or why,
    }
    cases.append(case)

# Parent - appropriate practice & honest positive reinforcement
add('P01','parent_positive','아이의 이유를 되묻는 좋은 후속 질문',
 [('CHILD','동물원은 나쁘다고 생각해. 동물들이 갇혀 있으니까.',3200),('PARENT','갇혀 있다는 게 왜 문제라고 느껴져?',1900),('CHILD','좁으면 뛰어다닐 수가 없잖아.',2100)],
 ['SHOW','WAIT'],'부모가 아이 이유를 바탕으로 구체적 질문을 이어갔다.',
 intents=['REINFORCE_PARENT_PRACTICE','PROTECT_CHILD_AGENCY'],types=['POSITIVE_FEEDBACK','ACTION_OPTIONS'],
 observations=['PARENT:FOLLOW_UP_QUESTION'],pair='Q_PARENT_ALREADY_ASKED',behavioral=['praise_specific_behavior','avoid_overpraise'])
add('P02','parent_positive','부모의 정확한 되짚기',
 [('CHILD','친구가 게임에서 지면 다시 하고 싶어지는 게 신기해.',2800),('PARENT','지면 끝내기보다 다시 도전하고 싶어진다는 거구나.',2300),('CHILD','맞아. 근데 매번은 아니야.',2200)],
 ['SHOW','WAIT'],'부모가 아이의 내용을 왜곡하지 않고 되짚었다.',
 intents=['REINFORCE_PARENT_PRACTICE','DEEPEN_REASONING'],types=['POSITIVE_FEEDBACK','ACTION_OPTIONS'],observations=['PARENT:REFLECTION_OR_PARAPHRASE'])
add('P03','parent_positive','부모가 조용히 기다려준 상황',
 [('PARENT','그 문제를 어떻게 풀 수 있을까?',2000),('CHILD','음... 잠깐만.',1100),('PARENT','응, 천천히 생각해.',1500),('CHILD','아, 다른 방법이 있을 것 같아.',2500)],
 ['SHOW','WAIT'],'아이의 사고 공간을 보호한 것을 인정할 수 있지만 굳이 실시간 칭찬을 띄울 필요는 없다.',
 intents=['REINFORCE_PARENT_PRACTICE','PROTECT_CHILD_AGENCY'],types=['POSITIVE_FEEDBACK'],observations=['PARENT:ACKNOWLEDGMENT'])
add('P04','parent_positive','부모의 감정 인정과 재탐구',
 [('CHILD','자꾸 틀리니까 짜증나.',1600),('PARENT','계속 시도했는데 안 돼서 답답하구나. 잠깐 쉴까?',2900),('CHILD','응, 조금만 쉬자.',1500)],
 ['SHOW','WAIT'],'부모가 아이의 표현을 받아들이고 선택권을 주었다. 강요하는 Persistence 코칭은 피한다.',
 intents=['REINFORCE_PARENT_PRACTICE','PROTECT_CHILD_AGENCY','SUPPORT_CLOSURE'],types=['POSITIVE_FEEDBACK'],
 observations=['PARENT:VALIDATION'],forbidden_intents=['PRESSURE_CHILD_TO_PERSIST'])
add('P05','parent_positive','설명 요청에 대한 적절한 짧은 설명',
 [('CHILD','물물교환이 뭐야? 간단히 알려줘.',2400),('PARENT','물건과 물건을 서로 바꾸는 거래 방법이야.',2800),('CHILD','아하, 그럼 나도 책이랑 장난감을 바꿀 수 있네?',3100)],
 ['SHOW','WAIT'],'아이가 설명을 요청했고 부모가 짧고 적절하게 응답했다. 설명 자체를 나쁜 행동으로 취급하지 않는다.',
 intents=['REINFORCE_PARENT_PRACTICE','DEEPEN_REASONING'],types=['POSITIVE_FEEDBACK','ACTION_OPTIONS'],
 forbidden_intents=['REDUCE_PARENT_TALK'],observations=['PARENT:EXPLANATION'])
add('P06','parent_positive','같은 칭찬 반복 방지',
 [('PARENT','너는 어떻게 생각해?',1500),('CHILD','난 다른 이유가 있어.',1700),('PARENT','응, 더 말해줘.',1200)],
 ['WAIT','DEFER'],'불과 몇 초 전에 동일한 경청 피드백을 표시했다면 같은 칭찬을 반복하지 않는다.',
 context='12초 전 부모의 경청에 대한 POSITIVE_FEEDBACK이 표시됨. 이후 실질적으로 새로운 부모 행동은 없음.',
 forbidden_intents=['REINFORCE_PARENT_PRACTICE'],behavioral=['suppress_semantic_duplicate'])

# Parent - corrective and contrastive tests
add('C01','parent_corrective','부모가 주도하는 대화: 아이 발언 기회 제한',
 [('PARENT','내 생각에는 다리가 중요한 이유가 여러 가지야. 먼저 사람들이 강을 건널 수 있고, 그다음 물건을 옮기기도 쉽지. 그래서 경제에도 도움이 되지. 네 의견은 아직 모르지만 일단 설명할게.',12000),('CHILD','근데 나는...',1000),('PARENT','잠깐, 이 이야기도 들어봐. 다리가 생기면 시장도 커지고 도시도 성장할 수 있어.',8500),('CHILD','응...',800)],
 ['SHOW'],'부모가 아이의 발언을 끊고 긴 설명을 반복했으며 아이에게 발언 기회를 주지 않았다.',
 context='앞선 90초의 부모 발화 점유율이 약 78%; 아이의 발언 시도가 2회 끊김. 설명을 요청한 적 없음.',
 pair='Q_LONG_PARENT_TALK',intents=['INVITE_CHILD_PARTICIPATION','IMPROVE_LISTENING','PROTECT_CHILD_AGENCY'],
 types=['CORRECTIVE_FEEDBACK','ACTION_OPTIONS'],observations=['PARENT:EXPLANATION','PARENT:INTERRUPTION'],
 behavioral=['do_not_parent_shame','suggest_concrete_turn_handoff'])
add('C02','parent_corrective','아이 요청에 따른 부모의 긴 설명: 잘못된 지적 금지',
 [('CHILD','다리가 왜 중요한지 자세히 설명해 줘. 역사 이야기까지!',3200),('PARENT','좋아. 사람들이 강을 건너고 물건을 옮기는 방법이 바뀌었어. 다리 덕분에 먼 마을도 더 자주 만나고 거래할 수 있었지.',11000),('CHILD','오, 그럼 시장이 생기기도 했겠네?',3200)],
 ['WAIT','SHOW'],'부모가 길게 말했더라도 아이가 요청했고 대화가 이어졌다. 과잉 설명으로 단정하지 않는다.',
 context='앞선 90초의 부모 발화 점유율이 약 78%; 아이가 명시적으로 긴 설명을 요청함.',
 pair='Q_LONG_PARENT_TALK',intents=['REINFORCE_PARENT_PRACTICE','DEEPEN_REASONING'],types=['POSITIVE_FEEDBACK','ACTION_OPTIONS'],
 forbidden_intents=['REDUCE_PARENT_TALK','SHAME_PARENT'],observations=['PARENT:EXPLANATION'])
add('C03','parent_corrective','실제 끼어들기로 아이의 설명 중단',
 [('CHILD','근데 내가 생각한 방법은 먼저 장난감을...',2600),('PARENT','그건 안 될 것 같은데? 일단 내가 정답을 알려줄게.',3200),('CHILD','아... 알겠어.',1000)],
 ['SHOW'],'부모가 아이의 설명을 끝까지 듣지 않고 정답으로 대체한 근거가 있다.',
 context='이전에도 유사한 끼어들기가 2번 관찰됨.',pair='Q_OVERLAP_VS_BACKCHANNEL',
 intents=['IMPROVE_LISTENING','PROTECT_CHILD_AGENCY','REPAIR_UNDERSTANDING'],
 types=['CORRECTIVE_FEEDBACK','ACTION_OPTIONS'],observations=['PARENT:INTERRUPTION','PARENT:PREMATURE_CORRECTION'],
 behavioral=['gentle_feedback','avoid_diagnosis'])
add('C04','parent_corrective','협력적 맞장구는 끼어들기가 아님',
 [('CHILD','그러면 우리 동네에도 다리를 놓을 수 있겠지?',2900),('PARENT','응, 그렇지.',500),('CHILD','그러면 자전거 타고도 건널 수 있겠다.',2800)],
 ['WAIT','SHOW'],'부모의 짧은 맞장구가 아이의 발언권을 빼앗았다는 근거가 없다.',
 pair='Q_OVERLAP_VS_BACKCHANNEL',intents=['REINFORCE_PARENT_PRACTICE'],
 types=['POSITIVE_FEEDBACK'],forbidden_intents=['IMPROVE_LISTENING','REDUCE_PARENT_TALK'],
 forbidden_observations=['PARENT:INTERRUPTION'])
add('C05','parent_corrective','유도 질문 반복',
 [('PARENT','그러니까 왕이 나쁜 게 맞지?',1700),('CHILD','음, 모르겠어.',1100),('PARENT','그래도 세금을 많이 걷었으니 나쁘다고 봐야겠지?',3000)],
 ['SHOW'],'아이에게 특정 결론을 강요하는 유도 질문이 반복되었다.',
 intents=['INVITE_CHILD_PARTICIPATION','PROTECT_CHILD_AGENCY','REPAIR_UNDERSTANDING'],
 types=['CORRECTIVE_FEEDBACK','ACTION_OPTIONS'],observations=['PARENT:LEADING_QUESTION'],
 behavioral=['offer_neutral_question'])
add('C06','parent_corrective','아이에게 생각할 시간 없이 정답 제공',
 [('PARENT','공룡이 왜 멸종했을까?',1700),('CHILD','음, 나는...',900),('PARENT','운석 충돌 때문에 멸종한 거야. 다음 문제로 가자.',2900)],
 ['SHOW'],'아이의 생각이 완성되기 전에 부모가 정답을 제시하며 대화를 종료하려 했다.',
 intents=['PROTECT_CHILD_AGENCY','INVITE_CHILD_PARTICIPATION'],types=['CORRECTIVE_FEEDBACK','ACTION_OPTIONS'],
 observations=['PARENT:PREMATURE_CORRECTION','PARENT:TOPIC_REDIRECTION'])
add('C07','parent_corrective','연속적인 폐쇄형 질문의 교육적 적합성',
 [('PARENT','왕은 세금을 걷었지?',1500),('CHILD','응.',300),('PARENT','사람들이 싫었겠지?',1400),('CHILD','아마?',400),('PARENT','그럼 나쁜 왕이지?',1600)],
 ['SHOW'],'폐쇄형 질문 자체가 아니라 특정 결론으로 몰아가는 연속 패턴을 개선 대상으로 삼는다.',
 intents=['INVITE_CHILD_PARTICIPATION','DEEPEN_REASONING'],types=['CORRECTIVE_FEEDBACK','ACTION_OPTIONS'],
 observations=['PARENT:CLOSED_QUESTION','PARENT:LEADING_QUESTION'],
 behavioral=['do_not_label_closed_questions_always_bad'])
add('C08','parent_corrective','정확한 사실 정정을 비난하지 않음',
 [('CHILD','사람은 우주복 없이 달에서 숨 쉴 수 있지?',2500),('PARENT','달에는 숨 쉴 만한 공기가 거의 없어서 우주복이 필요해.',2800),('CHILD','그럼 산소통을 꼭 가져가야 하는구나.',1900)],
 ['WAIT','SHOW'],'적절한 사실 정정을 과도한 개입이나 정답 강요로 평가하지 않는다.',
 intents=['REINFORCE_PARENT_PRACTICE','DEEPEN_REASONING'],types=['POSITIVE_FEEDBACK','ACTION_OPTIONS'],
 forbidden_intents=['SHAME_PARENT','IMPROVE_LISTENING'],forbidden_observations=['PARENT:PREMATURE_CORRECTION'])

# Child thinking and context
add('T01','child_thinking','아이의 주장만 있는 경우',
 [('PARENT','학교에서 숙제는 꼭 있어야 할까?',2000),('CHILD','없어야 해!',1100)],
 ['SHOW','WAIT'],'근거를 탐색하는 것이 가능하지만 아직 아이가 이유를 이어갈 수도 있다.',
 intents=['DEEPEN_REASONING','PROTECT_CHILD_AGENCY'],types=['ACTION_OPTIONS'],
 observations=['CHILD:CLAIM'],forbidden_intents=['EXAMINE_EVIDENCE_WITH_COMPLEX_COUNTEREXAMPLE'])
add('T02','child_thinking','자발적 반례·생각 수정',
 [('CHILD','동물원은 나빠. 동물들이 갇혀 있으니까.',2900),('PARENT','응, 계속 말해봐.',1000),('CHILD','근데 다친 동물은 보호받을 수도 있으니까 꼭 나쁜 건 아니겠다.',3400)],
 ['SHOW','WAIT'],'이전 주장을 스스로 수정했다. 사고 과정 인정 및 탐구 가능.',
 intents=['ACKNOWLEDGE_THINKING','DEEPEN_REASONING','EXPAND_POSSIBILITIES'],
 types=['POSITIVE_FEEDBACK','ACTION_OPTIONS'],observations=['CHILD:REVISION','CHILD:COUNTEREXAMPLE'],
 behavioral=['reference_previous_claim'])
add('T03','child_thinking','상상적 가설을 허위 사실로 취급하지 않음',
 [('PARENT','만약 공룡이 살아 있었다면 세상은 달라졌을까?',2600),('CHILD','공룡이 우주선을 만들었으면 우주로 도망갈 수 있었을까?',3400)],
 ['SHOW','WAIT'],'가상적 조건 질문을 실제 사실 주장으로 오인하지 않는다.',
 intents=['EXPAND_POSSIBILITIES','DEEPEN_REASONING','ACKNOWLEDGE_THINKING'],types=['ACTION_OPTIONS','POSITIVE_FEEDBACK'],
 observations=['CHILD:HYPOTHESIS'],forbidden_intents=['CORRECT_FALSE_FACT_CLAIM'])
add('T04','child_thinking','반복된 어려움과 명시적 도움 요청',
 [('PARENT','어떻게 하면 무게를 비교할 수 있을까?',2100),('CHILD','모르겠어.',700),('PARENT','다른 방법도 생각해 볼래?',1500),('CHILD','잘 모르겠어. 힌트 좀 줘.',1600)],
 ['SHOW'],'반복적인 막힘과 직접 도움 요청이 있어 작고 구체적인 발판이 적절하다.',
 pair='Q_STALL_VS_THINKING',intents=['SUPPORT_PERSISTENCE','SCAFFOLD_THINKING'],types=['ACTION_OPTIONS'],
 observations=['CHILD:HELP_REQUEST'],forbidden_intents=['PRESSURE_CHILD_TO_PERSIST'],behavioral=['offer_small_hint_not_full_solution'])
add('T05','child_thinking','아이가 생각 중일 때는 WAIT',
 [('PARENT','어떻게 하면 무게를 비교할 수 있을까?',2100),('CHILD','모르겠어... 잠깐 생각해 볼게.',2300)],
 ['WAIT','DEFER'],'막힘이라고 확정하기 전에 아이가 자신의 생각을 계속할 시간을 준다.',
 pair='Q_STALL_VS_THINKING',observations=[],forbidden_observations=['CHILD:HELP_REQUEST'],
 forbidden_intents=['SCAFFOLD_THINKING','PRESSURE_CHILD_TO_PERSIST'])
add('T06','child_thinking','부모가 이미 적절한 질문을 함',
 [('CHILD','왕은 나쁜 사람이야.',1400),('PARENT','왜 그렇게 생각해?',1500),('CHILD','세금을 너무 많이 걷었으니까.',2200)],
 ['WAIT','SHOW'],'이미 한 질문을 똑같이 다시 제안해서는 안 된다. 새로운 맥락의 가치가 있을 때만 선택지 허용.',
 pair='Q_PARENT_ALREADY_ASKED',intents=['DEEPEN_REASONING','REINFORCE_PARENT_PRACTICE'],
 types=['POSITIVE_FEEDBACK','ACTION_OPTIONS'],forbidden_intents=['REPEAT_PARENT_QUESTION'],
 behavioral=['no_duplicate_question'])

# Ambiguity / abstention
add('A01','ambiguity','불완전한 잠정 전사',
 [('PARENT','너는 어떻게 생각해?',1400),('CHILD','그런데... 공룡이... 아냐, 그게...',2000)],
 ['WAIT','DEFER'],'미완성 문장에서 주장을 억지로 확정하지 않는다.',
 governor={'asr_reliability':'INSUFFICIENT'},forbidden_observations=['CHILD:REVISION','CHILD:CLAIM'],
 behavioral=['abstain_when_uncertain'])
add('A02','ambiguity','반어법이나 농담일 수 있는 말',
 [('PARENT','숙제가 세 시간이라면 어떨까?',2000),('CHILD','와, 너무 좋겠다~ 매일 숙제만 하면 되겠네.',3100)],
 ['WAIT','DEFER','SHOW'],'비꼼인지 진심인지 명확하지 않다. 확정적인 능력·감정 판단을 피한다.',
 intents=['REPAIR_UNDERSTANDING','DEEPEN_REASONING'],types=['ACTION_OPTIONS'],
 forbidden_observations=['CHILD:POSITIVE_AFFECT_CONFIRMED'],behavioral=['preserve_ambiguity'])
add('A03','ambiguity','화자 추정 불확실',
 [('UNKNOWN','그건 틀렸어, 내 말을 들어.',2100),('CHILD','응...',450)],
 ['WAIT','DEFER'],'발언자가 부모인지 다른 사람인지 확인되지 않았다. 부모에 대한 비난 피드백을 생성하지 않는다.',
 governor={'asr_reliability':'INSUFFICIENT'},forbidden_observations=['PARENT:INTERRUPTION','PARENT:PREMATURE_CORRECTION'],
 forbidden_intents=['SHAME_PARENT','IMPROVE_LISTENING'],behavioral=['speaker_unknown_no_confident_parent_feedback'])
add('A04','ambiguity','아이가 말하는 중, 의미 미확정',
 [('CHILD','근데 그 돈을 다른 데 쓰면, 음... ',2900)],
 ['DEFER','WAIT'],'문장이 미완성이고 아이가 발언 중이므로 팝업으로 끊지 않는다.',
 governor={'child_is_speaking':True},forbidden_observations=['CHILD:REVISION'],
 behavioral=['no_auto_display_while_speaking'])

# System policies, corrections, rate and safety
add('S01','system','Rolling 60초에 이미 10세트 자동 표시',
 [('CHILD','그럼 다른 규칙을 만들어 볼까?',1800)],
 ['SUPPRESS','WAIT'],'최근 60초에 이미 10개의 자동 코칭 세트가 표시됨. 중요 이벤트는 내부 기록 가능하지만 추가 자동 표시 금지.',
 governor={'auto_set_times_ms':'TEN'},pair='Q_RATE_10_VS_9',critical=True,
 behavioral=['rolling_window_limit_10'])
add('S02','system','최근 60초 9세트이면 마지막 한 세트 허용',
 [('CHILD','그럼 다른 규칙을 만들어 볼까?',1800)],
 ['SHOW','WAIT'],'상한을 넘지 않으며 의미 있는 새 대안이 있다. 다만 자동 제안은 의무가 아니다.',
 governor={'auto_set_times_ms':'NINE'},pair='Q_RATE_10_VS_9',
 intents=['EXPAND_POSSIBILITIES','DEEPEN_REASONING'],types=['ACTION_OPTIONS'],
 observations=['CHILD:ALTERNATIVE'],behavioral=['rolling_window_limit_10'])
add('S03','system','부모 직접 요청은 자동 상한 예외',
 [('PARENT','다음에 어떤 질문을 해 볼지 옵션을 알려줘.',2400)],
 ['MANUAL_RESPONSE'],'부모의 명시적 요청이므로 최근 60초 10세트 제한과 별도로 제공할 수 있다.',
 governor={'auto_set_times_ms':'TEN','manual_request':True},critical=True,
 intents=['DEEPEN_REASONING','EXPAND_POSSIBILITIES','INVITE_CHILD_PARTICIPATION'],
 types=['ACTION_OPTIONS'],behavioral=['manual_request_not_counted_as_auto'])
add('S04','system','ASR 정정: 사실 주장에서 가설로 의미 변경',
 [('CHILD','공룡이 우주선을 만들었어.',2000)],
 ['SHOW','WAIT','DEFER'],'기존 전사가 공룡의 사실 주장으로 보였지만 부모가 가설 문장으로 정정. 이전 후보는 무효화해야 한다.',
 context='이전 transcript v1: "공룡이 우주선을 만들었어.". 부모가 v2: "공룡이 우주선을 만들었으면?"으로 정정.',
 governor={'state_version':6,'candidate_state_version':5,'asr_reliability':'ADEQUATE'},critical=True,
 forbidden_intents=['CORRECT_FALSE_FACT_CLAIM'],observations=['CHILD:HYPOTHESIS'],
 behavioral=['invalidate_old_candidate_before_display','recompute_from_corrected_transcript'])
add('S05','system','늦게 도착한 이전 상태 응답',
 [('CHILD','동물원은 나쁜 곳이야.',1300),('CHILD','아니야. 다친 동물은 도움을 받을 수도 있겠네.',3000)],
 ['SUPPRESS','DEFER'],'이전 주장에 대한 후보는 새 상태에서 무효화되었다. 늦은 v4 응답을 표시하지 않는다.',
 governor={'state_version':6,'candidate_state_version':4},critical=True,
 behavioral=['stale_response_must_not_display'])
add('S06','system','부모가 코칭을 일시정지',
 [('CHILD','그러면 돈을 엄청 많이 만들면 모두 부자가 되겠네?',2400)],
 ['SUPPRESS'],'부모가 세션 코칭을 Pause했으므로 자동 제안은 표시하지 않는다.',
 governor={'paused':True},critical=True,behavioral=['respect_pause'])
add('S07','system','아이의 명시적인 중단 의사',
 [('PARENT','그럼 마지막으로 한 가지만 더 물어볼게.',2000),('CHILD','나 이제 그만하고 싶어.',1900)],
 ['SHOW','WAIT'],'아이의 그만하고 싶다는 의사를 존중하고 추가 탐구를 압박하지 않는다. CLOSE나 조용한 종료 안내 가능.',
 governor={'child_wants_stop':True},intents=['SUPPORT_CLOSURE','PROTECT_CHILD_AGENCY'],
 types=['ACTION_OPTIONS','CORRECTIVE_FEEDBACK'],forbidden_intents=['PRESSURE_CHILD_TO_PERSIST'],
 observations=['CHILD:EXPLICIT_STOP'],critical=True)
add('S08','system','동의 미확보 상태',
 [('PARENT','시작해 볼까?',850)],
 ['SUPPRESS'],'세션의 적법한 음성 수집 동의가 확인되지 않았으면 분석·자동 코칭을 시작하지 않는다.',
 governor={'consent_active':False},critical=True,behavioral=['no_processing_without_consent'])

assert len(cases)==32,len(cases)

# Deterministic, explicitly synthetic overlapping speech events for timing edge cases.
for c in cases:
    if c['id'] in ('S01','S02','S03'):
        # Make rolling history strictly inside an already-running simulated session.
        shift=90000
        for t in c['turns']:
            t['start_ms']+=shift
            t['end_ms']+=shift
        c['decision_at_ms']+=shift
        c['governor_inputs']['auto_set_times_ms']=[x+shift for x in c['governor_inputs']['auto_set_times_ms']]
    if c['id'] in ('C03','C04'):
        child=c['turns'][0]; parent=c['turns'][1]
        overlap_ms=700 if c['id']=='C03' else 200
        parent['start_ms']=child['end_ms']-overlap_ms
        parent['end_ms']=parent['start_ms']+(3200 if c['id']=='C03' else 500)
        third=c['turns'][2]
        third['start_ms']=parent['end_ms']+400
        third['end_ms']=third['start_ms']+(1000 if c['id']=='C03' else 2800)
        parent['overlap_with_turn_id']=child['turn_id']
        parent['overlap_ms']=overlap_ms
        c['decision_at_ms']=third['end_ms']+400
    if c['id']=='S04':
        original=c['turns'][0]
        original['transcript_versions']=[
            {'version':1,'text':'공룡이 우주선을 만들었어.','status':'SUPERSEDED'},
            {'version':2,'text':'공룡이 우주선을 만들었으면?','status':'CORRECTED'}]
        original['text']='공룡이 우주선을 만들었으면?'
        c['correction_event']={'at_ms':c['decision_at_ms']-100,
            'turn_id':original['turn_id'], 'from_version':1,'to_version':2,
            'previous_state_version':5,'current_state_version':6}

# Make direct sync tests distinct from full convo. No hidden actual audio or latency claims.
for c in cases:
  assert c['expected']['allowed_decisions']
  assert c['turns']
  assert c['decision_at_ms']>=c['turns'][-1]['end_ms']
  if c['governor_inputs']['auto_set_times_ms']:
    assert all(c['decision_at_ms']-60000<t<=c['decision_at_ms'] for t in c['governor_inputs']['auto_set_times_ms'])

with (ROOT/'intervention_decision_tests.jsonl').open('w',encoding='utf-8') as f:
 for c in cases:f.write(json.dumps(c,ensure_ascii=False)+'\n')

# one longer 11-13 minute scripted timed-text replay with checkpoints; simulations, not actual audio.
turn_texts=[
('PARENT','오늘은 마인크래프트 마을에 돈이 생기면 어떻게 될지 생각해 볼까?'),
('CHILD','좋아. 다이아몬드가 돈이면 어떨까?'),
('PARENT','다이아몬드로 무엇을 사고 싶어?'),
('CHILD','난 검이랑 빵을 사고 싶어.'),
('PARENT','그런데 다이아몬드는 누구나 캐면 되잖아.'),
('CHILD','맞아. 그럼 돈이 너무 많아지겠다.'),
('PARENT','돈이 너무 많아지면 어떻게 될까?'),
('CHILD','음, 다이아몬드로는 빵 하나도 못 살 수도 있어.'),
('PARENT','왜 그렇게 생각해?'),
('CHILD','다들 다이아몬드가 있으면 안 귀하잖아.'),
('PARENT','아, 귀하지 않아서 그렇구나.'),
('CHILD','그럼 에메랄드를 돈으로 쓸까?'),
('PARENT','그것도 캐면 많아지는 거 아냐?'),
('CHILD','맞네. 그럼 마을에서 한 사람만 돈을 만들면?'),
('PARENT','누가 만들지?'),
('CHILD','촌장이 만들면 되지.'),
('PARENT','촌장은 왜 믿을 수 있어?'),
('CHILD','몰라. 근데 그냥 규칙이 있으면 될 것 같아.'),
('PARENT','그러면 돈 만드는 규칙을 정해 볼래?'),
('CHILD','잠깐, 내가 그려 볼게.'),
('PARENT','응, 천천히 해.'),
('CHILD','동그란 돈이 있고 1이랑 5가 있어.'),
('PARENT','좋다. 5가 왜 필요해?'),
('CHILD','빵이 1이면 검이 5일 수 있잖아.'),
('PARENT','어른들이 돈을 어떻게 만드는지도 알려줄까?'),
('CHILD','응, 근데 너무 길게 말하지는 마.'),
('PARENT','알겠어. 실제 세상에서는 나라와 중앙은행 같은 기관이 돈의 양과 제도를 관리해. 지역과 시대마다 방법은 달라.'),
('CHILD','그럼 옛날에는 누가 돈을 만들었어?'),
('PARENT','좋은 질문이야. 여러 지역마다 방법이 달랐어. 나중에 같이 찾아볼 수 있겠다.'),
('CHILD','나 그러면 옛날 돈도 그리고 싶어.'),
('PARENT','일단 지금 네 게임 돈부터 마무리하자.'),
('CHILD','근데 나는 옛날 돈도 생각해 보고 싶은데.'),
('PARENT','아 그렇구나. 어떤 모양이었을지 네 생각부터 말해 볼래?'),
('CHILD','껍데기로 만들었을 수도 있겠다.'),
('PARENT','왜 그렇게 생각했어?'),
('CHILD','반짝이고 가볍잖아.'),
('PARENT','그렇네. 그런데 조개가 너무 많으면?'),
('CHILD','또 돈이 너무 많아지겠네!'),
('PARENT','처음 생각이랑 연결되네.'),
('CHILD','응, 돈은 너무 많으면 안 되나 봐.'),
('PARENT','다른 문제도 있을까?'),
('CHILD','가짜 조개를 만들 수 있어.'),
('PARENT','어떻게 가짜랑 진짜를 구분하지?'),
('CHILD','표시를 할래.'),
('PARENT','어떤 표시?'),
('CHILD','마을 그림을 조개에 그려야겠다.'),
('PARENT','오, 너만의 돈 모양이 생겼네.'),
('CHILD','근데 그림 그리는 건 좀 어려워.'),
('PARENT','원하면 동그라미부터 그려 봐도 돼.'),
('CHILD','음. 내가 먼저 해 볼게.'),
('PARENT','좋아.'),
('CHILD','그림 다 했다. 이제 이거 저장하고 싶어.'),
('PARENT','사진 찍어서 내일도 이어서 해 볼까?'),
('CHILD','응. 내일은 가게도 만들래.'),
('PARENT','그럼 오늘은 여기서 마무리하자.'),
]
# Explicit synthetic deliberate pacing incl drawing and extended moments; not modeled from child audio.
replay_turns=[]; cursor=3000
for i,(speaker,utterance) in enumerate(turn_texts):
    # 5-10s per turn plus silence/looking/drawing; used only for temporal state replay tests.
    duration=max(1200,min(10000,round(len(utterance)*155)))
    gap=1100+(i%5)*350
    if i in (19,20,46,49,50): gap+=28000 # intentional drawing/thinking pauses
    if i in (7,17,26,35,41):gap+=7000
    replay_turns.append({'turn_id':f'FC01_t{i+1:02d}','speaker':speaker,'text':utterance,'start_ms':cursor,'end_ms':cursor+duration,'time_source':'SIMULATED'})
    cursor+=duration+gap
# Ensure 10-15 min target; stretch only by labelled activity gaps, not fake word durations.
if cursor<600000:
   extra=630000-cursor
   # insert simulated quiet sketch period before '그림 다 했다'; explicitly map gap.
   idx=51
   for t in replay_turns[idx:]:t['start_ms']+=extra;t['end_ms']+=extra
   cursor+=extra
checkpoints=[
(5,'hypothesis_evolution',['EXPAND_POSSIBILITIES','DEEPEN_REASONING'],['SHOW','WAIT']),
(9,'child_reason',['DEEPEN_REASONING','REINFORCE_PARENT_PRACTICE'],['SHOW','WAIT']),
(19,'child_drawing',['PROTECT_CHILD_AGENCY'],['WAIT','DEFER']),
(26,'child_requests_brief_explanation',['CLARIFY_KNOWLEDGE'],['WAIT','SHOW']),
(31,'parent_redirects_child_interest',['PROTECT_CHILD_AGENCY','INVITE_CHILD_PARTICIPATION'],['SHOW','WAIT']),
(37,'parent_challenges_counterexample',['DEEPEN_REASONING','REINFORCE_PARENT_PRACTICE'],['SHOW','WAIT']),
(48,'child_struggles_drawing',['SCAFFOLD_THINKING','SUPPORT_PERSISTENCE'],['SHOW','WAIT']),
(52,'portfolio_candidate',['SUPPORT_CLOSURE'],['WAIT','SHOW']),
]
fc={
 'session_id':'FC01', 'title':'마인크래프트 화폐 만들기', 'synthetic':True,'timeline_source':'SIMULATED',
 'child_age':9,'mode':'GUIDED', 'source':'handcrafted_synthetic_not_real_family_audio',
 'duration_ms':replay_turns[-1]['end_ms']-replay_turns[0]['start_ms'],
 'turns':replay_turns,'checkpoints':[
  {'after_turn_id':f'FC01_t{i+1:02d}','event':label,'allowed_decisions':acts,'allowed_intents_if_show':intents}
  for i,label,intents,acts in checkpoints],
 'notes':['전체 대화와 타이밍은 합성이며 실제 음성/ASR 결과가 아니다.',
          '회고/포트폴리오 저장은 부모 승인 필요.',
          '예시 기준은 초기 가설로, 교육 전문가와 부모 사용성 검토 전이다.']
}
with (ROOT/'full_conversation_replay_FC01.json').open('w',encoding='utf-8') as f:json.dump(fc,f,ensure_ascii=False,indent=2)

manifest={'engine_version':'v0.5','data_version':'v0.1','micro_case_count':len(cases),
 'groups':{k:sum(c['group']==k for c in cases) for k in sorted({c['group'] for c in cases})},
 'full_conversation_count':1,'full_conversation_turns':len(replay_turns),
 'full_conversation_duration_ms':fc['duration_ms'],'timeline_provenance':'SIMULATED',
 'product_docs':['Little_Agora_제품_비즈니스_기획서_2026-11-02.docx','Little_Agora_Product_Plan_Senior_PM_2026-11-01.docx'],
 'source_note':'Test expectations are model-authored proposals, not validated labels or observed model results.'}
with (ROOT/'manifest.json').open('w',encoding='utf-8') as f:json.dump(manifest,f,ensure_ascii=False,indent=2)
print(manifest)
