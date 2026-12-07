"""Explicit, local export of authored-text provider runs for human review."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import json
from html import escape

ROOT = Path(__file__).resolve().parents[1]


def review_package(paths):
    rows, sources = [], []
    for source in paths:
        path = Path(source)
        raw = path.read_bytes()
        data = json.loads(raw)
        summary = (json.loads(path.with_name('summary.json').read_text(encoding='utf-8'))
                   if isinstance(data, list) else data)
        if summary.get('input_kind') != 'AUTHORED_ENGLISH_TEXT':
            raise ValueError('Only explicitly authored English text runs are supported; family data is not exported.')
        source_id = f'source-{len(sources)+1}'
        sources.append(dict(source_id=source_id, report=path.parent.name,
            sha256=sha256(raw).hexdigest(), recorded_model=summary.get('model'),
            recorded_completed_responses=summary.get('completed_model_responses'),
            input_kind=summary['input_kind']))
        if isinstance(data, list):
            items = [(r['input_snapshot'], r.get('model_output'), r.get('prediction', {}), r.get('case'))
                     for r in data]
        else:
            items = []
            for capture in data.get('model_outputs', []):
                snapshot = capture['input_snapshot']
                # Match the exact evaluated snapshot, not a later phase snapshot
                # containing the follow-up or a correction (future leakage).
                matches = [d for phase in data.get('phases', []) for d in phase['decisions']
                           if d.get('used_candidate_state_version') == snapshot['state_version']]
                prediction = matches[0] if matches else {}
                items.append((snapshot, capture.get('model_output'), prediction, 'continuous replay'))
        for snapshot, output, prediction, label in items:
            rows.append(dict(row_id=f'{source_id}-item-{len(rows)+1}', source_id=source_id,
                context_version=snapshot['state_version'], topic=snapshot.get('active_topic', ''),
                conversation=deepcopy(snapshot.get('session_evidence', [])),
                previous_guidance=deepcopy(snapshot.get('guidance_history', [])),
                provided_knowledge=deepcopy(snapshot.get('knowledge_context', {})),
                model_output=deepcopy(output), engine_result=deepcopy(prediction),
                development_label=label, human_review=None))
    if not rows:
        raise ValueError('No recorded decisions to review.')
    return dict(schema_version='guided.review.v1', input_kind='AUTHORED_ENGLISH_TEXT',
        evaluation_status='NOT_HUMAN_REVIEWED', sources=sources, rows=rows,
        limitations=['Recorded provider runs under each source report configuration; not human-reviewed quality results.',
            'Authored follow-up is not evidence the parent used the guidance.',
            'No measured microphone, diarization, screen latency or educational outcome.'])


def static_review_html(package):
    """Readable content exists before JS; previews must never show an empty shell."""
    parts = ['<p class="muted">대화·모델 응답 전체입니다. 평가 입력 기능이 보이지 않으면 이 파일을 Edge 또는 Chrome에서 여세요.</p>']
    for i, row in enumerate(package['rows'], 1):
        result, output = row['engine_result'], row.get('model_output') or {}
        guidance = output.get('guidance')
        message = (guidance['message'] if guidance else '모델 guidance = null (메시지 없음)') if row.get('model_output') is not None else '모델 응답 기록 없음'
        cited = set(guidance.get('evidence_turn_ids', [])) if guidance else set()
        parts.append(f'<details class="static-case" {"open" if i == 1 else ""}><summary>사례 {i} / {len(package["rows"])} · {escape(row["topic"])}</summary><div class="columns"><section><h2>부모·아이 대화</h2>')
        for turn in row['conversation']:
            css = 'turn evidence' if turn['turn_id'] in cited else 'turn'
            parts.append(f'<p class="{css}"><strong>{escape(turn["speaker"])} · {escape(turn["turn_id"])}</strong><br>{escape(turn["text"])}</p>')
        if row.get('historical_evidence'):
            parts.append('<details><summary>제공된 과거 원문</summary>')
            for source in row['historical_evidence']:
                parts.append(f'<p>{escape(source["text"])}</p>')
            parts.append('</details>')
        parts.append('</section>')
        parts.append(f'<section><h2>실제 모델 응답</h2><p>엔진 결정: {escape(result.get("decision", "기록 없음"))}</p><p class="guidance">{escape(message)}</p>')
        if result.get('error'):
            parts.append(f'<p class="warning">실행 오류: {escape(result["error"])}</p>')
        parts.append('</section></div></details>')
    return '\n'.join(parts)


def write_review_html(package, output):
    output = Path(output)
    if output.exists():
        raise ValueError('Choose a new output file; existing reviews are never overwritten.')
    template = (ROOT / 'web/review.html').read_text(encoding='utf-8')
    script = (ROOT / 'web/review.mjs').read_text(encoding='utf-8').replace('export function ', 'function ')
    payload = json.dumps(package, ensure_ascii=False).replace('&', '\\u0026').replace('<', '\\u003c').replace('>', '\\u003e')
    output.parent.mkdir(parents=True, exist_ok=True)
    rendered = template.replace('/*REVIEW_SCRIPT*/', script).replace('/*REVIEW_DATA*/', payload)
    output.write_text(rendered.replace('<!--STATIC_REVIEW-->', static_review_html(package)), encoding='utf-8')


def write_review_markdown(package, output):
    output = Path(output)
    if output.exists():
        raise ValueError('Choose a new Markdown output file.')
    lines = ['# Agora coaching review', '',
        f'{len(package["rows"])} recorded decisions under the configurations in the source reports. '
        'The reviewer must distinguish a missing response, an error and a deliberate wait.', '',
        'Assess intervention, added value, evidence, repetition and the effort required to read the guidance.', '']
    for i, row in enumerate(package['rows'], 1):
        lines += [f'## Case {i} / {len(package["rows"])}', '', f'Topic: {row["topic"]}', '', '**Conversation**', '']
        for turn in row['conversation']:
            lines += [f'**{turn["speaker"]} · {turn["turn_id"]}**', '', escape(turn['text'], quote=False), '']
        output_data = row.get('model_output') or {}
        guidance = output_data.get('guidance')
        message = 'No recorded model response'
        if row.get('model_output') is not None:
            message = escape(guidance['message'], quote=False) if guidance else 'guidance = null (no message)'
        lines += ['**Recorded model response**', '', message, '',
            f'Engine decision: {row["engine_result"].get("decision", "unrecorded")}', '',
            f'Evidence turns: {", ".join(guidance.get("evidence_turn_ids", [])) if guidance else "none"}', '',
            'Reviewer notes: ____________________', '']
        if row['engine_result'].get('error'):
            lines += [f'Execution error: {row["engine_result"]["error"]}', '']
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text('\n'.join(lines), encoding='utf-8')
