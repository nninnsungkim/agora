"""Pass the twelve archived outputs back through the final local workshop."""
import argparse
from copy import deepcopy
import json
from pathlib import Path

from .compare_complete_plans import ARMS, CASES
from src.inquiry_routes import identify_routes
from src.session_library import prepare_library
from src.session_preparation import _input
from src.session_starters import SessionWorkshop


class Recorded:
    mode = 'REAL_LLM'  # Validate using the production schema.

    def __init__(self, capture):
        self.capture = capture

    def request(self, packet, **options):
        assert packet == self.capture['packet']
        assert options['output_schema'] == self.capture['schema']
        return deepcopy(self.capture['raw'])


def check(folder):
    rows = []
    for name, lang, request, prior in CASES:
        for arm, _ in ARMS:
            capture = json.loads((folder/f'{name}-{arm}.json').read_text(encoding='utf-8'))
            previous = dict(id=prior, **prepare_library(prior)) if prior else None
            if previous:
                # Restore exactly the edition the model saw. Editorial changes
                # to a later catalog cannot be attributed to that model response.
                packet = capture['packet']
                previous.update(deepcopy(packet['previous_invitation']))
                previous['inquiry_routes'] = identify_routes(packet['reviewed_inquiry_routes'], lang)
            workshop = SessionWorkshop(Recorded(capture))
            result = workshop.generate(dict(prompt=request,request_id='replay-'+name), previous_invitation=previous,
                                       targeted_edit=bool(prior), language=lang, require_guide=True)
            brief = result['candidates'][0]['brief']
            setup = _input(brief, [])['session_brief']
            assert setup['opening'] == brief['opening']
            assert setup['session_guide'] == brief['session_guide']
            if name == 'edit':
                assert setup['inquiry_routes'][0]['opening'] == brief['opening'] != previous['opening']
                assert brief['background_facts'] == previous['background_facts']
            rows.append(dict(case=name, arm=arm, title=brief['title'], setup_opening=setup['opening'],
                             selected_reading_ids=[r['id'] for r in setup.get('readings',())]))
    return dict(source='Archived model outputs; no fresh inference.', calls=0, cases=rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--out',type=Path,required=True)
    args = parser.parse_args()
    args.out.write_text(json.dumps(check(args.folder),ensure_ascii=False,indent=2),encoding='utf-8')
