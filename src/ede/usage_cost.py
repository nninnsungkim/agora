"""Estimates for completed text Responses. Source rates are USD per million tokens."""
from math import isfinite
from contextlib import contextmanager
from contextvars import ContextVar
import os


_live_session = ContextVar('agora_live_cost_session', default=None)


@contextmanager
def measure_session(session_id):
    """Attribute requests locally to the owning worker, including late completions."""
    token = _live_session.set(session_id)
    try:
        yield
    finally:
        _live_session.reset(token)


def measured_session():
    return _live_session.get()


STANDARD = {
    'gpt-6.2-astra': (8.0, .40, 10.0, 20.0, 40.0),
    'gpt-6.1-terra': (1.0, .05, 1.25, 2.50, 5.0),
    'gpt-6-luna': (.10, .01, .125, .25, .50),
    'gpt-5.4-mini': (.75, .075, .75, .75, 4.50),
}


def estimate(record, main_model, *, text_only=True, standard_only=False):
    result = {'estimated_cost_usd': None}
    usage = record.get('usage') or {}
    if not isinstance(usage, dict):
        return result
    tokens, out = usage.get('input_tokens'), usage.get('output_tokens')
    if any(type(n) is not int or n < 0 for n in (tokens, out)):
        return result
    requested = record['requested_model']
    prefix = 'EDE_' if requested == main_model else 'EDE_FAST_CARD_' if record['task'] == 'LIVE_CARD' else None
    if prefix and not standard_only:
        rates = [os.environ.get(prefix + key + '_USD_PER_MILLION') for key in ('INPUT','OUTPUT')]
        if any(rates):
            try:
                inp, output = map(float, rates)
                if min(inp, output) < 0 or not all(map(isfinite, (inp, output))):
                    raise ValueError
                return dict(estimated_cost_usd=(tokens*inp + out*output)/1_000_000, cost_basis='CONFIGURED_FLAT_RATES')
            except (TypeError, ValueError):
                return dict(result, cost_note='Incomplete or invalid configured prices')
    returned = record.get('model')
    if (requested not in STANDARD or not text_only or tokens > 272_000
            or record.get('service_tier') not in (None, 'default', 'standard')
            or returned != requested and (requested, returned) != ('gpt-5.4-mini', 'gpt-5.4-mini-2026-03-17')):
        return result
    details = usage.get('input_tokens_details') or {}
    if not isinstance(details, dict):
        return result
    cached = details.get('cached_tokens')
    writes = details.get('cache_write_tokens', 0 if requested == 'gpt-5.4-mini' else None)
    if any(type(n) is not int or n < 0 for n in (cached, writes)) or cached + writes > tokens:
        return result
    ttls = details.get('cache_write_tokens_details') or {}
    if not isinstance(ttls, dict):
        return result
    short, long = (ttls.get(k, 0) for k in ('ttl_30m_tokens','ttl_12h_tokens'))
    if any(type(n) is not int or n < 0 for n in (short, long)):
        return result
    if writes != short + long:
        if requested == 'gpt-5.4-mini' and not ttls:
            short, long = writes, 0  # Both lengths use ordinary input rates.
        else:
            return result
    counts = (tokens-cached-writes, cached, short, long, out)
    amount = sum(count*rate for count,rate in zip(counts, STANDARD[requested]))/1_000_000
    return dict(estimated_cost_usd=amount, cost_basis='STANDARD_TEXT_LIST_PRICE',
                cost_rates_as_of={'gpt-6.2-astra':'2026-12-02','gpt-6-luna':'2026-12-01'}.get(requested, '2026-11-29'),
                cost_rates_source='https://developers.openai.com/api/docs/models/'+requested)
