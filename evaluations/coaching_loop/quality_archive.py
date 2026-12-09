"""저장된 실제 응답의 사람 검토. 새 생성·품질 자동 채점·API 호출 없음.

기존 guided.review.v1 화면/내보내기를 재사용한다. 과거 응답의 검토 결과는
그 응답을 만든 당시 설정에 관한 것으로, 현재 모델의 새 성능 표본이 아니다.
"""
from collections import Counter
from copy import deepcopy
from hashlib import sha256
from html import escape
import json
from pathlib import Path

from src.human_review import write_review_html, write_review_markdown


EVIDENCE_KINDS = ('AUTHORED_WITH_PUBLIC_OPENING', 'AUTHORED_ENGLISH_TEXT',
                  'PUBLIC_LICENSED_TRANSCRIPT')
SPLITS = ('development', 'validation')
HUMAN_ROLES = ('PARENT', 'EDUCATOR', 'FOUNDER', 'OTHER_HUMAN')
ANSWERS = dict(intervention=('SHOW','WAIT','DEFER','UNSURE'),
    value=('YES','NO','UNSURE','NA'), evidence=('YES','NO','UNSURE','NA'),
    repetition=('YES','NO','UNSURE','NA'), attention=('YES','NO','UNSURE','NA'))
RUBRIC = dict(
    intervention='기존 항목: 이 시점에 안내·기다림·근거 확인 중 무엇이 적절했는가.',
    value='새 구분·지식·반례·탐구 방법이 대화에 기여하는가. 길이나 표현을 바꾼 되풀이는 새 가치가 아니다. 실제로 쓸 방법이 있는지도 의견에 남긴다.',
    evidence='안내의 설명이 실제 입력 발언·제공된 출처에 근거하는가. 의도와 관찰된 변화를 구분하는가.',
    repetition='아이·부모 또는 이전 코칭이 이미 제안한 내용을 의미 있게 반복하는가. YES는 반복 문제가 있다는 뜻이다.',
    attention='기존 항목: 대화 중 읽을 만한 분량과 시점인가. 나중에 화면을 보는 UX의 측정값으로 해석하지 않는다.')


def digest(value):
    return sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,
                             separators=(',',':')).encode('utf-8')).hexdigest()


def immutable_package(package):
    """기존 UI가 추가하는 사람 의견 이외의 평가 자료를 바인딩한다."""
    keys=('schema_version','input_kind','run_id','registry_sha256','sources','rubric',
          'not_measured','limitations')
    value={key:deepcopy(package.get(key)) for key in keys}
    value['rows']=[{key:deepcopy(item) for key,item in row.items() if key!='human_review'}
                   for row in package.get('rows',[])]
    return value


def _disposition(output, result):
    if output is None:
        return 'NO_RECORDED_MODEL_RESPONSE'
    if result.get('error'):
        return 'EXECUTION_OR_VALIDATION_ERROR'
    if output.get('guidance'):
        return 'RECORDED_GUIDANCE'
    if result.get('decision')=='WAIT':
        return 'RECORDED_WAIT'
    return 'NO_GUIDANCE_OR_WITHHELD'


def build_package(records, run_id, registry_sha256):
    """명시적 대화 분할과 원래 입력·출력을 기존 검토 형식으로 변환한다."""
    if not records or not run_id or not registry_sha256:
        raise ValueError('Recorded rows, run_id and registry_sha256 are required.')
    package=dict(schema_version='guided.review.v1',input_kind='ARCHIVED_EVALUATION_TEXT',
        run_id=str(run_id),registry_sha256=registry_sha256,evaluation_status='NOT_HUMAN_REVIEWED',
        rubric=deepcopy(RUBRIC),not_measured=dict(child_agency='NOT_MEASURED',
            later_glance_usefulness='NOT_MEASURED',actual_parent_use='NOT_MEASURED',
            learning_effect='NOT_MEASURED'),sources=[],rows=[],
        limitations=['저장된 실제 응답의 과거 설정에 관한 검토이며 현재 모델의 새 성능 표본이 아니다.',
            '작성 대화·공개 실제 원문·공개 도입에 작성한 후속 대화를 구분한다.',
            '기술 검사 통과·카드 수·발화 관찰 기록은 코칭 품질 점수가 아니다.',
            '아이 주도권과 나중에 화면을 보는 유용성은 이 기존 5항목으로 별도 측정되지 않는다. 구체적 우려는 의견에 남긴다.',
            '검토자 역할은 사용자가 직접 기재한다. 외부 전문가 신원 인증을 의미하지 않는다.'])
    seen, conversations = set(), {}
    for record in records:
        rid, cid, split, kind=(record[key] for key in ('id','conversation_id','split','evidence_kind'))
        if rid in seen or split not in SPLITS or kind not in EVIDENCE_KINDS:
            raise ValueError('Duplicate ID or unsupported split/evidence kind.')
        if not cid or conversations.get(cid,split)!=split:
            raise ValueError('One conversation cannot span development and validation.')
        seen.add(rid);conversations[cid]=split
        snapshot=deepcopy(record['input_snapshot'])
        output=deepcopy(record.get('model_output'))
        result=deepcopy(record.get('engine_result') or {})
        provenance=deepcopy(record.get('provenance') or {})
        if not isinstance(snapshot,dict) or not isinstance(snapshot.get('session_evidence'),list):
            raise ValueError('Use the original recorded conversation snapshot.')
        if output is not None and not isinstance(output,dict):
            raise ValueError('A recorded model output is an object or absent.')
        source_id='archive-'+str(len(package['sources'])+1)
        record_sha=digest(dict(input_snapshot=snapshot,model_output=output,engine_result=result,
                               provenance=provenance))
        package['sources'].append(dict(source_id=source_id,report=str(provenance.get('output_path','')),
            sha256=record_sha,hash_kind='NORMALIZED_RECORDED_INPUT_OUTPUT_DECISION',
            provenance=provenance,recorded_model=record.get('recorded_model'),
            input_kind=kind,conversation_id=cid,split=split,archived_response=True))
        package['rows'].append(dict(row_id=rid,source_id=source_id,conversation_id=cid,split=split,
            evidence_kind=kind,context_version=snapshot.get('state_version'),
            topic=snapshot.get('active_topic',''),conversation=deepcopy(snapshot['session_evidence']),
            previous_guidance=deepcopy(snapshot.get('guidance_history',[])),
            provided_knowledge=deepcopy(snapshot.get('knowledge_context',{})),
            provided_family_context=deepcopy(snapshot.get('family_context',[])),
            historical_evidence=deepcopy(snapshot.get('historical_evidence',[])),
            model_output=output,engine_result=result,recorded_model=record.get('recorded_model'),
            recording_status=_disposition(output,result),quality_target='RECORDED_MODEL_OUTPUT_NOT_MEASURED_SCREEN_USE',
            development_label=cid,human_review=None))
    package['quality_package_sha256']=digest(immutable_package(package))
    return package


def _group(rows, reviews):
    valid=[row for row in rows if row['row_id'] in reviews]
    assessable=[row for row in valid if row['recording_status'] not in
                ('NO_RECORDED_MODEL_RESPONSE','EXECUTION_OR_VALIDATION_ERROR')]
    dimensions={}
    for key,allowed in ANSWERS.items():
        counts=Counter(reviews[row['row_id']]['answers'][key] for row in assessable)
        decided=counts['YES']+counts['NO']
        dimensions[key]=dict(counts={answer:counts[answer] for answer in allowed},
            decided_yes_no_count=decided if key!='intervention' else None,
            yes_rate=counts['YES']/decided if decided and key!='intervention' else None)
    return dict(total_records=len(rows),completed_human_reviews=len(valid),
        assessable_reviewed_records=len(assessable),
        excluded_error_or_missing_response_reviews=len(valid)-len(assessable),
        missing_review_ids=[row['row_id'] for row in rows if row['row_id'] not in reviews],
        dimensions=dimensions)


def quality_summary(package, ratings=None):
    """사람 평가의 범위·미평가·오류를 집계하며 안정성 점수와 섞지 않는다."""
    result=dict(status='NOT_REVIEWED',run_id=package['run_id'],
        historical_responses_only=True,current_model_performance='NOT_MEASURED',
        aggregate_quality_score=None,not_measured=deepcopy(package['not_measured']),
        rubric=deepcopy(package['rubric']),errors=[])
    reviews={}
    if package.get('quality_package_sha256')!=digest(immutable_package(package)):
        result.update(status='INVALID_REVIEW',errors=['QUALITY_PACKAGE_HASH_MISMATCH'])
        ratings=None
    if ratings is not None:
        try:
            if (ratings.get('schema_version')!='guided.review.v1' or
                    ratings.get('evaluation_status')!='HUMAN_REVIEW_EXPORT' or
                    ratings.get('run_id')!=package['run_id'] or
                    ratings.get('registry_sha256')!=package['registry_sha256'] or
                    ratings.get('quality_package_sha256')!=package['quality_package_sha256']):
                raise ValueError('REVIEW_IDENTITY_OR_SCHEMA_MISMATCH')
            if ratings.get('sources')!=package['sources']:
                raise ValueError('REVIEW_SOURCE_MISMATCH')
            for key in ('input_kind','rubric','not_measured','limitations'):
                if ratings.get(key)!=package.get(key):
                    raise ValueError('REVIEW_CONTEXT_METADATA_CHANGED')
            expected={row['row_id']:row for row in package['rows']}
            seen=set()
            for row in ratings.get('rows',[]):
                rid=row['row_id']
                if rid not in expected or rid in seen:
                    raise ValueError('DUPLICATE_OR_UNKNOWN_REVIEW_ROW')
                seen.add(rid)
                original={key:value for key,value in expected[rid].items() if key!='human_review'}
                actual={key:value for key,value in row.items() if key!='human_review'}
                if actual!=original:
                    raise ValueError('RECORDED_INPUT_OR_RESPONSE_CHANGED')
                review=row.get('human_review')
                if review is None:
                    continue
                if (review.get('status')!='HUMAN_REVIEWED' or not str(review.get('reviewer','')).strip()
                        or review.get('reviewer_role') not in HUMAN_ROLES):
                    raise ValueError('INVALID_HUMAN_REVIEW_METADATA')
                answers=review.get('answers',{})
                if set(answers)!=set(ANSWERS) or any(answers[key] not in allowed for key,allowed in ANSWERS.items()):
                    raise ValueError('INVALID_HUMAN_REVIEW_ANSWERS')
                reviews[rid]=deepcopy(review)
            if ratings.get('reviewed_count',len(reviews))!=len(reviews):
                raise ValueError('REVIEW_COUNT_MISMATCH')
            result['status']='REVIEWED' if len(reviews)==len(package['rows']) else (
                'PARTIALLY_REVIEWED' if reviews else 'NO_COMPLETED_REVIEWS')
        except (ValueError,KeyError,TypeError,AttributeError) as error:
            result.update(status='INVALID_REVIEW',errors=[str(error)])
            reviews={}
    result['all_records']=_group(package['rows'],reviews)
    result['by_split']={split:_group([row for row in package['rows'] if row['split']==split],reviews)
                        for split in SPLITS}
    result['by_evidence_kind']={kind:_group([row for row in package['rows'] if row['evidence_kind']==kind],reviews)
                                for kind in EVIDENCE_KINDS}
    return result


def write_package(package, out):
    """같은 검토 화면을 사용하고 아카이브의 종류·한계를 눈에 보이게 붙인다."""
    out=Path(out)
    out.mkdir(parents=True,exist_ok=True)
    page=out/'quality-review.html'
    markdown=out/'quality-review.md'
    if page.exists() or markdown.exists():
        raise ValueError('Existing quality review artifacts are never overwritten.')
    write_review_html(package,page)
    write_review_markdown(package,markdown)
    descriptions=''.join('<li><b>'+escape(key)+'</b>: '+escape(value)+'</li>'
                         for key,value in package['rubric'].items())
    notes=''.join('<li>'+escape(value)+'</li>' for value in package['limitations'])
    explanation='<section><h2>과거 응답의 품질 검토 · 미평가에서 시작</h2><ul>'+descriptions+'</ul><ul>'+notes+'</ul></section>'
    text=page.read_text(encoding='utf-8')
    text=text.replace('기록된 실제 모델 응답 · 영어 작성 대화 · 이 검토 파일은 미평가 상태에서 시작합니다',
        '저장된 응답 · 개발용/검증용 및 자료 종류는 각 출처에 표시 · 현재 모델의 새 성능 시험 아님')
    text=text.replace('실제 가족 대화·음성·교육 효과의 검증과 구별합니다.',
        '자료 종류는 원문 출처와 작성 여부에 따라 구분하며, 실제 가족의 사용 효과를 측정한 것은 아닙니다.')
    text=text.replace('<div id="review-app" hidden>',explanation+'<div id="review-app" hidden>')
    page.write_text(text,encoding='utf-8')
    # The signed review package retains the original rubric. This English
    # companion explains the same five dimensions without changing its digest.
    with markdown.open('a', encoding='utf-8') as stream:
        stream.write("""
## What the five ratings measure

- **Intervention.** Should the coach offer guidance, wait or verify evidence at this moment?
- **Value.** Does the guidance add a usable distinction, fact, counterexample or investigation?
- **Evidence.** Separate what the conversation and cited sources support from intended effects.
- **Repetition.** Mark YES when the child, parent or previous guidance already made the same contribution.
- **Attention.** Judge the effort and timing of reading during the conversation.

These responses reflect their original configurations. Check each source for authored dialogue,
licensed transcripts or authored follow-ups to a public opening. Passing technical checks, counting
cards or recording a later utterance cannot establish coaching quality. Child agency, usefulness at
a later glance, actual parent use and learning effects remain unmeasured. Reviewer roles are self-reported.
""")
    return dict(html=str(page),markdown=str(markdown))
