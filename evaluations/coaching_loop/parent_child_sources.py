"""Literal published parent-child speech, with explicitly estimated replay time.

No speech is generated, translated, repaired, joined across families or padded
to a target duration. Original downloads remain separate and hash-addressed.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET


ROOT=Path(__file__).resolve().parents[2]
ORIGINALS=ROOT/'.local/evaluations/parent-child-20261121/originals'
OUTPUT=ROOT/'.local/evaluations/parent-child-20261121/replay-inputs'
TIMING=dict(kind='REPLAY_ESTIMATE_EXPLICIT',original_word_timestamps=False,
            original_utterance_timestamps=False,parent_wpm=140,child_wpm=110,
            gap_ms=800,minimum_utterance_ms=700,
            interpretation='A reproducible text-arrival schedule, not observed speech speed or silence.')


def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))


def franse_rows(path):
    root=ET.fromstring(Path(path).read_bytes())
    table=next(t for t in root.iter('table-wrap') if t.get('id')=='T3')
    # A labeled separator starts the second family in the same table body.
    # Never concatenate it with the first conversation.
    rows=[]
    for index,tr in enumerate(table.findall('./table/tbody')[0].findall('tr'),1):
        cells=tr.findall('td')
        if len(cells)==1 and cells[0].get('colspan')=='4' and not ''.join(cells[0].itertext()):continue
        if cells and ''.join(cells[0].itertext())=='Example 2':break
        if len(cells)!=4:raise ValueError('Unexpected source table layout')
        label=''.join(cells[0].itertext()).removesuffix(':')
        text=''.join(cells[1].itertext())
        if label not in ('Father','Daughter') or not text:raise ValueError('Unexpected source role')
        rows.append(dict(original_turn_number=index,role=label,text=text,
                         source_locator='Table 3 / Example 1 / row '+str(index)))
    if len(rows)!=15:raise ValueError('Expected the full 15-turn first conversation')
    licenses=list(root.iter('license'))
    hrefs=[v for license in licenses for e in license.iter() for k,v in e.attrib.items()
           if k.endswith('href')]
    if not any('creativecommons.org/licenses/by/4.0' in href for href in hrefs):
        raise ValueError('Expected the source CC BY 4.0 notice')
    return rows


def tree_rows(path):
    source=read(path)
    if source['table']!='Table 9, left column only; the right column is another family and is excluded.':
        raise ValueError('The adjacent column is a different family')
    rows=[]
    for index,row in enumerate(source['rows'],1):
        role,text=row['text'].split(': ',1)
        if role not in ('MOT','CHI') or not text:raise ValueError('Unexpected source role')
        rows.append(dict(original_turn_number=index,role=role,text=text,
            source_locator='Table 9 / left column / extracted source line '+str(row['source_line'])))
    if len(rows)!=29:raise ValueError('Expected all 29 left-column utterances')
    return rows


def timed(rows, mapping):
    at=0;result=[]
    for row in rows:
        words=len(re.findall(r'\S+',row['text']))
        rate=TIMING['parent_wpm'] if mapping[row['role']]=='PARENT' else TIMING['child_wpm']
        duration=max(TIMING['minimum_utterance_ms'],round(words/rate*60000))
        result.append(dict(row,start_ms=at,end_ms=at+duration))
        at+=duration+TIMING['gap_ms']
    return result


def protocol(identifier,topic,rows,mapping,path,source,context):
    speech=timed(rows,mapping)
    duration=speech[-1]['end_ms']
    return dict(id=identifier,topic=topic,
        source=dict(source,tag='PUBLISHED_PARENT_CHILD_TEXT_REPLAY',
            setting='ACTUAL_PARENT_CHILD_RESEARCH_CONVERSATION',
            provenance_path=str(path.relative_to(ROOT)),
            provenance_sha256=sha256(path.read_bytes()).hexdigest(),
            transcript_status='PUBLISHED_VERBATIM_TRANSCRIPTION_NOT_AUTHOR_CREATED_DIALOGUE',
            source_duration_ms=None,original_timestamps=False),
        rights=dict(license='CC-BY-4.0',cleared_for_this_replay=True,
            attribution=source['citation'],license_url=source['license_url'],
            scope='Only the published anonymous dialogue; not the unshared raw study corpus.'),
        sample_scope='SHORT_PUBLISHED_EXCERPT_DIAGNOSTIC',
        source_timing='NOT_PROVIDED_ESTIMATED_REPLAY',timing_estimate=TIMING,
        role_mapping=mapping,display_names=dict(parent_name='Published parent',child_name='Published child'),
        context_note=context+' This is an actual published parent-child research dialogue. '
            'PARENT and CHILD are the documented speaker roles, not voice inference. '
            'Original speech times and image frames are unavailable; replay times are estimated. '
            'No prior family history is supplied.',
        source_turns=speech,source_duration_ms=duration,
        timeline_origin='Estimated first-word arrival of the published excerpt, not an observed recording time.',
        trial_window_ms=duration+10000,capture_window_ms=duration+20000,
        screen_samples_ms=sorted(set([max(1000,duration//3),duration*2//3,duration,duration+12000])),
        opening=True,transport='STREAM_EVENT_QUEUE',capture_sample_screenshots=True,
        capture_visibility_screenshots=True,inspect_card_details=False,console_progress=True)


def build(out=OUTPUT):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    franse=ORIGINALS/'franse2020.xml'
    tree=ORIGINALS/'hohenstein2023-table9-left.json'
    cases=[protocol('black-box-parent-daughter','How might the ropes be connected inside the box?',
        franse_rows(franse),{'Father':'PARENT','Daughter':'CHILD'},franse,
        dict(url='https://www.frontiersin.org/journals/psychology/articles/10.3389/fpsyg.2020.01047/full#T3',
            citation='Franse, Van Schijndel & Raijmakers (2020), Frontiers in Psychology 11:1047, Table 3 Example 1.',
            license_url='https://creativecommons.org/licenses/by/4.0/',
            excerpt='Complete published first conversation, 15 turns; the second family is excluded.',
            child_age='8 years, as specified in Table 3',language='Published English; original recorded language/translation status not specified.'),
        'A father and his eight-year-old daughter explore a closed box by pulling protruding rope ends. '
        'The transcript includes deictic references such as this one; exact referents are not visible.'),
        protocol('tree-origins-parent-child','Where did the first tree come from?',
        tree_rows(tree),{'MOT':'PARENT','CHI':'CHILD'},tree,
        dict(url='https://onlinelibrary.wiley.com/doi/full/10.1002/sce.21783',
            citation='Hohenstein & Tenenbaum (2023), Science Education 107(3):810–834, Table 9 left column.',
            license_url='https://openresearch.surrey.ac.uk/esploro/outputs/journalArticle/Family-conversations-about-species-change-as/99710866002346',
            excerpt='Published continuous episode, not a complete session; only Table 9 left column.',
            child_age='Individual age not provided; study range 6–11 years.',language='Published English, UK participants.'),
        'A mother and her child discuss the origins of trees and seeds. '
        'The source transcription uses xxx for inaudible speech; it is preserved.')]
    for case in cases:
        path=out/(case['id']+'.json')
        text=json.dumps(case,ensure_ascii=False,indent=2)
        if path.exists() and path.read_text(encoding='utf-8')!=text:
            raise ValueError('Never silently overwrite a source protocol')
        path.write_text(text,encoding='utf-8')
    return cases


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=OUTPUT)
    args=parser.parse_args()
    for case in build(args.out):
        print(json.dumps(dict(id=case['id'],turns=len(case['source_turns']),
            estimated_replay_ms=case['source_duration_ms'],actual_source_duration_ms=None)))
