"""Export the existing bilingual source/rights decisions for publisher review."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src import everyday_starters, learning_guides, session_catalog, session_library


def source_records(selector):
    for load in (session_library.prepare_library, everyday_starters.prepare_everyday,
                 learning_guides.prepare_learning):
        try:
            plan = load(selector)
        except ValueError:
            continue
        source = plan.get('source')
        if source:
            return [source]
        return [{name: row[name] for name in ('title','url','publisher') if name in row}
                for row in (plan.get('background_facts') or [])]
    return []


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    audit = session_catalog.catalog_audit()
    paths = sorted(p for p in (ROOT/'content').rglob('*') if p.suffix in ('.json','.jsonl','.tsv') and p.is_file())
    hashes = {p.relative_to(ROOT).as_posix():sha256(p.read_bytes()).hexdigest() for p in paths}
    entries = {key:{**record, 'sources': {selector:source_records(selector) for selector in record['selectors']}}
               for key,record in audit.items() if record['status']=='published'}
    output = dict(counts=dict(Counter(row['status'] for row in audit.values())),
        rights_status='PUBLISHER_REVIEW_REQUIRED', content_files=hashes, published_entries=entries)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding='utf-8')
    print(output['counts'])
