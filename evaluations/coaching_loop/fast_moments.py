"""Local-only development moments for the production fast-card request and independent calibration."""
import argparse
from collections import Counter
import json
from pathlib import Path
from types import SimpleNamespace

from src.ede.fast_card import generate
from src.ede.state import ConversationState
from .benchmark import digest
from . import lunch_source, returning_glance_book


HERE = Path(__file__).parent
MANIFEST = HERE / 'fast_moments.json'
TARGET_SIGNALS = ('help_requested', 'claim_without_reason', 'revision', 'aside', 'fact_question', 'quiet_thinking')


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def source_turns(cid):
    if cid == 'veggie-patch-family-transfer':
        data = read(HERE / 'fast_moments_family_help.json')
        return digest(data['turns']), [(data['roles'][person], words, None, None) for person, words in data['turns']]
    if cid == 'angles-tutor-transfer':
        turns = read(HERE / 'fast_moments_tutor.json')['turns']
        return digest(turns), [('PARENT' if t['role'] == 'Tutor' else 'CHILD', t['text'],
                                t['start_seconds'] * 1000, t['end_seconds'] * 1000) for t in turns]
    if cid == 'school-lunch-eden-noah':
        turns = lunch_source.parse_source(lunch_source.SOURCE.read_text(encoding='utf-8'))
        return lunch_source.tape_digest(turns), [
            (t['speaker_role'], t['text'], t['start_ms'], t['end_ms']) for t in turns]
    if cid == 'book':
        book = returning_glance_book.load_case()
        return book['source_sha256'], [(t['role'], t['text'], t['start_ms'], t['at_ms']) for t in book['turns']]
    if cid not in ('black-box-parent-daughter', 'tree-origins-parent-child'):
        raise ValueError('Unregistered development source')
    data = read(HERE / 'development_sources' / (cid + '.json'))
    turns = data['source_turns']
    return digest(turns), [(data['role_mapping'][t['role']], t['text'], t['start_ms'], t['end_ms']) for t in turns]


def load_moments():
    manifest = read(MANIFEST)
    inventory = read(HERE / 'inquiry_loop_sources.json')['development_sources']
    development = {s['conversation_id']: set(s['leakage_keys']) for s in inventory}
    transfer_settings = {}
    for name, setting in (('fast_moments_tutor.json','tutoring_transfer'),
                          ('fast_moments_family_help.json','early_childhood_family_transfer')):
        transfer = read(HERE / name)
        development[transfer['id']] = set(transfer['leakage_keys'])
        transfer_settings[transfer['id']] = setting
    reserve = {key for s in read(HERE / 'validation_reserve.json')['conversations'] for key in s['leakage_keys']}
    rows = {}
    for cid, spec in manifest['sources'].items():
        if cid not in development or development[cid] & reserve:
            raise ValueError('Unregistered or reserved family')
        checksum, turns = source_turns(cid)
        if checksum != spec['source_sha256']:
            raise ValueError('Development source changed')
        for n, signal, note in spec['moments']:
            key = f'{cid}/{n}'
            first = spec.get('first_turn_number', 1)
            if key in rows or not first <= n < first + len(turns) or not signal or not note:
                raise ValueError('Invalid moment or duplicate')
            prefix = [dict(turn_id=f't{i}', speaker=role, text=text, start_ms=start, end_ms=end,
                           transcript_status='FINAL', input_kind='SOURCE_TEXT')
                      for i, (role, text, start, end) in enumerate(turns[:n-first+1], first)]
            rows[key] = dict(prefix=prefix, prefix_sha256=digest(prefix), signal=signal, note=note,
                             setting=transfer_settings.get(cid, 'family_development'))
    if not 50 <= len(rows) <= 100:
        raise ValueError('Expected 50 to 100 distinct source moments')
    return rows


def capture_fast_packet(prefix):
    """Exercise the real fast input and null-response parser offline; source times are replay estimates."""
    sent = []
    def request(packet, **settings):
        if settings['task'] != 'LIVE_CARD' or sent:
            raise ValueError('Unexpected model task')
        sent.append(packet)
        return {'card': None}
    # The text-only path needs a logical clock; a missing source timestamp remains
    # null in the evidence and never contributes a latency or pause measurement.
    snapshot = ConversationState('offline-fixed-moment').snapshot(prefix[-1]['end_ms'] or 0)
    snapshot.update(state_version=len(prefix), session_evidence=prefix)
    generate(SimpleNamespace(provider=SimpleNamespace(request=request), fast_model=None), snapshot)
    if sent:
        original = {t['turn_id']: t for t in prefix}
        for turn in sent[0]['session_evidence']:
            source = original[turn['turn_id']]
            if source['text'] != turn['text'] or source['speaker'] != turn['speaker']:
                raise ValueError('Evidence changed')
    return sent[0] if sent else None


def quality_ballot(rows, cards):
    """Blind human/judge forms bind to the same decision. Errors remain outside usefulness ratings."""
    items = {}
    for row in cards:
        key = row['id']
        if key not in rows or key in items or row['prefix_sha256'] != rows[key]['prefix_sha256']:
            raise ValueError('Unknown, duplicate or changed moment')
        status, message = row['status'], row['message']
        if status not in ('CARD', 'WAIT', 'ERROR') or (
                status == 'CARD' and not (isinstance(message, str) and message.strip())
                or status != 'CARD' and message is not None):
            raise ValueError('Invalid response')
        items[key] = dict(decision_sha256=digest([key, row['prefix_sha256'], status, message]),
                          status=status, message=message, setting=rows[key]['setting'], helpful=None)
    return dict(dataset_sha256=digest(read(MANIFEST)), rater_kind=None, rater=None,
                question='Was this card useful at this moment, or was waiting appropriate? Leave errors unrated.',
                items=items)


def calibrate(blank, human, judge):
    for form, kind in ((human, 'HUMAN'), (judge, 'MODEL_JUDGE')):
        if form.get('rater_kind') != kind or not isinstance(form.get('rater'), str) or not form['rater'].strip():
            raise ValueError('Declare the independent human and model judge for this comparison')
        if form['dataset_sha256'] != blank['dataset_sha256'] or form['items'].keys() != blank['items'].keys():
            raise ValueError('Review does not belong to this dataset and response set')
    pairs = []
    transfer_pairs = 0
    for key, item in blank['items'].items():
        pair = []
        for form in (human, judge):
            rated = form['items'][key]
            if (rated['decision_sha256'] != item['decision_sha256'] or rated['status'] != item['status']
                    or rated.get('message') != item.get('message')
                    or type(rated['helpful']) not in (type(None), bool)
                    or item['status'] == 'ERROR' and rated['helpful'] is not None):
                raise ValueError('Review does not match this response')
            pair.append(rated['helpful'])
        if None in pair:
            continue
        if item['setting'] == 'family_development':
            pairs.append(pair)
        else:
            transfer_pairs += 1
    n = len(pairs)
    h = sum(p[0] for p in pairs)
    j = sum(p[1] for p in pairs)
    agreements = sum(a == b for a, b in pairs)
    observed = agreements / n if n else None
    chance = h*j + (n-h)*(n-j)
    adjusted, possible = agreements*n - chance, n*n - chance
    kappa = adjusted / possible if possible else None
    return dict(paired_family_moments=n, paired_transfer_excluded=transfer_pairs, human_helpful=h,
                judge_helpful=j, raw_agreement=observed, cohen_kappa=kappa,
                calibrated_for_this_set=n >= 50 and possible > 0 and 5*adjusted > 3*possible)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cards', type=Path, help='Local recorded decisions with id, prefix_sha256, status, message')
    p.add_argument('--form', type=Path, help='Create a local blank form for a separate human or model judgment')
    p.add_argument('--human', type=Path)
    p.add_argument('--judge', type=Path)
    p.add_argument('--moment', help='Show only the local prefix and its hash; no future turns or label')
    args = p.parse_args()
    rows = load_moments()
    if args.moment:
        row = rows[args.moment]
        local = {k: row[k] for k in ('prefix_sha256','prefix')}
        if args.cards:
            local['decision'] = quality_ballot(rows, read(args.cards))['items'][args.moment]
        print(json.dumps(local, ensure_ascii=False))
        return
    counts = Counter(r['signal'] for r in rows.values())
    family = Counter(r['signal'] for r in rows.values() if r['setting'] == 'family_development')
    transfer = {setting: Counter(r['signal'] for r in rows.values() if r['setting'] == setting)
                for setting in ('tutoring_transfer','early_childhood_family_transfer')}
    result = dict(moments=len(rows), sources=dict(Counter(k.split('/')[0] for k in rows)),
                  signal_counts=dict(sorted(counts.items())), family_target_coverage={k:family[k] for k in TARGET_SIGNALS},
                  transfer_target_coverage={s:{k:counts[k] for k in TARGET_SIGNALS} for s,counts in transfer.items()},
                  fast_packets=sum(capture_fast_packet(r['prefix']) is not None for r in rows.values()),
                  model_requests=0, calibration='NOT_REVIEWED', judge_enabled=False)
    if args.cards:
        form = quality_ballot(rows, read(args.cards))
        if args.form:
            with args.form.open('x', encoding='utf-8') as out:
                json.dump(form, out, indent=2)
        if args.human and args.judge:
            result['calibration'] = calibrate(form, read(args.human), read(args.judge))
            result['judge_enabled'] = result['calibration']['calibrated_for_this_set']
    if bool(args.human) != bool(args.judge) or (args.form or args.human) and not args.cards:
        p.error('Calibration needs both ratings and the original recorded decisions.')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
