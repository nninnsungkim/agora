"""Lossless, request-local transport aliases for opaque conversation turn IDs.

Only reference fields change. Speech, coaching wording, roles, versions, and
confidence stay untouched. The server restores original IDs before validation.
"""
from copy import deepcopy
import json
import re


OPAQUE_TURN_ID = re.compile(r'[0-9a-f]{32}\Z')


def _reference_field(key):
    return key in ('turn_id', 'turn_ids') or key.endswith(('_turn_id', '_turn_ids'))


def referenced_turn_ids(value, key=''):
    """Collect structured references independently of natural-language wording."""
    if isinstance(value, dict):
        for field, item in value.items():
            yield from referenced_turn_ids(item, field)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from referenced_turn_ids(item, key)
    elif isinstance(value, str) and _reference_field(key):
        yield value


def _rewrite(value, substitutions, key=''):
    if isinstance(value, dict):
        return {field:_rewrite(item, substitutions, field) for field,item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rewrite(item, substitutions, key) for item in value]
    if isinstance(value, str) and _reference_field(key):
        return substitutions.get(value, value)
    return deepcopy(value)


def pack_turn_references(packet):
    """Return wire packet and decoder map, preserving meaningful/short IDs."""
    ids = dict.fromkeys(turn.get('turn_id') for turn in packet.get('session_evidence', ())
                        if isinstance(turn, dict) and isinstance(turn.get('turn_id'), str)
                        and OPAQUE_TURN_ID.fullmatch(turn['turn_id']))
    if not ids:
        return packet, {}
    occupied = set(referenced_turn_ids(packet))
    prefix = 'T'
    while any(prefix+str(index) in occupied for index in range(1, len(ids)+1)):
        prefix = '_'+prefix
    substitutions = {turn_id:prefix+str(index) for index,turn_id in enumerate(ids,1)}
    return _rewrite(packet, substitutions), {alias:turn_id for turn_id,alias in substitutions.items()}


def restore_turn_references(output, decoder):
    """Unknown references stay unknown so the existing validators reject them."""
    return _rewrite(output, decoder) if decoder else output


def pack_ledger_evidence(packet):
    """Keep verbatim dialogue and stated exceptions; send repeated metadata once."""
    rows = packet.get('session_evidence') or []
    if len(rows) < 2 or 'session_evidence_defaults' in packet:
        return packet
    fields = ('transcript_version', 'transcript_status', 'role_source', 'asr_confidence',
              'speaker_confidence', 'overlap_ms', 'transcription_evidence', 'metadata_index')
    defaults = {}
    removed = [set() for _ in rows]
    bytes_saved = 0

    def encoded(value):
        # JSON equality keeps false, zero and null distinct, including in score details.
        return json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True)

    for field in fields:
        if any(field not in row for row in rows):
            continue  # Missing must never inherit explicit null or a score.
        shared = rows[0][field]
        expected = encoded(shared)
        matching = [i for i, row in enumerate(rows)
                    if row[field] is shared or encoded(row[field]) == expected]
        if len(matching) < 2:
            continue
        defaults[field] = shared
        # Each row retains its turn identifier, words, speaker and times.
        field_bytes = len(encoded({field: defaults[field]}).encode('utf-8')) - 1
        bytes_saved += field_bytes * len(matching)
        for i in matching:
            removed[i].add(field)

    header = {'session_evidence_defaults': {
        'applies_to': 'Each session_evidence row inherits these fields unless it gives its own value.',
        'fields': defaults,
    }}
    if bytes_saved <= len(encoded(header).encode('utf-8')) - 1:
        return packet
    packed = {}
    for key, value in packet.items():
        if key == 'session_evidence':
            packed.update(header)
            value = [{k: v for k, v in row.items() if k not in omitted}
                     for row, omitted in zip(rows, removed)]
        packed[key] = value
    return packed
