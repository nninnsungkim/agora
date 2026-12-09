"""Local fixed-content timing probe on a published informational-book disagreement."""
from hashlib import sha256
import json
from pathlib import Path

from .parent_child_sources import timed


SOURCE = Path(__file__).with_suffix('.json')
# Use the UTF-8 text with canonical LF so Windows checkout conventions are immaterial.
EXCERPT_HASH = 'd6a4405f3a785ccbcc5796ab766adb681a17c6c366d2213e6ae9d00b36576a03'


def load_case():
    original = SOURCE.read_text(encoding='utf-8')
    if sha256(original.encode('utf-8')).hexdigest() != EXCERPT_HASH:
        raise ValueError('The published book excerpt or its attribution has changed.')
    source = json.loads(original)
    roles = {'Mother': 'PARENT', 'Child': 'CHILD'}
    rows = []
    for number, line in enumerate(source['source_lines'], 1):
        role, text = line.split(': ', 1)
        rows.append(dict(id=f'b{number}', role=role, text=text))
    turns = [dict(id=row['id'], at_ms=row['end_ms'], start_ms=row['start_ms'],
                  role=roles[row['role']], text=row['text']) for row in timed(rows, roles)]
    end = turns[-1]['at_ms']
    # The child has named a duration by b3, but has not defined the milestone.
    # The later book quotation and the adult's interpretation are outside this prefix.
    opportunity = dict(id='book-milestone', text='Twenty-five years until what happens to the tree?',
                       at_ms=turns[2]['at_ms'], end_ms=end, evidence_ids=['b1', 'b3'],
                       archival_plus30=None)
    return dict(id='book', title='What takes 25 years? A disagreement while reading about apple trees',
                source=source['doi'], basis='ESTIMATED_FINALS_140_PARENT_110_CHILD_WPM_800MS_GAP',
                end_ms=end, turns=turns, cards=[opportunity], candidate_origin='AUTHORED_TIMING_PROBE',
                attribution=source['authors'], license_url=source['license'], source_file=str(SOURCE.name),
                source_sha256=EXCERPT_HASH, recording_duration_ms=None, setting=source['setting'],
                coverage=source['content'])
