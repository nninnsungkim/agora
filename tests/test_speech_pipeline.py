"""Offline evaluator checks; synthetic inputs are not recognition results."""
import asyncio
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from evaluations.speech_pilot.prepare import wav_bytes
from evaluations.speech_pilot.run import SONIOX_CONFIG, soniox
from evaluations.speech_pilot.endpoint_pipeline import Budget, CONFIGS


class PipelineEvaluationTests(unittest.TestCase):
    def test_endpoint_override_is_sent_and_does_not_mutate_baseline(self):
        async def exercise():
            class Socket:
                def __init__(self):self.queue=asyncio.Queue();self.messages=[]
                async def __aenter__(self):return self
                async def __aexit__(self,*args):pass
                async def send(self,message):
                    self.messages.append(message)
                    if message=='':
                        await self.queue.put(json.dumps(dict(finished=True,tokens=[
                            dict(text='test',is_final=True,start_ms=0,end_ms=100,speaker='1'),
                            dict(text='<end>',is_final=True,start_ms=100,end_ms=100)])))
                async def recv(self):return await self.queue.get()
            socket=Socket();events=[];original=deepcopy(SONIOX_CONFIG)
            config=deepcopy(CONFIGS['responsive'])
            with patch('websockets.asyncio.client.connect',return_value=socket):
                result=await soniox(wav_bytes(bytes(6400)),'synthetic',events.append,config=config)
            self.assertEqual(json.loads(socket.messages[0]),CONFIGS['responsive'])
            self.assertEqual(result['text'],'test')
            self.assertEqual(sum(len(x) for x in socket.messages if isinstance(x,bytes)),6400)
            config['max_endpoint_delay_ms']=500
            self.assertEqual(result['telemetry']['settings']['max_endpoint_delay_ms'],1500)
            self.assertEqual(SONIOX_CONFIG,original)
        asyncio.run(exercise())

    def test_followup_budget_counts_failed_attempts_and_rejects_duplicates(self):
        with patch.object(Budget,'__init__',lambda self:None),patch.object(Budget,'write'):
            budget=Budget();budget.rows=[]
            budget.reserve('one',45)['status']='FAILED'
            with self.assertRaises(ValueError):budget.reserve('one',45)
            for i in range(11):budget.reserve(str(i),45)['status']='FAILED'
            with self.assertRaises(ValueError):budget.reserve('thirteenth',45)

    def test_signal_check_distinguishes_alignment_from_damage(self):
        import numpy as np
        from evaluations.speech_pilot.app_pipeline import signal_metrics
        source=np.random.default_rng(7).integers(-5000,5000,32000,dtype=np.int16)
        received=np.concatenate([np.zeros(3200,dtype=np.int16),source,np.zeros(1000,dtype=np.int16)])
        result=signal_metrics(source.tobytes(),received.tobytes())
        self.assertEqual(result['source_offset_samples'],3200)
        self.assertEqual(result['compared_samples'],len(source))
        self.assertAlmostEqual(result['aligned_correlation'],1)
        damaged=received.copy();damaged[10000:12000]=0
        self.assertLess(signal_metrics(source.tobytes(),damaged.tobytes())['aligned_correlation'],.99)


if __name__=='__main__':unittest.main()
