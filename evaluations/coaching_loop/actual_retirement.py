"""Replay a published family conversation and record changes to both live panels."""
import argparse
import json
from pathlib import Path
from unittest.mock import patch

from . import authentic, delivery
from .review_evidence import durable_dump
from .validate_parent_child_replay import validate_parent_child_replay


OBSERVER = r"""() => {
 const events = window.retirementFrames = [];
 const live = document.getElementById('live');
 const flow = document.querySelector('#live-coach-root .lc-host')?.shadowRoot;
 const visible = node => node && !node.closest('[hidden]') &&
   node.getClientRects().length && getComputedStyle(node).visibility === 'visible';
 const read = () => ({
   cards: [...document.querySelectorAll('#coaching [data-guidance-message][data-display-id]')]
     .filter(visible).map(node => ({id: node.dataset.displayId, text: node.innerText.trim()})),
   question: [...(flow?.querySelectorAll('.lc-open-question') || [])]
     .filter(visible).map(node => node.innerText.trim())
 });
 window.retirementState = read;
 let last = '';
 const update = () => {
   const state = read(), signature = JSON.stringify(state);
   if (signature === last) return;
   last = signature;
   const event = {...state, dom_ms: performance.now(), frame_ms: null};
   events.push(event);
   requestAnimationFrame(() => requestAnimationFrame(() => {
     if (JSON.stringify(read()) === signature && !document.hidden) event.frame_ms = performance.now();
   }));
 };
 const observer = new MutationObserver(update);
 const options = {
   childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['hidden']
 };
 observer.observe(live, options);
 if (flow) observer.observe(flow, options);
 update();
}"""


def run(case, out, cap, *, fixture=False):
    def observed_trial(protocol, condition, reasoner, capture, page, folder, **kwargs):
        seen = set()
        screenshots = []
        def capture_frames():
            frames = page.evaluate('window.retirementFrames || []')
            current = page.evaluate('window.retirementState?.()')
            for index, frame in enumerate(frames):
                if index in seen or frame['frame_ms'] is None:
                    continue
                seen.add(index)
                if index > 0 and current == {name: frame[name] for name in ('cards', 'question')}:
                    file = f'workspace-{index:02}.png'
                    page.screenshot(path=str(folder / file))
                    screenshots.append(dict(index=index, file=file))
        kwargs['check_run'] = capture_frames
        row = delivery.trial(protocol, condition, reasoner, capture, page, folder, **kwargs)
        capture_frames()
        row['workspace_screenshots'] = screenshots
        row['workspace-frames'] = page.evaluate('window.retirementFrames')
        offset = row['clock_calibration']['offset_ms'] - row['scheduled_opportunity_at_ms']
        for frame in row['workspace-frames']:
            frame['replay_ms'] = round(frame['frame_ms'] + offset) if frame['frame_ms'] is not None else None
        assert row['runtime_settings']['stack_enabled']
        durable_dump(folder / 'workspace.json', dict(screenshots=screenshots, frames=row['workspace-frames']))
        return row

    observer = f'() => {{ ({delivery.OBSERVER})(); ({OBSERVER})(); }}'
    with patch.object(delivery, 'OBSERVER', observer), patch.object(authentic, 'trial', observed_trial):
        authentic.run(case, out, paid=not fixture, fixture=fixture, max_requests=cap)
    if not fixture:
        source = json.loads(case.read_text(encoding='utf-8'))
        audit = json.loads((out / 'audit.json').read_text(encoding='utf-8'))
        result = validate_parent_child_replay(audit, {source['id']: source})
        durable_dump(out / 'verification.json', result)
        print(json.dumps(dict(status=result['status'], issues=result['issues'])), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--max-requests', type=int, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--allow-paid-api', action='store_true')
    mode.add_argument('--fixture', action='store_true')
    args = parser.parse_args()
    run(args.case, args.out, args.max_requests, fixture=args.fixture)
