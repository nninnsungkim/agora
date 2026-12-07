"""Persist advance text-cost reservations for the opt-in fifteen-minute voice pilot."""
from contextlib import closing
from decimal import Decimal, ROUND_CEILING
from hashlib import sha256
import json
from pathlib import Path
import sqlite3


class BudgetUnavailable(RuntimeError):
    pass


class SessionBudget:
    # Nano-USD. One selected preparation + one session, including its review.
    # $0.03 of the $0.10 target is left for 15 minutes of real-time speech.
    model = 'gpt-6-luna'
    prep_limit = 8_000_000
    session_limit = 62_000_000
    review_hold = 12_000_000

    def __init__(self, path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS session_text_reservations ('
                       'id INTEGER PRIMARY KEY, account TEXT NOT NULL, held INTEGER NOT NULL, '
                       'settled INTEGER NOT NULL DEFAULT 0)')
            db.execute('CREATE INDEX IF NOT EXISTS session_budget_accounts '
                       'ON session_text_reservations(account)')

    def _connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def reserve(self, owner, task, body):
        if (not owner or body.get('model') != self.model or body.get('service_tier') != 'default'
                or not isinstance(body.get('input'), str) or body.get('tools')
                or body.get('store') is not False):
            raise BudgetUnavailable('SESSION_BUDGET_UNPRICED_REQUEST')
        output = body.get('max_output_tokens')
        if type(output) is not int or not 1 <= output <= 16000:
            raise BudgetUnavailable('SESSION_BUDGET_UNPRICED_REQUEST')
        # Every encoded input token consumes at least one byte. Count the structured
        # output schema, instructions and UTF-8 text plus a server framing allowance.
        upper_input = len(json.dumps(body, ensure_ascii=False).encode('utf-8')) + 8192
        if upper_input > 272000:
            raise BudgetUnavailable('SESSION_BUDGET_LONG_CONTEXT')
        # A string input has no content blocks where a breakpoint can be set.
        # On Luna, explicit-only caching without breakpoints bills ordinary input.
        uncached = body.get('prompt_cache_options') == {'mode': 'explicit'}
        ceiling = upper_input * (100 if uncached else 250) + output * 500
        account = sha256(owner.encode()).hexdigest()
        limit = self.session_limit
        if task == 'PRESESSION_PREPARATION':
            limit = self.prep_limit
        elif task != 'SESSION_REVIEW':
            limit -= self.review_hold
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            held, = db.execute('SELECT COALESCE(SUM(held),0) FROM session_text_reservations '
                               'WHERE account=?', (account,)).fetchone()
            if held + ceiling > limit:
                raise BudgetUnavailable('SESSION_DOLLAR_CAP')
            return db.execute('INSERT INTO session_text_reservations(account, held) VALUES(?,?)',
                              (account, ceiling)).lastrowid

    def settle(self, reservation, actual_usd):
        # A timeout, crash or missing price retains its full advance reservation.
        if actual_usd is None:
            return
        amount = int((Decimal(str(actual_usd)) * 10**9).to_integral_value(rounding=ROUND_CEILING))
        if amount < 0:
            raise BudgetUnavailable('SESSION_BUDGET_INVALID_USAGE')
        with closing(self._connect()) as db, db:
            db.execute('UPDATE session_text_reservations SET held=?,settled=1 '
                       'WHERE id=? AND settled=0', (amount, reservation))


def compact_review(packet):
    """Send the complete ordered transcript and field names once; keep validation local."""
    fields = ('turn_id', 'speaker', 'speaker_id', 'start_ms', 'end_ms', 'usable_evidence', 'text')
    turns = packet.get('transcript')
    if not turns or not all(row.keys() == set(fields) for row in turns):
        return packet
    return {**packet, 'transcript_columns': list(fields),
            'transcript': [[turn[key] for key in fields] for turn in turns]}
