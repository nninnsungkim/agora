"""One uninterrupted replay of the reviewed public text into the current Guided worker.

No generated history, implicit retries, microphone, search or separate review model.
Each transport attempt is reserved before sending. A single transient request error
does not stop the tape; only later independent evidence may start another request.
"""
import argparse
from contextlib import contextmanager
from copy import deepcopy
import ctypes
import json
import os
from pathlib import Path
from time import monotonic

from . import delivery, lunch_replay
from .lunch_source import SOURCE
from .review_evidence import durable_dump
from src.ede.reasoner import ProviderError


class ContinuousCapture(delivery.Capture):
    def __init__(self, provider):
        super().__init__(provider)
        self.failed_keys=set()
        self.failure=None
        self._checked=None

    def check_run(self):
        now=monotonic()
        if self._checked is not None and now-self._checked>10:
            self.failure='REPLAY_CLOCK_STALLED_MORE_THAN_TEN_SECONDS'
        self._checked=now
        if self.failure:
            raise ProviderError(self.failure)

    def request(self,value,**options):
        task=options.get('task','COACHING')
        # For scope packets use the supplied suffix endpoint as well as the main
        # context version. Clock-only changes never turn a failed send into a retry.
        key=(task,value.get('latest_turn_id'),value.get('state_version'))
        with self.lock:
            if self.failure:raise ProviderError(self.failure)
            if key in self.failed_keys:
                raise ProviderError('PREVIOUS_ATTEMPT_FAILED_NO_RETRY')
            if self.provider.calls>=self.request_limit:
                self.failure='CALL_BUDGET_EXHAUSTED'
                self.run.setdefault('budget_blocks',[]).append(dict(task=task,at_ms=self.clock()))
                raise ProviderError(self.failure)
            record=dict(task=task,started_at_ms=self.clock(),input=deepcopy(value),output=None,error=None)
            self.run['requests'].append(record)
        telemetry=self.provider.telemetry.worker
        telemetry.last=None
        try:
            result=self.provider.request(value,**options)
            record['output']=deepcopy(result)
            return result
        except Exception as error:
            with self.lock:
                self.failed_keys.add(key)
                record['error']=str(error)
                # Stop before further spending on an account/configuration error.
                # Timeout/stream interruption can be isolated to one decision.
                if str(error) not in ('PROVIDER_CONNECTION_ERROR','PROVIDER_STREAM_ERROR',
                                      'PROVIDER_HTTP_500','PROVIDER_HTTP_502','PROVIDER_HTTP_503',
                                      'PROVIDER_HTTP_504','INCOMPLETE_PROVIDER_RESPONSE','PROVIDER_INVALID_JSON'):
                    self.failure=str(error)
            raise
        finally:
            record.update(completed_at_ms=self.clock(),telemetry=[deepcopy(telemetry.last)] if telemetry.last else [])


@contextmanager
def keep_awake():
    """Set a Windows execution-state lease on this thread; restore on exit."""
    enabled=os.name=='nt'
    if enabled and not ctypes.windll.kernel32.SetThreadExecutionState(0x80000001):
        raise OSError('Could not request a temporary system-awake lease')
    try:
        yield
    finally:
        if enabled:ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--source',type=Path,default=SOURCE)
    cli.add_argument('--out',type=Path,required=True)
    cli.add_argument('--max-requests',type=int,required=True)
    mode=cli.add_mutually_exclusive_group(required=True)
    mode.add_argument('--fixture',action='store_true')
    mode.add_argument('--allow-paid-api',action='store_true')
    args=cli.parse_args()
    if args.allow_paid_api and args.source.resolve()!=SOURCE.resolve():
        cli.error('The paid trial is bound to the reviewed lunch transcript.')
    if args.allow_paid_api and args.max_requests<200:
        cli.error('The historical request rate requires a full-session allowance.')
    os.environ['EDE_WEB_SEARCH']='0'
    with keep_awake():
        row=lunch_replay.run(args.source,args.out,'current-full' if args.allow_paid_api else 'fixture',
            args.max_requests,args.allow_paid_api,continuous=True)
    missing=[c['display_id'] for c in row['cards'] if any(g['status']=='NOT_CAPTURED' for g in c['glances'])]
    if (row['status']!='COMPLETED' or row['budget_blocks'] or missing or
            row['max_feeder_lateness_ms']>2500 or any(c['browser_ack_ms'] is None for c in row['cards'])):
        row.update(status='INCOMPLETE_SOURCE_OR_SCREEN',missing_glance_ids=missing)
        durable_dump(args.out/'result.json',row)
        raise RuntimeError(row['status'])
    print(json.dumps(dict(verification=row['status'],paid=args.allow_paid_api,
                          calls=row['budget'],displayed=len(row['cards']),complete_glances=True)),flush=True)


if __name__=='__main__':
    main()
