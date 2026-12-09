"""Prepare licensed, fixed public speech inputs; never call a speech provider."""
from io import BytesIO
import hashlib
import json
from pathlib import Path
import urllib.request
import wave

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / '.local/soniox-pilot-20261112'
REPORT = ROOT / 'reports/real-soniox-pilot-20261112'


def download(url, headers=None, limit=30_000_000):
    request = urllib.request.Request(url, headers={'User-Agent': 'LittleAgoraPublicSpeechPilot', **(headers or {})})
    with urllib.request.urlopen(request, timeout=35) as response:
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError('Source exceeds the bounded download size')
        return data, dict(response.headers)


def wav_bytes(pcm):
    output = BytesIO()
    with wave.open(output, 'wb') as target:
        target.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        target.writeframes(pcm)
    return output.getvalue()


def pcm_bytes(audio):
    with wave.open(BytesIO(audio), 'rb') as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, 16000):
            raise ValueError('Source must already be mono 16 kHz PCM16')
        return source.readframes(source.getnframes())


def main():
    if (REPORT / 'manifest.json').exists():
        raise SystemExit('Manifest already exists. Do not change inputs after inference.')
    WORK.mkdir(parents=True, exist_ok=True)
    REPORT.mkdir(parents=True, exist_ok=True)
    commit = json.loads(download('https://api.github.com/repos/jimbozhang/speechocean762/commits/main')[0])['sha']
    base = f'https://raw.githubusercontent.com/jimbozhang/speechocean762/{commit}/'
    metadata = {}
    hashes = {}
    for name in ('spk2age', 'utt2spk', 'wav.scp', 'text'):
        raw, _ = download(base + 'test/' + name)
        hashes[name] = hashlib.sha256(raw).hexdigest()
        metadata[name] = dict(line.split(maxsplit=1) for line in raw.decode().splitlines())
    ages = {k: int(v) for k, v in metadata['spk2age'].items()}
    chosen = [min(k for k, v in ages.items() if v == age) for age in (7, 9, 11)]
    chosen.append(min(k for k, v in ages.items() if v >= 18))
    fixtures = []
    for speaker in chosen:
        ids = sorted(k for k, v in metadata['utt2spk'].items()
                     if v == speaker and len(metadata['text'][k].split()) >= 5)[:6]
        if len(ids) != 6:
            raise ValueError('Not enough predetermined utterances')
        pcm = bytearray()
        segments = []
        for uid in ids:
            url = base + metadata['wav.scp'][uid]
            raw, _ = download(url)
            source_pcm = pcm_bytes(raw)
            start = len(pcm) / 32
            pcm.extend(source_pcm)
            segments.append(dict(id=uid, speaker_id=speaker, start_ms=start,
                                 end_ms=len(pcm)/32, text=metadata['text'][uid],
                                 url=url, source_sha256=hashlib.sha256(raw).hexdigest()))
            pcm.extend(bytes(16000))  # Half-second gap between original clips.
        fid = f'speechocean-age-{ages[speaker]}-{speaker}'
        audio = wav_bytes(pcm)
        (WORK / (fid + '.wav')).write_bytes(audio)
        fixtures.append(dict(id=fid, dataset='speechocean762', age=ages[speaker],
            input_kind='PUBLIC_LICENSED_CHILD_AUDIO' if ages[speaker] < 18 else 'PUBLIC_LICENSED_ADULT_AUDIO',
            license='CC-BY-4.0', license_url='https://www.openslr.org/101/',
            attribution='Junbo Zhang et al., speechocean762, Interspeech 2021',
            source_revision=commit, segments=segments, duration=len(pcm)/32000,
            pcm_sha256=hashlib.sha256(pcm).hexdigest(), wav_sha256=hashlib.sha256(audio).hexdigest(),
            reference=' '.join(s['text'] for s in segments),
            reference_kind='PUBLISHED_READING_TARGET_NOT_INDEPENDENT_VERBATIM',
            construction='Six real utterances from one speaker; 500 ms silence between. Not a natural conversation.',
            limitations=['Mandarin L1 reading English', 'Reference can differ from words actually spoken',
                         'One speaker per stream; no multi-speaker accuracy claim']))
        pcm[:] = bytes(len(pcm))

    # Reuse the previously fixed AMI excerpt and publisher word annotations.
    previous = json.loads((ROOT/'reports/real-xai-stt-20261108/plan.json').read_text())
    old = next(f for f in previous['fixtures'] if f['id'] == 'ES2002b')
    url = old['provenance']['url']
    first = 13_440_044
    count = 90 * 32000
    raw, headers = download(url, {'Range': f'bytes={first}-{first+count-1}'})
    content_range = next((v for k, v in headers.items() if k.lower() == 'content-range'), '')
    if not content_range.startswith(f'bytes {first}-{first+count-1}/') or len(raw) != count:
        raise ValueError('AMI source did not return the exact requested PCM range')
    source_report = json.loads((ROOT/'reports/real-audio-ami-20261107/asr.json').read_text())
    words = next(c['reference_words'] for c in source_report['clips'] if c['meeting'] == 'ES2002b')
    words = [w for w in words if 0 <= w['start_ms'] <= w['end_ms'] <= 90_000]
    audio = wav_bytes(raw)
    fid = 'ami-es2002b-420-510'
    (WORK/(fid+'.wav')).write_bytes(audio)
    fixtures.append(dict(id=fid, dataset='AMI', input_kind='PUBLIC_LICENSED_ADULT_AUDIO',
        license='CC-BY-4.0', license_url='https://groups.inf.ed.ac.uk/ami/corpus/',
        attribution='AMI Meeting Corpus, ES2002b, mixed headset channels, 420–510 seconds',
        duration=90, pcm_sha256=hashlib.sha256(raw).hexdigest(), wav_sha256=hashlib.sha256(audio).hexdigest(),
        reference=' '.join(w['text'] for w in words), reference_words=words,
        reference_kind='PUBLISHER_WORD_TRANSCRIPT_TIME_ORDER',
        source_url=url, source_byte_range=content_range,
        limitations=['Adult meeting stress test', 'Overlaps make time-ordered WER order-sensitive',
                     'Previously tested excerpt; not an unseen holdout']))
    manifest = dict(schema_version='speech.pilot.v1', prepared_before_inference=True,
        selection='First test-set speaker at ages 7, 9, 11 and first adult; first six sorted utterance IDs with >=5 reference words. Fixed first 90 seconds of earlier AMI excerpt.',
        dataset_metadata_sha256=hashes, fixtures=fixtures,
        providers=['soniox-stt-rt-v6', 'xai-grok-voice-transcribe-2.0'],
        input='Identical mono 16 kHz PCM16 per pair; real-time paced 100 ms packets; separate serial runs',
        budget=dict(max_usd=1, max_attempts=10, conservative_reservation_per_attempt_usd=.10),
        no_microphone=True, no_added_noise=True, no_custom_denoising=True,
        coaching='DISABLED', family_persistence='DISABLED',
        raw_audio_cleanup='Delete prepared WAV files after execution; retain hashes and text-only diagnostics')
    (REPORT/'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print(json.dumps(dict(fixtures=[dict(id=f['id'],seconds=f['duration']) for f in fixtures],
                          total_audio_seconds=sum(f['duration'] for f in fixtures))))


if __name__ == '__main__':
    main()
