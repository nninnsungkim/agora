"""Deadline accounting for the existing single-call coach; no educational judge."""
from collections import deque
from .ede.state import participation_active


class CoachingCadence:
    def __init__(self, interval_ms=20000, idle_ms=30000, *, opportunity_led=False):
        self.interval_ms=interval_ms
        self.idle_ms=idle_ms
        self.opportunity_led=opportunity_led
        self.deadline=None
        self.last_activity=None
        self.signature=None
        self.slot=None
        self.slots=[]
        self.durations=deque(maxlen=5)

    @property
    def lead_ms(self):
        return min(self.interval_ms-1000,max(10000,max(self.durations,default=13500)+1500))

    def observe(self, latest, controls, now):
        if not participation_active(controls):
            self.suspend(now,'CONTROLS_BLOCKED');return False
        signature=(latest['turn_id'],latest['transcript_version']) if latest else None
        if signature and signature!=self.signature:
            self.signature=signature;self.last_activity=now
            if self.deadline is None:
                self.deadline=now+self.interval_ms;self._new_slot()
        if self.last_activity is None or now-self.last_activity>self.idle_ms:
            self.suspend(now,'NO_RECENT_SPEECH');return False
        return self.deadline is not None

    def _new_slot(self):
        self.slot=dict(slot_id=len(self.slots)+1,due_at_ms=self.deadline,status='PREPARING',
                       dispatched_at_ms=None,issued_at_ms=None,display_id=None)
        self.slots.append(self.slot)

    def suspend(self,now,reason):
        if self.slot and self.slot['status'] in ('PREPARING','LATE'):
            cutoff=min(now,self.last_activity+self.idle_ms) if reason=='NO_RECENT_SPEECH' and self.last_activity is not None else now
            while self.deadline<=cutoff:
                if self.opportunity_led and 'wait_reason' in self.slot:
                    self.slot.update(status='SKIPPED',reason=self.slot['wait_reason'],finished_at_ms=now)
                else:
                    self.slot.update(status='MISSED',reason=self.slot.get('blocked_reason', reason),finished_at_ms=now)
                self.deadline+=self.interval_ms;self._new_slot()
            self.slot.update(status='CANCELLED',reason=reason,finished_at_ms=now)
        self.slot=None;self.deadline=None

    def policy(self):
        policy = dict(mode='SCHEDULED_TALKING_POINT',fresh_contribution_required=True,
                    interval_ms=self.interval_ms,slot_id=self.slot['slot_id'],due_at_ms=self.deadline)
        if self.opportunity_led:
            policy['cadence_is_target'] = True
        return policy

    def finish(self, result, now):
        slot=self.slot
        issued=bool(result.get('issued') or result.get('displayed'))
        # A participation message or retained card does not fill a fresh delivery slot.
        fresh=issued and result.get('reason_codes')==['USEFUL_GROUNDED_GUIDANCE']
        deliberate_wait = (self.opportunity_led and not issued and not result.get('error')
                           and result.get('decision') == 'WAIT' and not result.get('admission_held'))
        if self.opportunity_led and not issued and now < self.deadline:
            slot.pop('wait_reason', None)
            slot.pop('blocked_reason', None)
            key = 'wait_reason' if deliberate_wait else 'blocked_reason'
            slot[key] = result.get('reason_codes', [])
            return
        slot.update(status='ISSUED' if fresh else 'SKIPPED' if deliberate_wait else 'MISSED',
                    reason=result.get('reason_codes',[]),
                    issued_at_ms=now if fresh else None,display_id=result.get('display_id') if fresh else None,
                    finished_at_ms=now,issue_lateness_ms=max(0,now-self.deadline) if fresh else None)
        if fresh and result.get('guidance_source') == 'PREPARED_SESSION':
            slot['guidance_source'] = 'PREPARED_SESSION'
        if fresh and self.opportunity_led:
            self.deadline = now
        elif fresh and result.get('guidance_source') == 'PREPARED_SESSION':
            self.deadline = min(now, self.deadline)
        self.deadline+=self.interval_ms
        # Never flood the screen with catch-up deliveries after a stall.
        while self.deadline<=now:
            self._new_slot();self.slot.update(status='MISSED',reason=['PREVIOUS_CALL_OVERRAN_SLOT'],finished_at_ms=now)
            self.deadline+=self.interval_ms
        self._new_slot()

    def finish_without_new_evidence(self, now):
        slot = self.slot
        if 'blocked_reason' in slot:
            self.finish(dict(decision='SUPPRESS', reason_codes=slot['blocked_reason']), now)
        elif 'wait_reason' in slot or slot['dispatched_at_ms'] is None:
            self.finish(dict(decision='WAIT', reason_codes=slot.get('wait_reason', ['NO_NEW_COMPLETED_EVIDENCE'])), now)

    def rendered(self, history):
        by_id={r['display_id']:r for r in history}
        for slot in self.slots:
            record=by_id.get(slot.get('display_id'))
            if not record:continue
            ack=record.get('rendered_at_ms')
            if ack is not None:
                slot.update(status='DISPLAYED',rendered_at_ms=ack,display_lateness_ms=max(0,ack-slot['due_at_ms']))
            elif record.get('delivery_status') in ('EXPIRED','INVALIDATED'):
                slot.update(status='MISSED',reason=['NOT_RENDERED'])
