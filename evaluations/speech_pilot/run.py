"""Bounded public-audio pilot. This is not the app's microphone or family service."""
import argparse
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from decimal import Decimal
import hashlib
import json
import math
import os
from pathlib import Path
import re
from statistics import median
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.xai_speech import XAIStreamingSpeech, PUBLIC_AUDIO, _pcm, _zdr
from src.voice_benchmark import word_errors, word_error_alignment, tokens
from src.stt_diagnostics import matched_word_speakers
from evaluations.speech_pilot.prepare import WORK, REPORT

SONIOX_CONFIG = dict(model='stt-rt-v6', audio_format='pcm_s16le', sample_rate=16000,
    num_channels=1, language_hints=['en'], language_hints_strict=True,
    enable_speaker_diarization=True, enable_endpoint_detection=False)


def save(path, data):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')
    temporary.replace(path)


def secret(name):
    value = os.environ.get(name)
    if not value and sys.platform == 'win32':
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as key:
                value = winreg.QueryValueEx(key, name)[0]
        except OSError:
            pass
    if not isinstance(value, str) or not value.strip():
        raise ValueError(name + ' is missing')
    return value.strip()


class Budget:
    """Persist before every attempt; failed calls remain charged against the cap."""
    def __init__(self):
        self.path = REPORT/'budget.json'
        self.rows = json.loads(self.path.read_text())['attempts'] if self.path.exists() else []

    def reserve(self, provider, fixture):
        if len(self.rows) >= 10:
            raise ValueError('Pilot attempt/budget cap reached')
        row = dict(attempt=len(self.rows)+1, provider=provider, fixture=fixture['id'],
                   audio_seconds=fixture['duration'], reserved_usd='0.10',
                   status='RESERVED_BEFORE_CONNECTION')
        self.rows.append(row)
        self.write()
        return row

    def write(self):
        save(self.path, dict(cap_usd=1, reserved_usd=str(Decimal('.10')*len(self.rows)),
                            invoice_verified=False, attempts=self.rows))


def receipt_matches(key):
    path = ROOT/'.local/xai-zdr-confirmation.json'
    if not path.exists():
        return False
    receipt = json.loads(path.read_text())
    return (receipt.get('key_sha256') == hashlib.sha256(key.encode()).hexdigest()
            and receipt.get('status') == 'ACTIVE'
            and receipt.get('source') == 'USER_CONFIRMED_CONSOLE_ACTIVE')


class PublicPilotXAI(XAIStreamingSpeech):
    """Explicit new public-child pilot scope; production adult/family gates unchanged.

    The founder authorized this licensed public-child comparison on 2026-11-12.
    The existing key-bound Console receipt is account evidence, not a provider
    header or permission to record private families. Explicit false still blocks.
    """
    def __init__(self, fixture, key):
        self.fixture = fixture
        self.retention = None
        from websockets.asyncio.client import connect

        @asynccontextmanager
        async def guarded_connector(*args, **kwargs):
            async with connect(*args, **kwargs) as socket:
                self.retention = _zdr(socket.response.headers)
                if self.retention == 'false' or (self.retention != 'true' and not receipt_matches(key)):
                    raise ValueError('XAI retention evidence unavailable; no audio sent')
                yield socket

        super().__init__(allow_paid_api=True, allow_public_audio_upload=True, key=key,
                         connector=guarded_connector, filler_words=False)

    def _scope(self, input_kind):
        if input_kind != self.fixture['input_kind'] or self.fixture.get('license') != 'CC-BY-4.0':
            raise ValueError('Only the fixed licensed public pilot inputs are authorized')
        if input_kind not in (PUBLIC_AUDIO, 'PUBLIC_LICENSED_CHILD_AUDIO'):
            raise ValueError('Private/family audio is not authorized')


def soniox_words(final_tokens):
    """Join native subword pieces before word-level scoring; keep their metadata."""
    text = ''.join(t['text'] for t in final_tokens)
    spans = []
    offset = 0
    for token in final_tokens:
        spans.append((offset, offset+len(token['text']), token))
        offset += len(token['text'])
    words = []
    for match in re.finditer(r"[A-Za-z0-9]+(?:['’][A-Za-z0-9]+)*", text):
        pieces = [t for start, end, t in spans if start < match.end() and end > match.start()]
        timed = [t for t in pieces if isinstance(t.get('start_ms'), (int, float))
                 and isinstance(t.get('end_ms'), (int, float))]
        if not timed:
            continue
        speakers = {t.get('speaker') for t in timed if t.get('speaker') is not None}
        words.append(dict(text=match.group(), start=min(t['start_ms'] for t in timed)/1000,
            end=max(t['end_ms'] for t in timed)/1000,
            speaker=next(iter(speakers)) if len(speakers) == 1 else None,
            final_received_ms=max(t['received_ms'] for t in timed)))
    return text, words


async def soniox(audio, key, record, *, config=None):
    from websockets.asyncio.client import connect
    settings = deepcopy(SONIOX_CONFIG if config is None else config)
    pcm, duration = _pcm(audio)
    sender = None
    native = []
    began = perf_counter()
    sent = 0
    send_lags = []
    try:
        async with connect('wss://stt-rt.soniox.com/transcribe-websocket',
                additional_headers={'Authorization': 'Bearer '+key}, open_timeout=15,
                close_timeout=2, max_size=1_000_000) as socket:
            await socket.send(json.dumps(settings))
            epoch = perf_counter()

            async def send():
                nonlocal sent
                for offset in range(0, len(pcm), 3200):
                    end = min(len(pcm), offset+3200)
                    due = epoch+end/32000
                    await asyncio.sleep(max(0, due-perf_counter()))
                    send_lags.append(max(0, (perf_counter()-due)*1000))
                    await socket.send(bytes(pcm[offset:end]))
                    sent = end
                await socket.send('')

            sender = asyncio.create_task(send())
            deadline = epoch+duration+30
            received_bytes = 0
            while perf_counter() < deadline:
                if sender.done() and sender.exception():
                    raise ValueError('SONIOX_AUDIO_SEND_FAILED')
                try:
                    raw = await asyncio.wait_for(socket.recv(), min(1, max(.01, deadline-perf_counter())))
                except asyncio.TimeoutError:
                    continue
                received_bytes += len(raw)
                if received_bytes > 10_000_000:
                    raise ValueError('SONIOX_RESPONSE_LIMIT')
                event = json.loads(raw)
                stamp = round((perf_counter()-epoch)*1000, 3)
                record(dict(received_ms=stamp, audio_sent_ms=sent/32, event=event))
                if event.get('error_code'):
                    raise ValueError('SONIOX_'+str(event.get('error_type', event['error_code'])))
                for token in event.get('tokens', []):
                    if token.get('is_final') and token.get('text') not in ('<end>', '<fin>'):
                        native.append(dict(token, received_ms=stamp))
                if len(native) > 10_000:
                    raise ValueError('SONIOX_TOKEN_LIMIT')
                if event.get('finished'):
                    await sender
                    if sent != len(pcm):
                        raise ValueError('SONIOX_DONE_BEFORE_FULL_AUDIO')
                    text, words = soniox_words(native)
                    return dict(text=text, words=words, final_tokens=native,
                        telemetry=dict(settings=settings, elapsed_ms=round((perf_counter()-began)*1000, 3),
                            connection_ms=round((epoch-began)*1000, 3),
                            max_send_lag_ms=max(send_lags, default=0), audio_sent_ms=sent/32,
                            retention_evidence='PUBLISHED_NO_RETENTION_POLICY_REALTIME_API',
                            first_text_clock='AFTER_CONFIGURATION_SENT', final_response=event))
            raise ValueError('SONIOX_FINAL_TIMEOUT')
    finally:
        if sender and not sender.done():
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)
        pcm[:] = bytes(len(pcm))
        pcm.clear()


def distribution(values):
    return dict(count=len(values), median_ms=median(values) if values else None,
        p95_ms=sorted(values)[math.ceil(.95*len(values))-1] if values else None,
        negative_observations=sum(v < 0 for v in values))


def comparable_text(text):
    """Scoring only: common hesitation removal and standalone 0–9 equivalence.

    Keep the raw provider transcript and primary strict score. Do not erase
    negations, repeats, acknowledgements such as uh-huh, or self-corrections.
    """
    text = re.sub(r'(?<![\w-])(?:um|uh|erm|er)(?![\w-])', ' ', text, flags=re.I)
    digits = dict(zip('0123456789', ['zero','one','two','three','four','five','six','seven','eight','nine']))
    return ' '.join(digits.get(t, t) for t in tokens(text))


def metrics(fixture, result, events, provider):
    words = result['words']
    first = None
    for row in events:
        event = row['event']
        text = event.get('text', '') if provider == 'xai' else ''.join(t['text'] for t in event.get('tokens', []))
        if tokens(text):
            first = row['received_ms']
            break
    if provider == 'soniox':
        delays = [w['final_received_ms']-w['end']*1000 for w in words]
    else:
        delays = []
        # First final receipt for each exact native word span, without counting repeated final packets.
        seen = set()
        for row in events:
            event = row['event']
            if not (event.get('is_final') or event.get('type') == 'transcript.done'):
                continue
            for w in event.get('words', []):
                identity = (w.get('text'), w.get('start'), w.get('end'))
                if identity not in seen and tokens(w.get('text', '')):
                    seen.add(identity)
                    delays.append(row['received_ms']-w['end']*1000)
    score = word_errors(fixture['reference'], result['text'])
    out = dict(reference_text_errors=score, reference_kind=fixture['reference_kind'],
        comparable_text_errors=word_errors(comparable_text(fixture['reference']), comparable_text(result['text'])),
        edits=word_error_alignment(fixture['reference'], result['text']),
        first_text_ms=first, final_word_delay=distribution(delays),
        delay_definition='Provider-estimated word end to client receipt; not independent speech-end or screen latency',
        predicted_speaker_count=len({w['speaker'] for w in words if w.get('speaker') is not None}),
        words_without_speaker=sum(w.get('speaker') is None for w in words))
    if 'reference_words' in fixture:
        out['speaker_diagnostic'] = matched_word_speakers(fixture['reference_words'], words)
    else:
        out['speaker_diagnostic'] = dict(expected_speakers=1, multi_speaker_accuracy='NOT_MEASURED')
    return out


async def run(args):
    if not args.allow_paid_api or not args.allow_licensed_public_child_audio:
        raise ValueError('Explicit pilot permissions required')
    manifest = json.loads((REPORT/'manifest.json').read_text())
    budget = Budget()
    keys = {p: secret(name) for p, name in [('soniox', 'SONIOX_API_KEY'), ('xai', 'XAI_API_KEY')]}
    for index, fixture in enumerate(manifest['fixtures']):
        if args.fixture and fixture['id'] != args.fixture:
            continue
        audio = (WORK/(fixture['id']+'.wav')).read_bytes()
        if hashlib.sha256(audio).hexdigest() != fixture['wav_sha256']:
            raise ValueError('Input hash changed')
        # Alternate provider order across fixtures; never run CPU-heavy competitors concurrently.
        providers = ['soniox', 'xai'] if index % 2 == 0 else ['xai', 'soniox']
        for provider in providers:
            stem = fixture['id']+'-'+provider
            output = REPORT/(stem+'.json')
            if output.exists():
                continue
            attempt = budget.reserve(provider, fixture)
            events = []
            print(json.dumps(dict(status='START', fixture=fixture['id'], provider=provider)), flush=True)
            with (REPORT/(stem+'-events.jsonl')).open('x', encoding='utf-8') as log:
                def record(row):
                    events.append(deepcopy(row))
                    log.write(json.dumps(row, ensure_ascii=False)+'\n')
                    log.flush()
                try:
                    if provider == 'soniox':
                        result = await soniox(audio, keys[provider], record)
                    else:
                        adapter = PublicPilotXAI(fixture, keys[provider])
                        result = await adapter.transcribe_async(audio, input_kind=fixture['input_kind'], on_event=record)
                        result['telemetry']['retention_evidence'] = ('PROVIDER_HEADER' if adapter.retention == 'true'
                            else 'KEY_BOUND_USER_CONFIRMED_CONSOLE_ACTIVE_PUBLIC_PILOT_ONLY')
                    result.pop('events', None)
                    row = dict(status='COMPLETE', fixture=fixture['id'], provider=provider,
                        actual_model_call=True, input_kind=fixture['input_kind'],
                        pcm_sha256=fixture['pcm_sha256'], result=result,
                        metrics=metrics(fixture, result, events, provider))
                except Exception as error:
                    # Exception strings may contain credential-bearing request objects. Retain type/code only.
                    row = dict(status='FAILED', fixture=fixture['id'], provider=provider,
                        actual_model_call=True, error_type=type(error).__name__,
                        error_code=str(error) if isinstance(error, ValueError) else getattr(error, 'code', None),
                        http_status=getattr(getattr(error, 'response', None), 'status_code', None),
                        received_events=len(events))
                save(output, row)
                attempt['status'] = row['status']
                budget.write()
                print(json.dumps(dict(status=row['status'],fixture=fixture['id'],provider=provider,
                    reference_error_rate=row.get('metrics',{}).get('reference_text_errors',{}).get('wer'),
                    error_type=row.get('error_type'),error_code=row.get('error_code'))), flush=True)
                if row['status'] != 'COMPLETE':
                    raise SystemExit('Pilot stopped on a real failure. Inspect saved events before any retry.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--allow-paid-api', action='store_true')
    parser.add_argument('--allow-licensed-public-child-audio', action='store_true')
    parser.add_argument('--fixture')
    asyncio.run(run(parser.parse_args()))
