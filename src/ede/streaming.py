"""Bounded Responses SSE decoder. Partial JSON is never a display candidate."""
import json
from time import perf_counter


def completed_response(response, telemetry, started, *, max_bytes=2_000_000):
    total, data_lines, count = 0, [], 0
    for raw in response:
        total += len(raw)
        if total > max_bytes:
            raise ValueError('STREAM_TOO_LARGE')
        line = raw.decode('utf-8').rstrip('\r\n')
        if line.startswith('data:'):
            data_lines.append(line[5:].lstrip())
        elif not line and data_lines:
            data = '\n'.join(data_lines)
            data_lines.clear()
            if data == '[DONE]':
                break
            event = json.loads(data)
            count += 1
            telemetry['stream_events'] = count
            kind = event.get('type')
            if kind == 'response.output_text.delta' and 'first_delta_ms' not in telemetry:
                telemetry['first_delta_ms'] = round((perf_counter()-started)*1000,3)
            if kind in ('error','response.failed','response.incomplete','response.refusal.delta','response.refusal.done'):
                # An HTTP 200 can still carry a terminal account error. Keep its
                # machine code for diagnosis; provider messages may contain input.
                body = event.get('response')
                nested = body.get('error') if isinstance(body, dict) else None
                # Failed generations still incur usage when the provider reports it.
                # Keep only metering fields, never incomplete wording or messages.
                if kind in ('response.failed', 'response.incomplete') and isinstance(body, dict):
                    if isinstance(body.get('usage'), dict):
                        usage = body['usage']
                        metered = {k: usage[k] for k in ('input_tokens','output_tokens','total_tokens')
                                   if type(usage.get(k)) is int}
                        source = usage.get('input_tokens_details')
                        if isinstance(source, dict):
                            inputs = {k: source[k] for k in ('cached_tokens','cache_write_tokens')
                                      if type(source.get(k)) is int}
                            ttls = source.get('cache_write_tokens_details')
                            if isinstance(ttls, dict):
                                inputs['cache_write_tokens_details'] = {k:ttls[k] for k in
                                    ('ttl_30m_tokens','ttl_12h_tokens') if type(ttls.get(k)) is int}
                            metered['input_tokens_details'] = inputs
                        telemetry['usage'] = metered
                        for field in ('model', 'service_tier', 'status'):
                            if isinstance(body.get(field), str):
                                telemetry[field] = body[field]
                    details = body.get('incomplete_details')
                    if isinstance(details, dict) and details.get('reason') in ('max_output_tokens', 'content_filter'):
                        telemetry['incomplete_reason'] = details['reason']
                detail = event.get('error') or nested or event
                if isinstance(detail, dict):
                    for field in ('type', 'code'):
                        value = detail.get(field)
                        if value in ('credit_balance_exhausted', 'insufficient_quota', 'rate_limit_exceeded'):
                            telemetry['provider_error_' + field] = value
                raise ValueError('STREAM_FAILED_OR_REFUSED')
            if kind == 'response.completed':
                payload = event['response']
                if payload.get('status') != 'completed':
                    raise ValueError('STREAM_INCOMPLETE')
                return payload
    raise ValueError('STREAM_ENDED_WITHOUT_COMPLETION')
