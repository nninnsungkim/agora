"""Controlled public-audio follow-up; no production provider change or family records."""
import argparse
import asyncio
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from evaluations.speech_pilot.prepare import download, wav_bytes, pcm_bytes
from evaluations.speech_pilot.run import SONIOX_CONFIG, PublicPilotXAI, metrics, save, secret, soniox

REPORT = ROOT/'reports/real-speech-pipeline-20261112'
WORK = ROOT/'.local/speech-pipeline-20261112'
CONFIGS = {
    'off': dict(SONIOX_CONFIG),
    'default': dict(SONIOX_CONFIG, enable_endpoint_detection=True,
        endpoint_latency_adjustment_level=0, endpoint_sensitivity=0., max_endpoint_delay_ms=2000),
    'responsive': dict(SONIOX_CONFIG, enable_endpoint_detection=True,
        endpoint_latency_adjustment_level=2, endpoint_sensitivity=.3, max_endpoint_delay_ms=1500),
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Budget:
    """Twelve attempts, $0.05 each including two no-audio harness failures; below original $1 cap."""
    def __init__(self):
        self.path = REPORT/'budget.json'
        self.rows = json.loads(self.path.read_text())['attempts'] if self.path.exists() else []

    def reserve(self, name, duration):
        if len(self.rows) >= 12 or any(r['name'] == name for r in self.rows):
            raise ValueError('Attempt cap reached or duplicate run; inspect existing evidence')
        row = dict(name=name, audio_seconds=duration, status='RESERVED_BEFORE_CONNECTION')
        self.rows.append(row)
        self.write()
        return row

    def write(self):
        save(self.path, dict(cap_usd=.60, reserved_usd=round(.05*len(self.rows), 2),
            invoice_verified=False, attempts=self.rows))


def prepare():
    REPORT.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    if (REPORT/'manifest.json').exists():
        raise ValueError('Do not replace a preregistered manifest')
    previous = json.loads((ROOT/'reports/real-soniox-pilot-20261112/manifest.json').read_text())
    child, adult = deepcopy(previous['fixtures'][0]), deepcopy(previous['fixtures'][-1])
    joined = bytearray()
    for segment in child['segments']:
        audio, _ = download(segment['url'])
        assert sha(audio) == segment['source_sha256']
        joined.extend(pcm_bytes(audio)); joined.extend(bytes(16000))
    assert sha(joined) == child['pcm_sha256']
    (WORK/(child['id']+'.wav')).write_bytes(wav_bytes(joined))
    joined[:] = bytes(len(joined)); joined.clear()
    # Fixed first 45 s contains all three original speakers. Selected before inference.
    raw, headers = download(adult['source_url'], headers={'Range': 'bytes=13440044-14880043'}, limit=1_440_000)
    content_range = next((v for k,v in headers.items() if k.lower() == 'content-range'), None)
    assert content_range == 'bytes 13440044-14880043/72952194' and len(raw) == 1_440_000
    adult.update(id='ami-es2002b-420-465', duration=45, source_byte_range=content_range,
        reference_words=[w for w in adult['reference_words'] if w['end_ms'] <= 45000])
    adult['reference'] = ' '.join(w['text'] for w in adult['reference_words'])
    audio = wav_bytes(raw)
    adult.update(pcm_sha256=sha(raw), wav_sha256=sha(audio))
    (WORK/(adult['id']+'.wav')).write_bytes(audio)
    save(REPORT/'manifest.json', dict(fixtures=[child, adult], soniox_settings=CONFIGS,
        pre_inference=True, app_scope='Public adult recording through virtual source, real app and real xAI',
        excluded=['private audio', 'microphone hardware', 'coaching model calls', 'family persistence']))
    print('Prepared fixed child reading and 45-second, three-speaker adult meeting.', flush=True)


async def direct(fixture, provider, name, config=None, audio=None):
    output = REPORT/(name+'.json')
    if output.exists():
        raise ValueError('Result already exists')
    if audio is None:
        audio = (WORK/(fixture['id']+'.wav')).read_bytes()
        assert sha(audio) == fixture['wav_sha256']
    budget = Budget(); attempt = budget.reserve(name, len(pcm_bytes(audio))/32000)
    events = []
    print('START '+name, flush=True)
    with (REPORT/(name+'-events.jsonl')).open('x', encoding='utf-8') as log:
        def record(row):
            events.append(deepcopy(row)); log.write(json.dumps(row)+'\n'); log.flush()
        try:
            if provider == 'soniox':
                result = await soniox(audio, secret('SONIOX_API_KEY'), record, config=config)
            else:
                adapter = PublicPilotXAI(fixture, secret('XAI_API_KEY'))
                result = await adapter.transcribe_async(audio, input_kind=fixture['input_kind'], on_event=record)
                result['telemetry']['retention_header'] = adapter.retention
            result.pop('events', None)
            row = dict(status='COMPLETE', actual_model_call=True, provider=provider,
                fixture=fixture['id'], pcm_sha256=sha(pcm_bytes(audio)), result=result,
                metrics=metrics(fixture, result, events, provider),
                endpoint_count=sum(t.get('text') == '<end>' for e in events for t in e['event'].get('tokens', [])))
        except Exception as error:
            row = dict(status='FAILED', actual_model_call=True, error_type=type(error).__name__,
                error_code=getattr(error, 'code', None), events_received=len(events))
        save(output, row); attempt['status'] = row['status']; budget.write()
        print(json.dumps(dict(name=name, status=row['status'],
            metrics=row.get('metrics', {}).get('comparable_text_errors'),
            final_delay=row.get('metrics', {}).get('final_word_delay'))), flush=True)
        if row['status'] != 'COMPLETE':
            raise ValueError('Real call failed; inspect evidence before retry')
        return row


async def endpoints():
    fixtures = json.loads((REPORT/'manifest.json').read_text())['fixtures']
    for i, fixture in enumerate(fixtures):
        for setting in (['off','default','responsive'] if i == 0 else ['responsive','default','off']):
            await direct(fixture, 'soniox', fixture['id']+'-soniox-'+setting, CONFIGS[setting])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'endpoints', 'xai-direct', 'xai-repeat', 'xai-captured'])
    parser.add_argument('--allow-paid-api', action='store_true')
    parser.add_argument('--allow-licensed-public-child-audio', action='store_true')
    args = parser.parse_args()
    if args.action == 'prepare':
        prepare()
    else:
        if not args.allow_paid_api:
            parser.error('--allow-paid-api required')
        if args.action == 'endpoints':
            if not args.allow_licensed_public_child_audio:
                parser.error('--allow-licensed-public-child-audio required')
            asyncio.run(endpoints())
        else:
            fixture = json.loads((REPORT/'manifest.json').read_text())['fixtures'][1]
            audio = None
            if args.action == 'xai-captured':
                audio = (WORK/'app-captured.wav').read_bytes()
                shift = json.loads((REPORT/'signal.json').read_text())['source_offset_ms']
                for word in fixture['reference_words']:
                    word['start_ms'] += shift; word['end_ms'] += shift
            asyncio.run(direct(fixture, 'xai', args.action, audio=audio))
