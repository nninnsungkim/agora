"""Local native streaming boundary for the adult transcription comparison.

No downloads at runtime, no microphone ownership, no text repair or confidence invention.
"""
from array import array
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
from time import monotonic

from .speech_errors import SpeechUnavailable


def speaker_segments(line):
    """Preserve the full text and label only the byte ranges actually attributed.

    Native offsets are UTF-8 bytes, not Python characters. Word timing overlap is
    preferred by the SDK because some native character ranges cover only a prefix.
    Never extend a prefix assignment to an entire line or guess across a gap.
    """
    raw = line.text.encode('utf-8')
    spans = line.speaker_spans or []
    words = getattr(line, 'words', None) or []
    ranges = []
    cursor = 0
    for word in words:
        token = word.word.strip().encode('utf-8')
        at = raw.find(token, cursor) if token else -1
        if at < 0:
            continue
        cursor = at + len(token)
        matches = [(max(0, min(word.end, s.start_time+s.duration)-max(word.start, s.start_time)), s) for s in spans]
        overlap, span = max(matches, key=lambda item:item[0], default=(0,None))
        if overlap > 0 and span.speaker_index >= 0:
            ranges.append((at,cursor,span.speaker_index,str(span.speaker_id)))
    if not words:
        for span in spans:
            begin, end = span.start_char, span.end_char
            if 0 <= begin < end <= len(raw) and span.speaker_index >= 0:
                ranges.append((begin,end,span.speaker_index,str(getattr(span,'speaker_id',span.speaker_index))))
    result = []
    cursor = 0
    for begin,end,speaker,sid in sorted(ranges):
        if begin < cursor:
            continue
        try:
            gap = raw[cursor:begin].decode('utf-8')
            text = raw[begin:end].decode('utf-8')
        except UnicodeDecodeError:
            continue
        if gap:
            if result and not gap.strip():result[-1]['text'] += gap
            else:result.append(dict(speaker=None,speaker_id=None,text=gap))
        if result and result[-1]['speaker_id']==sid:
            result[-1]['text'] += text
        else:result.append(dict(speaker=speaker,speaker_id=sid,text=text))
        cursor=end
    if cursor<len(raw):result.append(dict(speaker=None,speaker_id=None,text=raw[cursor:].decode('utf-8')))
    return result


class MoonshineSpeech:
    def __init__(self, manifest=None):
        self.path = Path(manifest or Path(__file__).resolve().parents[1] / '.local/moonshine-models/manifest.json')
        self.model = None
        self.error = None

    def prepare(self):
        if self.model is not None:
            return
        try:
            from moonshine_voice import Transcriber, ModelArch
            manifest = json.loads(self.path.read_text(encoding='utf-8'))
            if (manifest['version'] != '0.1.6' or version('moonshine-voice') != '0.1.6'
                    or manifest['language'] != 'en' or manifest['architecture'] != int(ModelArch.MEDIUM_STREAMING)):
                raise ValueError('Unexpected model configuration')
            for name, digest in manifest['sha256'].items():
                path = (self.path.parent / name).resolve()
                if not path.is_relative_to(self.path.parent.resolve()) or sha256(path.read_bytes()).hexdigest() != digest:
                    raise ValueError('Model file changed')
            self.model = Transcriber(manifest['model_path'], model_arch=ModelArch.MEDIUM_STREAMING,
                update_interval=.5, options={'identify_speakers': 'true', 'word_timestamps': 'true',
                    'diarization_model_dir': manifest['speaker_path'], 'return_audio_data': 'false',
                    'log_output_text': 'false', 'log_api_calls': 'false', 'ort_providers': 'CPU',
                    'diarization_cluster_window_sec': '60'})
        except Exception as exc:
            self.error = type(exc).__name__
            raise SpeechUnavailable('Moonshine could not load. Run scripts/setup-moonshine.py in the comparison environment.',
                                    code='MOONSHINE_LOAD_FAILED') from exc

    def open_capture(self, session_id, stream_id, speaker, start_ms, speakers):
        self.prepare()
        return MoonshineCapture(self.model.create_stream(update_interval=.5), stream_id, start_ms)


class MoonshineCapture:
    def __init__(self, stream, stream_id, start_ms):
        self.stream = stream
        self.stream_id = stream_id
        self.start_ms = start_ms
        self.events = []
        self.failure = False
        self.started = False
        stream.add_listener(self.on_event)

    def on_event(self, event):
        line = getattr(event, 'line', None)
        if type(event).__name__ == 'Error':
            self.failure = True
            return
        if line is None or not line.text.strip():
            return
        spans = speaker_segments(line)
        self.events.append(dict(turn_id=self.stream_id+':'+str(line.line_id), text=line.text,
            event_type='TRANSCRIPT_FINAL' if line.is_complete else 'TRANSCRIPT_PARTIAL',
            start_ms=self.start_ms+round(line.start_time*1000),
            end_ms=self.start_ms+round((line.start_time+line.duration)*1000),
            speaker_id=None, speaker_spans=spans, asr_confidence=None,
            received_monotonic=monotonic()))

    def accept(self, audio):
        if not self.started:
            self.stream.start()
            self.started = True
        samples = array('h', audio)
        floats = array('f', (sample/32768 for sample in samples))
        try:
            self.stream.add_audio(floats, 16000)
        finally:
            for data in (samples, floats):
                data[:] = array(data.typecode, [0]) * len(data)
        return self.poll_events()

    def poll_events(self):
        if self.failure:
            raise SpeechUnavailable('Moonshine could not transcribe this capture.', code='MOONSHINE_INFERENCE_FAILED')
        events, self.events = self.events, []
        return events

    def finish(self):
        if self.started:
            self.stream.stop()
        return self.poll_events()

    def release(self):
        self.stream.remove_all_listeners()
        self.stream.close()
        self.events.clear()
