"""Diagnostic metrics; no educational grading, clinical inference or official DER."""
from collections import Counter
from math import ceil
from statistics import median

from .voice_benchmark import tokens


def streaming_latency(events):
    utterances=[];chunks=[];first=None
    for row in events:
        event=row['event']
        if event['type']!='transcript.partial' or not event.get('text','').strip(): continue
        if first is None: first=row['received_ms']
        value=row.get('provider_word_end_to_receipt_ms')
        if event.get('is_final') and value is not None:
            (utterances if event.get('speech_final') else chunks).append(value)
    def summary(values):
        return dict(count=len(values),median_ms=median(values) if values else None,
            p95_ms=sorted(values)[ceil(.95*len(values))-1] if values else None,
            negative_observations=sum(v<0 for v in values))
    return dict(metric='PROVIDER_WORD_END_TO_CLIENT_RECEIPT_NOT_INDEPENDENT_END_OF_SPEECH',
        first_text_after_ready_ms=first,utterance_finals=summary(utterances),chunk_finals=summary(chunks),
        microphone_to_guidance='NOT_MEASURED')


def matched_word_speakers(reference_words,hypothesis_words,tolerance_ms=350):
    """Nearest exact-token time matches, then optimal one-to-one speaker-label permutation.

    Conditional on matched words; report coverage. This is not DER/cpWER or a
    parent/child classifier. Missed words are scored separately by WER.
    """
    references=[];hypotheses=[]
    for word in reference_words:
        for token in tokens(word['text']):
            references.append((token,(word['start_ms']+word['end_ms'])/2,word['speaker_id']))
    for word in hypothesis_words:
        for token in tokens(word['text']):
            hypotheses.append((token,(word['start']+word['end'])*500,word.get('speaker')))
    ref_ids=sorted({w[2] for w in references});pred_ids=sorted({w[2] for w in hypotheses if w[2] is not None})
    if len(ref_ids)>8: return dict(status='UNSUPPORTED_REFERENCE_SPEAKER_COUNT')
    used=set();pairs=Counter();matched=0
    for text,time,speaker in hypotheses:
        if speaker is None: continue
        candidates=[(abs(time-rtime),i,rspeaker) for i,(rt,rtime,rspeaker) in enumerate(references)
            if i not in used and rt==text and abs(time-rtime)<=tolerance_ms]
        if candidates:
            _,index,ref=min(candidates);used.add(index);pairs[speaker,ref]+=1;matched+=1
    states={0:(0,{})}
    for speaker in pred_ids:
        next_states=dict(states)  # Unmapped extra voice hypotheses cannot inflate agreement.
        for mask,(correct,mapping) in states.items():
            for i,ref in enumerate(ref_ids):
                if mask&(1<<i): continue
                score=correct+pairs[speaker,ref];new=mask|(1<<i)
                if new not in next_states or score>next_states[new][0]:
                    next_states[new]=(score,dict(mapping,**{str(speaker):ref}))
        states=next_states
    correct,mapping=max(states.values(),key=lambda pair:pair[0])
    return dict(status='DIAGNOSTIC_ONLY',matched_words=matched,hypothesis_words=len(hypotheses),
        matched_coverage=matched/len(hypotheses) if hypotheses else None,
        mapped_agreement=correct/matched if matched else None,label_mapping=mapping,
        reference_speakers=len(ref_ids),predicted_speakers=len(pred_ids),tolerance_ms=tolerance_ms,
        official_der='NOT_MEASURED',parent_child_accuracy='NOT_MEASURED')
