"""Reserve standard-rate final plans separately from live coaching and planning speech."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING
from hashlib import sha256
import json
import os
from pathlib import Path
from uuid import uuid4
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool
from .models import planning_usage as usage
from .models import planning_voice_usage as voice_usage


MODEL = 'gpt-6.2-astra'
OUTPUT_LIMIT = 12000
TEXT_MODEL = 'gpt-6.1-terra'
TEXT_OUTPUT_LIMIT = 600


class PlanningLimit(ValueError):
    pass


def usd_micros(amount):
    return int((Decimal(str(amount))*1000000).to_integral_value(rounding=ROUND_CEILING))


class PlanningBudget:
    def __init__(self, repo, *, shared_path=None, daily_limit=None):
        self.repo = repo
        self.shared = None
        self.hosted_limits = None
        self.shared_path = Path(shared_path) if shared_path is not None else None
        if shared_path is not None:
            self.shared = create_engine(URL.create('sqlite', database=str(shared_path)),
                                        hide_parameters=True, poolclass=NullPool)
        self.limit = int(os.getenv('AGORA_PLANNING_DAILY_PLANS', '3')) if daily_limit is None else daily_limit
        # Configured in cents. The ledger uses integer millionths of a dollar.
        self.family_cap = 10000 * int(os.getenv('AGORA_PLANNING_FAMILY_DAILY_CENTS', '500'))
        self.global_cap = 10000 * int(os.getenv('AGORA_PLANNING_SERVICE_DAILY_CENTS', '2500'))
        self.text_cap = 10000 * int(os.getenv('AGORA_PLANNING_CHAT_DAILY_CENTS', '100'))
        self.text_global_cap = 10000 * int(os.getenv('AGORA_PLANNING_CHAT_SERVICE_DAILY_CENTS', '1000'))
        self.photo_limit = int(os.getenv('AGORA_PLANNING_FAMILY_DAILY_PHOTOS','6'))
        self.photo_global_limit = int(os.getenv('AGORA_PLANNING_SERVICE_DAILY_PHOTOS','40'))
        self.voice_calls = int(os.getenv('AGORA_PLANNING_VOICE_DAILY_CALLS', '8'))
        self.voice_seconds = int(os.getenv('AGORA_PLANNING_VOICE_DAILY_SECONDS', '960'))
        self.voice_cost = 10000 * int(os.getenv('AGORA_PLANNING_VOICE_DAILY_CENTS', '500'))
        self.voice_service_cost = 10000 * int(os.getenv('AGORA_PLANNING_VOICE_SERVICE_DAILY_CENTS', '2500'))
        if min(self.limit, self.family_cap, self.global_cap, self.voice_calls, self.voice_seconds,
               self.voice_cost, self.voice_service_cost, self.text_cap, self.text_global_cap,
               self.photo_limit, self.photo_global_limit) < 0:
            raise ValueError('Planning limits must be nonnegative.')

    def close(self):
        if self.shared is not None:
            self.shared.dispose()

    @contextmanager
    def transaction(self, write=False):
        if self.shared is None or (not write and not self.shared_path.exists()):
            with self.repo.transaction(write=write) as connection:
                if write and connection.dialect.name == 'postgresql':
                    # Serialize the service-wide check across workers and families.
                    connection.execute(text('SELECT pg_advisory_xact_lock(1077338221)'))
                yield connection
        else:
            with self.shared.begin() as connection:
                if write:
                    connection.exec_driver_sql('BEGIN IMMEDIATE')
                    usage.create(connection, checkfirst=True)
                    voice_usage.create(connection, checkfirst=True)
                elif not inspect(connection).has_table(usage.name):
                    # Another household is opening the ledger for the first time.
                    with self.repo.transaction() as local:
                        yield local
                    return
                yield connection

    @staticmethod
    def account(family):
        return sha256(family.encode('utf-8')).hexdigest()

    def _status(self, db, account, day):
        used = db.scalar(select(func.count()).select_from(usage).where(
            usage.c.account == account, usage.c.day == day.isoformat(), usage.c.state.in_(('reserved','complete'))))
        return dict(limit=self.limit, remaining=max(0, self.limit-used),
                    resets_at=(day + timedelta(days=1)).isoformat()+'T00:00:00Z')

    def status(self, family):
        with self.transaction() as db:
            return self._status(db, self.account(family), datetime.now(timezone.utc).date())

    def _check_hosted(self, db, account, day, amount):
        if not self.hosted_limits:
            return
        family_cap, service_cap, _ = self.hosted_limits
        family_held = service_held = 0
        for table in (usage, voice_usage):
            costs = select(func.coalesce(func.sum(table.c.micro_usd), 0)).where(table.c.day == day)
            service_held += db.scalar(costs)
            family_held += db.scalar(costs.where(table.c.account == account))
        if family_held + amount > family_cap or service_held + amount > service_cap:
            raise PlanningLimit('HOSTED_DAILY_COST_LIMIT')

    def reserve_hosted(self, family, kind, amount):
        account = self.account(family)
        day = datetime.now(timezone.utc).date().isoformat()
        request = kind + ':' + uuid4().hex
        with self.transaction(write=True) as db:
            self._check_hosted(db, account, day, amount)
            db.execute(usage.insert().values(account=account, request_id=request, day=day,
                                             state=kind, micro_usd=amount))
        return request

    def reserve_hosted_text(self, family, body, request_bytes):
        from ..ede.usage_cost import STANDARD
        rates = STANDARD.get(body['model'])
        if not rates:
            raise PlanningLimit('HOSTED_UNPRICED_MODEL')
        # UTF-8 bytes plus protocol framing bound text input; use the highest
        # configured input rate to include cache writes. Image holds remain
        # conservative and are not replaced by unmeasured token estimates.
        hold = int((request_bytes+8192)*max(rates[:4]) + body['max_output_tokens']*rates[-1] + 1)
        return self.reserve_hosted(family, 'model', hold)

    def settle_hosted(self, family, reservation, actual_usd):
        if actual_usd is None:
            return
        with self.transaction(write=True) as db:
            db.execute(usage.update().where(usage.c.account == self.account(family),
                usage.c.request_id == reservation).values(micro_usd=usd_micros(actual_usd)))

    def workbench_remaining(self, family, family_limit, service_limit, *, admit=None):
        """Share turn admissions across devices, siblings, withdrawals and worker restarts."""
        account = self.account(family)
        day = datetime.now(timezone.utc).date().isoformat()
        with self.transaction(write=admit is not None) as db:
            used, total = db.execute(select(func.count().filter(usage.c.account == account),
                                            func.count()).select_from(usage).where(
                usage.c.day == day, usage.c.state == 'workbench')).one()
            remaining = max(0, min(family_limit - used, service_limit - total))
            if admit is None:
                return remaining
            request_id = 'workbench:' + admit
            if not remaining or db.scalar(select(usage.c.state).where(
                    usage.c.account == account, usage.c.request_id == request_id)):
                raise PlanningLimit('WORKBENCH_DAILY_LIMIT')
            hold = self.hosted_limits[2] if self.hosted_limits else 0
            self._check_hosted(db, account, day, hold)
            db.execute(usage.insert().values(account=account, request_id=request_id, day=day,
                                             state='workbench', micro_usd=hold))
            return remaining - 1

    def reserve_photo(self, family, request_id):
        """Count recognition admissions across drafts. Image dollars are unmeasured."""
        account = self.account(family)
        day = datetime.now(timezone.utc).date().isoformat()
        with self.transaction(True) as db:
            if db.scalar(select(usage.c.state).where(usage.c.account==account,usage.c.request_id==request_id)):
                raise PlanningLimit('PLANNING_PHOTO_ALREADY_REQUESTED')
            count = select(func.count()).select_from(usage).where(usage.c.day==day,usage.c.state=='photo')
            if db.scalar(count)>=self.photo_global_limit or db.scalar(count.where(usage.c.account==account))>=self.photo_limit:
                raise PlanningLimit('PLANNING_PHOTO_DAILY_LIMIT')
            # This row is only an admission receipt; it holds no monetary reservation or usage estimate.
            db.execute(usage.insert().values(account=account,request_id=request_id,day=day,state='photo',micro_usd=0))

    def reserve(self, family, request_id, packet, instruction, schema, *, dialogue=False):
        account = self.account(family)
        day = datetime.now(timezone.utc).date()
        # The input is text only, with no tools. A UTF-8 byte bound includes the
        # schema, framing, and the highest short-context cache-write price.
        input_bound = 8192 + len(json.dumps([packet, instruction, schema], ensure_ascii=False).encode())
        if input_bound > 272000:
            raise PlanningLimit('PLANNING_INPUT_TOO_LONG')
        # Ceiling in micro-USD, including the most expensive short-context cache-write tier.
        held = (input_bound * 3 + TEXT_OUTPUT_LIMIT * 5) if dialogue else (input_bound * 20 + OUTPUT_LIMIT * 40)
        with self.transaction(True) as db:
            if db.scalar(select(usage.c.state).where(usage.c.account == account,
                                                      usage.c.request_id == request_id)) is not None:
                raise PlanningLimit('PLANNING_REQUEST_ALREADY_RESERVED')
            if not dialogue and not self._status(db, account, day)['remaining']:
                raise PlanningLimit('PLANNING_DAILY_LIMIT')
            costs = select(func.coalesce(func.sum(usage.c.micro_usd), 0)).where(usage.c.day == day.isoformat(),
                    usage.c.state == 'dialogue' if dialogue else usage.c.state.in_(('reserved','complete','failed')))
            family_cap, global_cap = (self.text_cap, self.text_global_cap) if dialogue else (self.family_cap, self.global_cap)
            if (db.scalar(costs) + held > global_cap or
                    db.scalar(costs.where(usage.c.account == account)) + held > family_cap):
                raise PlanningLimit('PLANNING_COST_LIMIT')
            self._check_hosted(db, account, day.isoformat(), held)
            db.execute(usage.insert().values(account=account, request_id=request_id, day=day.isoformat(),
                                              state='dialogue' if dialogue else 'reserved', micro_usd=held))

    def reserve_voice(self, family, request_id, *, seconds, micro_usd):
        """Reserve before creating the paid call; a lost provider outcome retains the hold."""
        account = self.account(family)
        instant = datetime.now(timezone.utc)
        day, epoch = instant.date().isoformat(), int(instant.timestamp())
        with self.transaction(True) as db:
            if db.scalar(select(voice_usage.c.request_id).where(voice_usage.c.account == account,
                                                               voice_usage.c.lease_until > epoch).limit(1)):
                raise PlanningLimit('PLANNING_VOICE_ALREADY_ACTIVE')
            calls, used_seconds, held = db.execute(select(func.count(), func.coalesce(func.sum(voice_usage.c.seconds),0),
                func.coalesce(func.sum(voice_usage.c.micro_usd),0)).select_from(voice_usage)
                .where(voice_usage.c.account == account, voice_usage.c.day == day)).one()
            global_held = db.scalar(select(func.coalesce(func.sum(voice_usage.c.micro_usd),0))
                                    .where(voice_usage.c.day == day))
            if (calls >= self.voice_calls or used_seconds + seconds > self.voice_seconds
                    or held + micro_usd > self.voice_cost or global_held + micro_usd > self.voice_service_cost):
                raise PlanningLimit('PLANNING_VOICE_DAILY_LIMIT')
            self._check_hosted(db, account, day, micro_usd)
            db.execute(voice_usage.insert().values(account=account, request_id=request_id, day=day,
                seconds=seconds, micro_usd=micro_usd, lease_until=epoch+seconds+30))

    def end_voice(self, family, request_id, *, seconds):
        """Confirmed hangup releases unused time. Money stays held for late/unpriced usage."""
        with self.transaction(True) as db:
            db.execute(voice_usage.update().where(voice_usage.c.account == self.account(family),
                voice_usage.c.request_id == request_id).values(seconds=seconds, lease_until=0))

    def record_usage(self, family, request_id, record):
        from ..ede.usage_cost import estimate
        actual = estimate(record, MODEL, standard_only=True).get('estimated_cost_usd')
        if actual is None:
            return  # A timeout or unpriced response keeps the full monetary hold.
        cost = usd_micros(actual)
        counts = record['usage']
        with self.transaction(True) as db:
            db.execute(usage.update().where(usage.c.account == self.account(family), usage.c.request_id == request_id)
                       .values(micro_usd=cost, input_tokens=counts['input_tokens'], output_tokens=counts['output_tokens']))

    def _finish(self, family, request_id, state):
        with self.transaction(True) as db:
            db.execute(usage.update().where(usage.c.account == self.account(family),
                       usage.c.request_id == request_id, usage.c.state == 'reserved').values(state=state))

    def complete(self, family, request_id):
        self._finish(family, request_id, 'complete')

    def failed(self, family, request_id):
        self._finish(family, request_id, 'failed')
