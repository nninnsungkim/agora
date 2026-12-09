"""Explain one recorded delivery using original clocks and existing regression fixtures.

Offline only. The optional school-lunch check reads a locally retained transcript;
only the card ID, evidence IDs, validation outcome and no source text are exported.
"""
import argparse
import gzip
import json
from pathlib import Path

from .benchmark import NetworkFence, REGISTRY, ROOT, replay_feedback
from .metadata_isolation_audit import original_snapshot
from src.ede.contracts import validate_reasoning
from src.ede.delivery_timing import dispatch_slot
from src.ede.governor import govern


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def only(matches, label):
    matches = list(matches)
    if len(matches) != 1:
        raise ValueError(f'{label}: expected one match, got {len(matches)}')
    return matches[0]


def card_trace(folder, display):
    export = read(folder / 'export.json')
    stages = [json.loads(line) for line in (folder / 'stages.jsonl').read_text(encoding='utf-8').splitlines()]
    card = only((row for row in export['coaching']['displays'] if row['display_id'] == display), 'display')
    data = card['delivery_timing']
    receipt = data['final_received_at_ms']
    current = only((d for d in export['coaching']['decisions'] if d.get('display_id') == display), 'issued decision')
    turns = export['events']
    anchor = only((e for e in turns if e.get('event_type') in ('TRANSCRIPT_FINAL','TRANSCRIPT_CORRECTED')
                   and e.get('turn_id') == data['turn_id'] and e.get('received_at_ms') == receipt), 'final anchor')
    related = []
    for item in export['coaching']['decisions']:
        work = item.get('work_timing') or {}
        begin = work.get('generation_started_at_ms')
        end = work.get('generation_completed_at_ms')
        if begin is None or end is None or item['decided_at_ms'] < receipt or begin > data['generation_started_at_ms']:
            continue
        version = item['used_candidate_state_version']
        # The archived run predates work IDs. Disambiguate with state AND
        # container interval; repeated text or model response order is insufficient.
        matches = [s for s in stages if s['event'] == 'API_START' and s.get('task') == 'COACHING'
                   and s['version'] == version and begin <= s['at_ms'] <= end]
        call = only(matches, 'source work')
        key = work.get('work_id') or f"archive:{export['session_id']}:call:{call['call']}"
        related.append(dict(work_id=key, candidate_state_version=version,
            basis_turn_id=call['input']['latest_turn_id'], decision=item['decision'], reasons=item['reason_codes'],
            work=work, decided_at_ms=item['decided_at_ms'], display_id=item.get('display_id')))
    predecessor = only((row for row in related if row['work']['generation_started_at_ms'] <= receipt
                         <= row['work']['generation_completed_at_ms']
                         and row['decided_at_ms'] <= data['queued_at_ms']), 'preceding work in progress')
    boundaries = [receipt, predecessor['work']['generation_completed_at_ms'], predecessor['decided_at_ms'],
                  data['queued_at_ms'], data['work_started_at_ms']]
    if boundaries != sorted(boundaries):
        raise ValueError('These intervals overlap; a serial attribution would be invalid.')
    partition = dict(zip(('remaining_prior_generation_ms', 'prior_completion_to_decision_ms',
                          'prior_decision_to_enqueue_ms', 'actual_worker_queue_ms'),
                         (b - a for a, b in zip(boundaries, boundaries[1:]))))
    frame = export['frame_observations'][display]['at']
    playback = export['comparison_playback']
    server_origin = playback['start_browser_ms'] + export['alignment']['offset_ms']
    speech_end = data['audio_end_ms'] - playback['sample_clock_origin_ms']
    frame_replay = frame - playback['start_browser_ms']
    scope = [r for r in export['coaching']['scope_checks'] if r.get('display_id') == display]
    return dict(clock='Server session milliseconds for jobs; browser frame and audio sample clock aligned separately.',
        anchor_turn_id=anchor['turn_id'], transcript_version=data['transcript_version'], display_id=display,
        session_id=export['session_id'], issued_candidate_version=current['used_candidate_state_version'],
        jobs=related, final_received_at_ms=receipt, pre_work_ms=sum(partition.values()), partition=partition,
        attribution_limit='The completion-to-decision interval is elapsed wall time. Polling versus CPU is unmeasured.',
        timing=data, display_scope_checks=scope, asr_end_on_replay_ms=speech_end,
        final_on_replay_ms=round(receipt-server_origin,1), edge_frame_on_replay_ms=round(frame_replay,1),
        speech_end_to_edge_frame_ms=round(frame_replay-speech_end,1), alignment_rtt_ms=export['alignment']['rtt_ms'],
        slots=[dispatch_slot(s) for s in export['scope_slots']],
        censored_at_export=export['coaching']['pending'])


def preparation_selections(folder):
    summaries = []
    for case in ('preview-black-box', 'preview-tree-origins'):
        run = read(folder / case / 'audit.json')['runs'][0]
        for request in run['requests']:
            if request['task'] != 'COACHING':
                continue
            packet, output = request['input'], request['output']
            offered = [option['id'] for option in packet['prepared_investigations']['available']]
            if not offered:
                raise ValueError('Cannot use an empty input to test selection.')
            summaries.append(dict(case=case, state_version=packet['state_version'], available_ids=offered,
                selection_key_present='prepared_investigation_id' in output,
                raw_selected_id=output.get('prepared_investigation_id'),
                raw_has_guidance=bool(output.get('guidance')), provider_error=request['error']))
    return summaries


def check_archived_grounding(archive):
    if not archive.is_file():
        return dict(status='LOCAL_ARCHIVE_UNAVAILABLE')
    with gzip.open(archive, 'rt', encoding='utf-8') as file:
        run = json.load(file)['run']
    timeline = read(ROOT / 'reports/school-lunch-continuous-20261123/timeline.json')
    disputed = only((c for c in timeline['cards'] if c['n'] == 10), 'registered source claim')
    decision = only((d for d in run['decisions'] if d.get('display_id') == disputed['display_id']), 'source decision')
    request = only((q for q in run['requests']
                    if q['input'].get('state_version') == decision['used_candidate_state_version']
                    and (q.get('output') or {}).get('guidance') == decision['reasoning']['guidance']), 'model response')
    snapshot = original_snapshot(run, request)
    reasoning = decision['reasoning']
    try:
        validate_reasoning(reasoning, snapshot)
    except ValueError as error:
        outcome = dict(decision='INVALID_REASONER_OUTPUT', validation_error=str(error))
    else:
        outcome = govern(snapshot, reasoning, candidate_version=snapshot['state_version'], reference_basis=snapshot)
    return dict(status='CURRENT_CORE_VALIDATOR_REPLAY', display_id=disputed['display_id'],
                evidence_turn_ids=disputed['evidence_ids'], current_gate_decision=outcome['decision'],
                validation_error=outcome.get('validation_error'),
                basis='Same recorded normalized response and cited source snapshot; no regeneration or new screen delivery.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    with NetworkFence() as fence:
        folder = ROOT/'reports/scope-audio-ab-20261125/actual-after'
        display, = read(folder/'export.json')['coaching']['displays']
        attribution = []
        for spec in read(REGISTRY)['feedback_archive']:
            if spec['case_id'] in ('unrendered-matching-parent','parent-started-before-render'):
                row, _ = replay_feedback(spec)
                attribution.append(row)
        summary = dict(mode='OFFLINE_ARCHIVE_DIAGNOSIS', new_paid_calls=0,
            trace=card_trace(folder, display['display_id']),
            preparation=preparation_selections(ROOT/'reports/session-preparation-20261121'),
            attribution=attribution, disputed_claim=check_archived_grounding(
                ROOT/'.local/school-lunch-continuous-20261123/audit.json.gz'))
        assert not fence.attempts
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, indent=2)+'\n', encoding='utf-8')


if __name__ == '__main__':
    main()

