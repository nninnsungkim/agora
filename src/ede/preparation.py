"""Short-lived, unshown reasoning aids. Never a display queue or family memory."""
from copy import deepcopy
from hashlib import sha256
import json
from .state import participation_active


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def scope(snapshot):
    return digest({key: snapshot.get(key) for key in (
        'session_id', 'active_topic', 'context_note', 'conversation_mode', 'session_brief',
        'family_context_version', 'family_context', 'context_source_manifest',
        'historical_evidence', 'knowledge_context')})


def permitted(snapshot):
    return participation_active(snapshot['controls'])


def intact_reference(before, after):
    """Allow appended speech, never changes to previously observed evidence.

    This does not claim that later speech was interpreted. Engine additionally
    checks the cancellation epoch, learning revision and active display target.
    """
    if (before['state_version'] > after['state_version'] or scope(before) != scope(after)
            or any(before['controls'].get(k) != after['controls'].get(k) for k in
                ('consent_active', 'context_consent_active', 'paused', 'safety_event',
                 'child_wants_stop', 'soniox_native_confidence_trial'))):
        return False
    turns = {t['turn_id']: t for t in after['session_evidence']}
    return all(t['turn_id'] in turns and digest(t) == digest(turns[t['turn_id']])
               for t in before['session_evidence'])


class PreparationBuffer:
    """Reuse validated output only while its original evidence stays intact.

    TTL/cap are engineering defaults, not educational thresholds. Immediate
    delivery requires a current judgment; passive reference delivery additionally
    supports unchanged source evidence with its original judgment version intact.
    """
    def __init__(self, *, enabled=True, lifetime_ms=120000, capacity=3):
        self.enabled = enabled
        self.lifetime_ms, self.capacity = lifetime_ms, capacity
        self.epoch, self.sequence = 0, 0
        self.records, self.events = [], []

    def log(self, action, now_ms=None, **details):
        self.events.append(dict(action=action, at_ms=now_ms, **details))
        self.events = self.events[-30:]

    def clear(self, reason):
        self.records.clear()
        self.epoch += 1  # Late responses cannot resurrect withdrawn data.
        self.log('CLEARED', reason=reason)

    def discard_opening_question(self):
        self.records = [r for r in self.records if 'opening_question' not in r]

    def stage_opening_question(self, draft, snapshot, *, based_on, created_at):
        """Private input to normal generation, never a candidate for direct delivery."""
        self.discard_opening_question()
        self.sequence += 1
        self.records.append(dict(preparation_id=f'prepared_{self.sequence}',
            based_on_state_version=based_on, created_at_ms=created_at,
            opening_question=deepcopy(draft), unshown_draft=None,
            status='UNSHOWN_ROLE_INDEPENDENT_QUESTION', _fence=self.fence(snapshot)))
        self.records = self.records[-self.capacity:]
        self.log('OPENING_QUESTION_STAGED', snapshot['now_ms'], from_state_version=based_on,
                 evidence_turn_ids=list(draft['evidence_turn_ids']))

    def fence(self, snapshot):
        return dict(epoch=self.epoch, scope=scope(snapshot),
                    source_hashes={t['turn_id']: digest(t) for t in snapshot['session_evidence']})

    def valid(self, fence, snapshot):
        turns = {t['turn_id']: t for t in snapshot['session_evidence']}
        return (self.enabled and permitted(snapshot) and fence['epoch'] == self.epoch
                and fence['scope'] == scope(snapshot)
                and all(tid in turns and digest(turns[tid]) == value
                        for tid, value in fence['source_hashes'].items()))

    def context(self, snapshot):
        now = snapshot['now_ms']
        kept, public = [], []
        for record in self.records:
            if (not 0 <= now - record['created_at_ms'] <= self.lifetime_ms
                    or not self.valid(record['_fence'], snapshot)):
                self.log('EXPIRED_OR_INVALID', now, preparation_id=record['preparation_id'])
                continue
            kept.append(record)
            item = {k: deepcopy(v) for k, v in record.items() if not k.startswith('_')}
            item['new_turn_ids'] = [t['turn_id'] for t in snapshot['session_evidence']
                                    if t['turn_id'] not in record['_fence']['source_hashes']]
            public.append(item)
        self.records = kept
        return public

    def observe(self, candidate, prediction, snapshot):
        """A stale response may contribute a hypothesis, never an old decision."""
        fence = candidate.get('preparation_fence')
        if (not fence or candidate.get('error') or candidate.get('speaker_assignments')
                or not self.valid(fence, snapshot)):
            return None
        result = candidate['reasoning']
        if result.get('schema_version') != 'guidance.v1.5':
            return None
        if result['safeguards']['participation_boundary_turn_ids']:
            self.clear('PARTICIPATION_BOUNDARY')
            return None
        reviewed = set(candidate.get('preparation_used_ids', []))
        self.records = [r for r in self.records if r['preparation_id'] not in reviewed]
        if reviewed:
            self.log('RECONSIDERED', snapshot['now_ms'], preparation_ids=sorted(reviewed))
        if prediction.get('issued'):
            return None  # Issued advice belongs to existing guidance history.
        plan = (result.get('learning_update') or {}).get('plan')
        if not plan:
            return None
        self.sequence += 1
        record = dict(preparation_id=f'prepared_{self.sequence}',
            based_on_state_version=candidate['snapshot_version'],
            created_at_ms=candidate['prepared_at_ms'],
            hypothesis=deepcopy(plan), unshown_draft=deepcopy(result.get('guidance')),
            context_source_ids=deepcopy(result['safeguards']['context_source_ids']),
            knowledge_source_ids=deepcopy(result['safeguards']['knowledge_source_ids']),
            status='UNSHOWN_HYPOTHESIS_REQUIRES_FRESH_JUDGMENT', _fence=deepcopy(fence),
            _reasoning=deepcopy(result), _checks=0,
            _active_display_id=candidate.get('active_display_id'),
            _delivery_origin=deepcopy(candidate.get('delivery_origin')))
        if snapshot['now_ms'] - record['created_at_ms'] > self.lifetime_ms:
            return None
        self.records.append(record)
        self.records = self.records[-self.capacity:]
        self.log('PREPARED', snapshot['now_ms'], preparation_id=record['preparation_id'],
                 from_state_version=candidate['snapshot_version'],
                 at_state_version=snapshot['state_version'])
        return record['preparation_id']

    def for_check(self, snapshot):
        self.context(snapshot)  # Expire invalid sources before selection.
        for record in reversed(self.records):
            if record['unshown_draft']:
                active_id=(snapshot.get('active_guidance') or {}).get('display_id')
                if active_id and active_id != record.get('_active_display_id'):
                    self.records.remove(record)
                    self.log('SUPERSEDED_BY_DISPLAY',snapshot['now_ms'],preparation_id=record['preparation_id'])
                    continue
                from .contracts import reliable_turn
                added = [t for t in snapshot['session_evidence'] if t['turn_id'] not in record['_fence']['source_hashes']]
                if any(not reliable_turn(t, soniox_trial=snapshot['controls'].get('soniox_native_confidence_trial', False)) for t in added):
                    return None  # The full path can resolve roles; a relevance check cannot.
                record['_checks'] += 1
                self.log('CHECK_STARTED', snapshot['now_ms'], preparation_id=record['preparation_id'])
                return deepcopy(record)
        return None

    def complete_check(self, record, check, prediction, snapshot, *, checked_fence=None):
        if not self.valid(record['_fence'], snapshot):
            return
        pid = record['preparation_id']
        current = (prediction['used_candidate_state_version'] == snapshot['state_version'] or
                   bool(prediction.get('reference_delivery'))) and not prediction.get('error')
        self.log('CHECKED' if current else 'CHECK_OVERTAKEN', snapshot['now_ms'],
                 preparation_id=pid, verdict=check.get('verdict'))
        # A source-valid DROP only retires unshown advice; it cannot authorize
        # a card. Added speech should not make us pay to rediscover that the
        # parent already supplied it. KEEP still needs Governor authorization;
        # passive references retain their original review boundary explicitly.
        # Corrections/withdrawal invalidate the fence.
        retired_drop=(check.get('verdict')=='DROP' and not prediction.get('error') and
            (current or checked_fence is not None and self.valid(checked_fence,snapshot)))
        if retired_drop or current and (prediction.get('issued') or prediction.get('guidance_retained')):
            self.records = [r for r in self.records if r['preparation_id'] != pid]
            if retired_drop:
                prediction['retired_obsolete_insight']=pid
                self.log('RETIRED_OBSOLETE_INSIGHT',snapshot['now_ms'],preparation_id=pid,
                         checked_state_was_current=current)

    def diagnostics(self, snapshot):
        return dict(enabled=self.enabled, pending=self.context(snapshot),
                    events=deepcopy(self.events), delivery='NEVER_DIRECTLY_DISPLAYED')
