"""Synthetic PCM and injected recognizers. Never measurements of ASR quality."""
from hashlib import sha256
from threading import Event
from types import SimpleNamespace
import unittest

from src.moonshine_live import MoonshineCapture, speaker_segments
from src.speech_comparison import ComparisonCapture, ComparisonSpeech
from src.speech_errors import SpeechUnavailable


class Capture:
    def __init__(self, name='fixture', gate=None, fail=False):
        self.name, self.gate, self.fail = name, gate, fail
        self.entered, self.processed = Event(), Event()
        self.refs = []
        self.closed = False
        self.frames = 0
        self.hash = sha256()
    def accept(self, audio):
        self.entered.set()
        if self.gate and not self.gate.wait(3):
            raise RuntimeError('test gate timed out')
        if self.fail:
            raise SpeechUnavailable('fixture failure', code='FIXTURE_FAILURE')
        self.refs.append(audio)
        self.hash.update(audio)
        self.frames += len(audio)//2
        self.processed.set()
        return [dict(turn_id='one',event_type='TRANSCRIPT_PARTIAL',text=self.name,
                     start_ms=0,end_ms=100,speaker_id=None)]
    def poll_events(self):return []
    def finish(self):
        return [dict(turn_id='one',event_type='TRANSCRIPT_FINAL',text=self.name,
                     start_ms=0,end_ms=100,speaker_id=None)]
    def release(self):self.closed=True


class Provider:
    def __init__(self, allowed=True):self.model=True;self.allowed=allowed;self.opened=[]
    def readiness(self):return dict(enabled=self.allowed)
    def verify_retention(self):return self.readiness()
    def prepare(self):self.model=True
    def open_capture(self,*args):
        if not self.allowed:raise SpeechUnavailable('blocked')
        c=Capture();self.opened.append(c);return c


class ComparisonTests(unittest.TestCase):
    def make(self, children=None):
        children=children or {'xai':Capture('cloud'),'moonshine':Capture('local')}
        c=ComparisonCapture(children,'session','stream',0)
        self.addCleanup(c.release)
        return c

    def test_identical_audio_independent_text_and_wiped_copies(self):
        c=self.make();data=bytearray(b'\x20\x00'*8000)
        expected=sha256(data*3).hexdigest()
        for _ in range(3):self.assertEqual(c.accept(data),[])
        self.assertEqual(c.finish(),[])
        c.release();snapshot=c.snapshot()
        self.assertTrue(snapshot['identical_input'])
        self.assertEqual(snapshot['audio_seconds'],1.5)
        self.assertTrue(snapshot['complete'])
        for name,child in c.children.items():
            self.assertEqual(child.hash.hexdigest(),expected)
            self.assertTrue(all(not ref for ref in child.refs))
            self.assertTrue(child.closed)
            self.assertEqual(len(snapshot['providers'][name]['turns']),1)
            self.assertTrue(snapshot['providers'][name]['turns'][0]['final'])
        self.assertNotEqual(snapshot['providers']['xai']['turns'][0]['text'],snapshot['providers']['moonshine']['turns'][0]['text'])
        self.assertEqual(data[:2],b'\x20\x00')

    def test_slow_local_worker_does_not_block_cloud_and_backlog_is_bounded(self):
        gate=Event();self.addCleanup(gate.set)
        cloud,local=Capture(),Capture(gate=gate)
        c=self.make({'xai':cloud,'moonshine':local})
        try:
            c.accept(bytearray(32000))
            self.assertTrue(local.entered.wait(1));self.assertTrue(cloud.processed.wait(1))
            for _ in range(3):c.accept(bytearray(32000))
            with self.assertRaises(SpeechUnavailable) as error:c.accept(bytearray(2))
            self.assertEqual(error.exception.code,'COMPARISON_BACKLOG_LIMIT')
            self.assertEqual(c.frames,64000)
        finally:gate.set()
        with self.assertRaises(SpeechUnavailable):c.finish()
        self.assertFalse(c.snapshot()['complete'])

    def test_provider_failure_is_visible_and_does_not_become_silence(self):
        c=self.make({'xai':Capture(fail=True),'moonshine':Capture()})
        try:c.accept(bytearray(16000))
        except SpeechUnavailable:pass
        self.assertTrue(c.done['xai'].wait(1))
        with self.assertRaises(SpeechUnavailable) as error:c.poll_events()
        self.assertEqual(error.exception.code,'FIXTURE_FAILURE')
        c.release();self.assertTrue(c.released)
        self.assertFalse(c.snapshot()['identical_input'])
        self.assertEqual(c.snapshot()['failure'],'FIXTURE_FAILURE')
        self.assertFalse(c.snapshot()['complete'])

    def test_cancellation_closes_workers_and_drops_queued_buffers(self):
        gate=Event();c=self.make({'xai':Capture(gate=gate),'moonshine':Capture(gate=gate)})
        c.accept(bytearray(16000))
        c.abort.set();gate.set();c.release()
        self.assertTrue(c.released)
        self.assertTrue(all(q.empty() for q in c.queues.values()))
        self.assertTrue(all(child.closed for child in c.children.values()))
        self.assertTrue(all(row['status']=='CANCELLED' for row in c.snapshot()['providers'].values()))

    def test_resume_keeps_history_and_new_session_cannot_see_it(self):
        s=ComparisonSpeech(Provider(),Provider())
        for stream in ('first','resumed'):
            c=s.open_capture('one',stream,'AUTO',0,None)
            c.accept(bytearray(16000));c.finish();c.release()
        self.assertEqual(len(s.comparison_view('one')['providers']['xai']['turns']),2)
        self.assertEqual(s.comparison_view('another')['providers'],{})
        c=s.open_capture('two','new','AUTO',0,None);c.finish();c.release()
        self.assertEqual(len(s.captures),1)
        self.assertEqual(s.comparison_view('one')['providers'],{})
        s.clear_comparison('two')
        self.assertEqual(s.captures,[])
        self.assertEqual(s.comparison_view('two')['providers'],{})
        c.collect('xai',c.children['xai'].finish())
        self.assertEqual(c.snapshot()['providers']['xai']['turns'],[])

    def test_retention_failure_releases_local_before_any_audio(self):
        local=Provider();s=ComparisonSpeech(Provider(allowed=False),local)
        with self.assertRaises(SpeechUnavailable):s.open_capture('s','stream','AUTO',0,None)
        self.assertTrue(local.opened[0].closed)
        self.assertEqual(local.opened[0].frames,0)

    def test_moonshine_updates_and_speaker_revisions_keep_same_line(self):
        class Stream:
            def add_listener(self,listener):self.listener=listener
            def remove_all_listeners(self):pass
            def close(self):pass
        c=MoonshineCapture(Stream(),'stream',100)
        line=SimpleNamespace(text='An idea',line_id=8,is_complete=False,start_time=.2,duration=.4,speaker_spans=[])
        c.on_event(SimpleNamespace(line=line))
        first,=c.poll_events()
        line.is_complete=True;line.speaker_spans=[SimpleNamespace(speaker_index=1,start_char=0,end_char=7)]
        c.on_event(SimpleNamespace(line=line));last,=c.poll_events()
        self.assertEqual(first['turn_id'],last['turn_id'])
        self.assertEqual(first['event_type'],'TRANSCRIPT_PARTIAL')
        self.assertEqual(last['event_type'],'TRANSCRIPT_FINAL')
        self.assertEqual(last['speaker_spans'],[{'speaker':1,'speaker_id':'1','text':'An idea'}])
        self.assertEqual(last['start_ms'],300)
        self.assertIsNone(last['asr_confidence'])

    def test_partial_speaker_range_does_not_claim_entire_line_and_utf8_is_preserved(self):
        line=SimpleNamespace(text='Café is open.',speaker_spans=[SimpleNamespace(speaker_index=2,speaker_id=55,start_char=0,end_char=5)])
        parts=speaker_segments(line)
        self.assertEqual(parts,[dict(speaker=2,speaker_id='55',text='Café'),dict(speaker=None,speaker_id=None,text=' is open.')])
        self.assertEqual(''.join(p['text'] for p in parts),line.text)

    def test_words_align_to_speakers_by_time_without_filling_unattributed_gaps(self):
        line=SimpleNamespace(text='Yes. No. Maybe.',speaker_spans=[
            SimpleNamespace(speaker_index=0,speaker_id=10,start_time=0,duration=1),
            SimpleNamespace(speaker_index=1,speaker_id=20,start_time=1,duration=1)],
            words=[SimpleNamespace(word='Yes.',start=0,end=.5),SimpleNamespace(word='No.',start=1,end=1.5),SimpleNamespace(word='Maybe.',start=3,end=4)])
        parts=speaker_segments(line)
        self.assertEqual([p['speaker'] for p in parts],[0,1,None])
        self.assertEqual(''.join(p['text'] for p in parts),line.text)

    def test_final_timeout_is_recorded_even_with_matching_processed_hashes(self):
        gate=Event();self.addCleanup(gate.set)
        class SlowFinal(Capture):
            def finish(self):
                gate.wait(2)
                return super().finish()
        c=self.make({'xai':Capture(),'moonshine':SlowFinal()})
        c.final_timeout=.05
        c.accept(bytearray(16000))
        with self.assertRaises(SpeechUnavailable):c.finish()
        gate.set();c.release()
        snapshot=c.snapshot()
        self.assertEqual(snapshot['failure'],'COMPARISON_FINAL_TIMEOUT')
        self.assertTrue(snapshot['identical_input'])
        self.assertFalse(snapshot['complete'])


if __name__=='__main__':unittest.main()
