"""공개 성인 음성의 기준 전사·WER. 교육 효과나 화자 DER을 산출하지 않는다."""
from collections import Counter
import re
import unicodedata
import xml.etree.ElementTree as ET
from zipfile import ZipFile


def tokens(text):
    text=unicodedata.normalize('NFKC',text).lower().replace('’',"'").replace('_','')
    return re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)*",text)


def word_errors(reference,hypothesis):
    """최소 Levenshtein 단어 편집. 비용 동률은 치환→삭제→삽입 순서다."""
    ref,hyp=tokens(reference),tokens(hypothesis)
    # cell: total errors, substitutions, deletions, insertions
    previous=[(j,0,0,j) for j in range(len(hyp)+1)]
    for i,r in enumerate(ref,1):
        current=[(i,0,i,0)]
        for j,h in enumerate(hyp,1):
            if r==h: cell=previous[j-1]
            else:
                c,s,d,a=previous[j-1]; sub=(c+1,s+1,d,a)
                c,s,d,a=previous[j]; delete=(c+1,s,d+1,a)
                c,s,d,a=current[j-1]; insert=(c+1,s,d,a+1)
                cell=min((sub,delete,insert),key=lambda x:x[0])
            current.append(cell)
        previous=current
    total,sub,deleted,inserted=previous[-1]
    return dict(reference_words=len(ref),hypothesis_words=len(hyp),substitutions=sub,
                deletions=deleted,insertions=inserted,errors=total,
                wer=total/len(ref) if ref else None)


def word_error_alignment(reference,hypothesis):
    """Auditable edits with the same normalization and tie-breaking as word_errors."""
    ref,hyp=tokens(reference),tokens(hypothesis)
    previous=list(range(len(hyp)+1));trace=[bytearray([0]+[3]*len(hyp))]
    for i,r in enumerate(ref,1):
        current=[i];row=bytearray([2])
        for j,h in enumerate(hyp,1):
            if r==h: cost,operation=previous[j-1],0
            else:
                cost,operation=min(((previous[j-1]+1,1),(previous[j]+1,2),(current[-1]+1,3)),key=lambda x:x[0])
            current.append(cost);row.append(operation)
        trace.append(row);previous=current
    i,j=len(ref),len(hyp);edits=[]
    names=('equal','substitution','deletion','insertion')
    while i or j:
        operation=trace[i][j]
        ri=i-1 if operation!=3 else None;hi=j-1 if operation!=2 else None
        edits.append(dict(operation=names[operation],reference_index=ri,hypothesis_index=hi,
            reference=ref[ri] if ri is not None else None,hypothesis=hyp[hi] if hi is not None else None))
        if operation!=3: i-=1
        if operation!=2: j-=1
    return list(reversed(edits))


def reference_words(archive,meeting,start_seconds,end_seconds):
    rows=[]
    with ZipFile(archive) as z:
        for name in sorted(z.namelist()):
            if not name.startswith(f'words/{meeting}.') or not name.endswith('.xml'): continue
            speaker=name.split('/')[-1].split('.')[1]
            for node in ET.fromstring(z.read(name)):
                if node.tag!='w' or node.get('punc') or not node.text: continue
                try: start,end=float(node.get('starttime')),float(node.get('endtime'))
                except (TypeError,ValueError): continue
                # Fixed clip boundaries; crossing words are excluded rather than
                # choosing boundaries after inspecting recognizer performance.
                if not start_seconds<=start<=end<=end_seconds: continue
                if not tokens(node.text): continue
                rows.append(dict(speaker_id=speaker,text=node.text,
                    start_ms=round((start-start_seconds)*1000),end_ms=round((end-start_seconds)*1000)))
    return sorted(rows,key=lambda r:(r['start_ms'],r['end_ms'],r['speaker_id']))


def reference_turns(words):
    """화자별 수동 단어를 시간으로 묶는다. 다른 화자의 겹침은 보존한다."""
    turns=[]
    for speaker in sorted({w['speaker_id'] for w in words}):
        current=None
        for word in (w for w in words if w['speaker_id']==speaker):
            if current is None or word['start_ms']-current['end_ms']>700 or word['end_ms']-current['start_ms']>15000:
                current=dict(speaker_id=speaker,start_ms=word['start_ms'],end_ms=word['end_ms'],text=word['text'])
                turns.append(current)
            else:
                current['end_ms']=word['end_ms']; current['text']+=' '+word['text']
    return sorted(turns,key=lambda r:(r['start_ms'],r['end_ms'],r['speaker_id']))


def completed_before(turns,cutoff_ms):
    """미래 발언이나 아직 끝나지 않은 구간을 모델 입력에 섞지 않는다."""
    return [r for r in turns if r['end_ms']<=cutoff_ms and r.get('final_available_audio_ms',r['end_ms'])<=cutoff_ms]


def indexed_before(turns,cutoff_ms):
    """정답의 긴 발언이 뒤늦게 완료돼도 기존 근거 ID를 재사용하지 않는다."""
    return [(i,r) for i,r in enumerate(turns) if r['end_ms']<=cutoff_ms
            and r.get('final_available_audio_ms',r['end_ms'])<=cutoff_ms]


def reference_support(words,start_ms,end_ms):
    selected=[w for w in words if start_ms<=(w['start_ms']+w['end_ms'])/2<=end_ms]
    counts=Counter(w['speaker_id'] for w in selected)
    return dict(text=' '.join(w['text'] for w in selected),speaker_word_counts=dict(counts),
                dominant_speaker=counts.most_common(1)[0][0] if counts else None)
