"""Deterministic examples for the offline desktop rehearsal distribution."""
from html import escape
import json
from queue import Empty, Queue

from src.ede.contracts import empty_attentive_guidance
from src.ede.reasoner import ProviderError
from src.family.workbench_preview import prepare_preview
from src.soniox_live import SonioxLiveSpeech


class SampleWorkbench:
    def new_connection(self):
        return SampleWorkbench()

    def close(self):
        pass

    def run(self, chat, text, history, actions, on_dispatched):
        on_dispatched()
        if actions.cancelled:
            return 'STOPPED', [], None
        ko = any('\uac00' <= char <= '\ud7a3' for char in text)
        is_counter = any(word in text.casefold() for word in ('counter', 'bridge', '카운터', '다리'))
        revision = bool(actions.previous_preview)
        if is_counter or (revision and 'Bridge counter' in actions.previous_preview):
            title, button, result = 'Bridge counter', 'Count', '9' if revision else '8'
        else:
            title, button = 'Rain keys', 'Play rain'
            result = '220' if revision else '440'
        if not is_counter and title == 'Rain keys':
            action = f"const a=new AudioContext();const o=a.createOscillator();const g=a.createGain();g.gain.value=.03;o.frequency.value={result};o.connect(g).connect(a.destination);o.start();o.stop(a.currentTime+.18);"
            result += ' Hz'
        else:
            action = ''
        html = ('<!doctype html><html><head><meta charset="utf-8"><title>'+title+'</title></head><body>'
                '<button id="go">'+escape(button)+'</button><output id="result"></output><script>'
                'document.querySelector("#go").onclick=()=>{'+action+
                'document.querySelector("#result").textContent='+json.dumps(result)+';};</script></body></html>')
        actions.preview = prepare_preview(dict(title=title, html=html))
        reply = '연습용 작품이에요. 버튼을 눌러 봐요.' if ko else 'Try the button in this sample project.'
        return 'COMPLETE', [reply], None


class SampleSocket:
    def __init__(self):
        self.messages = Queue()
        self.words = ()
        self.sent = False
        self.received = 0

    def send(self, data):
        if isinstance(data, str):
            if data.startswith('{'):
                ko = json.loads(data).get('language_hints') == ['ko']
                self.words = ('어느 소리가 빗소리처럼 들려?', '처음 소리가 작으면 더 빗소리 같아.') if ko else (
                    'Which sound seems more like rain?', 'It sounds more like rain when it starts softly.')
            elif not data:
                self.messages.put(json.dumps(dict(finished=True)))
        elif isinstance(data, bytes):
            self.received += len(data)
            if self.sent or not self.words or self.received < 32000:
                return
            self.sent = True
            tokens = [dict(text=(' ' if number else '')+value, speaker=str(number), start_ms=number*400,
                           end_ms=number*400+350, confidence=.99, is_final=True)
                      for number,value in enumerate(self.words)]
            self.messages.put(json.dumps(dict(tokens=[*tokens, dict(text='<end>',is_final=True)])))

    def recv(self, timeout=None):
        try:
            return self.messages.get(timeout=timeout)
        except Empty:
            raise TimeoutError from None

    def close(self):
        pass


class SampleSpeech(SonioxLiveSpeech):
    def __init__(self):
        super().__init__(allow_paid_api=True, key='local-sample', connector=lambda *a, **k: SampleSocket(),
                         audio_enabled=True)
        self.verified = True

    def readiness(self, language='en'):
        return dict(super().readiness(language), enabled=True,
                    message='검사용 대화가 들어와요. 마이크는 열지 않아요.' if language=='ko' else
                            'The rehearsal uses sample dialogue. Your microphone stays off.')

    def verify_retention(self, language='en'):
        return self.readiness(language)


class SampleCoach:
    """Return only authored responses. The regular Reasoner and Governor validate delivery."""
    mode = 'OFFLINE_REHEARSAL'
    model = 'offline-rehearsal'
    prompt = 'Fixed local rehearsal responses.'
    max_output_tokens = 2000
    max_calls = 30
    calls = 0

    def __init__(self):
        self.telemetry = []

    def check_connection(self):
        return dict(enabled=True, code='OFFLINE_REHEARSAL', message='Local rehearsal; no model requests.')

    def request(self, packet, *, task, output_schema, **options):
        ko = packet.get('language') == 'ko'
        if task == 'SESSION_REVIEW':
            turns = [turn for turn in packet['transcript'] if turn['usable_evidence'] and turn['speaker']=='CHILD']
            words = '창문을 열고 닫았을 때 소리를 비교해 볼까?' if ko else 'What would the rain sound like through an open window?'
            return dict(state_version=packet['state_version'],keep_doing=None,try_next_time=None,
                        revisit=dict(message=words,evidence_turn_ids=[turns[-1]['turn_id']]) if turns else None)
        if task == 'LIVE_CARD':
            return dict.fromkeys(output_schema['properties'])
        if task in ('COACHING', 'LIVE_LEDGER'):
            result = dict(empty_attentive_guidance(packet), speaker_assignments=[])
            turns = packet['session_evidence']
            for turn in turns:
                if turn['speaker']=='OTHER':
                    result['speaker_assignments'].append(dict(turn_id=turn['turn_id'],speaker_id=turn['speaker_id'],
                        role='PARENT' if turn['speaker_id'].endswith(':0') else 'CHILD',confidence='HIGH'))
            children = [turn for turn in turns if turn['speaker']=='CHILD']
            if children and not result['speaker_assignments']:
                message = '두 소리 중 어느 쪽이 창문 가까이에서 나는 것처럼 들려?' if ko else (
                    'Which sound seems closer to the window? What gives it away?')
                result['guidance'] = dict(message=message,evidence_turn_ids=[children[-1]['turn_id']],confidence='MEDIUM')
                result['learning_update'] = dict(plan=dict(opportunity='Compare two sounds.',
                    intended_child_action='Describe a contrast.',evidence_turn_ids=[children[-1]['turn_id']]),review=None)
            if 'stack_updates' in output_schema['properties']:
                result.pop('retire_display_id',None)
                result['stack_updates'] = None
            return result
        if task == 'RELEVANCE_CHECK':
            return dict(state_version=packet['state_version'],verdict='KEEP',
                        evidence_turn_ids=[packet['latest_turn_id']],reason='Local rehearsal.')
        raise ProviderError('OFFLINE_REHEARSAL')
