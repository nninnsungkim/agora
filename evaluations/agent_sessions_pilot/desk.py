"""A screenshot-only Edge desk for the three isolated family-agent sessions.

The actor gets viewport PNGs and physical input. Observer evidence is separate.
No provider calls, selectors for parent actions, browser microphone, or real profile.
"""
import argparse
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit
import uuid


ROOT = Path(__file__).resolve().parents[2]
VIEWPORT = {"width": 1280, "height": 800}


def write(path, data):
    tmp = path.with_suffix(".partial")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def log(path, data):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(data, ensure_ascii=False) + "\n")


def now():
    return round(time.time() * 1000)


# Observation only. Offscreen or occluded cards are expressly marked. The actor
# receives only the screenshot; raw text, attributes and logs are never returned.
CARD_VIEW = """() => Array.from(document.querySelectorAll('#coaching .talking-point')).map(node => {
    const lead = node.querySelector('.talking-point-lead');
    const box = lead.getBoundingClientRect();
    const style = getComputedStyle(lead);
    const drawn = box.width > 0 && box.height > 0 && style.visibility === 'visible';
    const onScreenAt = (x,y) => lead.contains(document.elementFromPoint(x,y));
    const left = Math.max(0, box.left + 1), right = Math.min(innerWidth-1, box.right-1);
    const top = Math.max(0, box.top + 1), bottom = Math.min(innerHeight-1, box.bottom-1);
    const partly = drawn && left < right && top < bottom && onScreenAt((left+right)/2,(top+bottom)/2);
    const fully = partly && box.left >= 0 && box.top >= 0 && box.right <= innerWidth && box.bottom <= innerHeight &&
      [top,bottom].every(y => onScreenAt((left+right)/2,y));
    return {display_id:node.dataset.displayId, full_card:node.dataset.guidanceMessage,
      unfolded_text:node.innerText, lead_fully_onscreen:!!fully, lead_partly_onscreen:!!partly};
})"""


def resolve_url(args):
    if args.url_file:
        value = args.url_file.read_text(encoding="utf-8-sig").strip()
        if value.startswith("{"):
            data = json.loads(value)
            value = next((data[k] for k in ("url", "parent_url", "ui_url", "browser_url", "app_url") if k in data), None)
        url = value
    else:
        url = args.url
    if not url:
        raise ValueError("Missing isolated UI URL")
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port or parsed.username:
        raise ValueError("Use the isolated loopback HTTP server on its own port")
    return url, f"{parsed.scheme}://{parsed.netloc}"


def start(args):
    sys.path.insert(0, str(ROOT / ".local/web-python"))
    from playwright.sync_api import sync_playwright
    url, origin = resolve_url(args)
    out = args.out.resolve()
    for folder in ("commands", "answers", "screens", "observer"):
        (out / folder).mkdir(parents=True, exist_ok=True)
    if (out / "desk.json").exists():
        raise ValueError("Use a fresh desk directory")
    phase = out / "observer"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        context = browser.new_context(viewport=VIEWPORT, service_workers="block", accept_downloads=False)
        context.route("**/*", lambda route: route.continue_() if
                      route.request.url.startswith(origin + "/") else route.abort())

        def open_window():
            view = context.new_page()
            view.set_default_timeout(5000)
            view.goto(url, wait_until="domcontentloaded")
            return view

        page = open_window()
        write(out / "desk.json", {"state": "ready", "viewport": VIEWPORT, "opened_ms": now()})
        previous = None
        counter = 0
        changing = 0
        running = True
        while running:
            # Playwright pumps messages while waiting. We sample during thinking,
            # including intervals in which the parent takes no UI action.
            page.wait_for_timeout(150)
            cards = page.evaluate(CARD_VIEW)
            if cards != previous:
                changing += 1
                image = phase / f"cards-{changing:03}.png"
                stamp = now()
                page.screenshot(path=str(image), timeout=5000)
                log(phase / "cards.jsonl", {"sample_ms": stamp, "method":"150ms rendered-DOM sampling", "cards": cards,
                                             "screenshot": image.name})
                previous = cards
            for task in sorted((out / "commands").glob("*.json")):
                command = json.loads(task.read_text(encoding="utf-8"))
                before = now()
                action = command.get("action")
                try:
                    if action == "click":
                        x, y = command["x"], command["y"]
                        if not (0 <= x < VIEWPORT["width"] and 0 <= y < VIEWPORT["height"]):
                            raise ValueError("Coordinates outside viewport")
                        page.mouse.click(x, y)
                    elif action == "key":
                        key = command["key"]
                        if not re.fullmatch(r"(?:(?:Shift|Control)\+)?(?:Tab|Enter|Escape|Space|Backspace|Delete|Home|End|Arrow(?:Left|Right|Up|Down)|PageUp|PageDown|a)", key):
                            raise ValueError("Unsupported key")
                        page.keyboard.press(key)
                    elif action == "type":
                        page.keyboard.insert_text(command["text"])
                    elif action == "scroll":
                        page.mouse.move(command.get("x", 640), command.get("y", 550))
                        page.mouse.wheel(0, command["dy"])
                    elif action == "reopen":
                        page.close()
                        page = open_window()
                    elif action == "close":
                        running = False
                    elif action != "snapshot":
                        raise ValueError("Unsupported action")
                    counter += 1
                    image = out / "screens" / f"parent-{counter:03}.png"
                    page.wait_for_timeout(180)
                    page.screenshot(path=str(image), timeout=5000)
                    after = now()
                    log(phase / "actions.jsonl", {"input_ms": before, "screenshot_ms": after, **command,
                                                 "screenshot": image.name, "cards": page.evaluate(CARD_VIEW)})
                    result = {"screenshot": str(image), "capture_ms":after}
                except (ValueError, KeyError) as exc:
                    result = {"error": str(exc)}
                except Exception as exc:
                    result = {"error": type(exc).__name__}
                write(out / "answers" / task.name, result)
                task.unlink()
        write(out / "desk.json", {"state":"closed","closed_ms":now()})
        browser.close()


def act(args):
    out = args.out.resolve()
    if json.loads((out / "desk.json").read_text())["state"] != "ready":
        raise RuntimeError("Desk is closed")
    command = json.loads(args.json) if args.json else {
        key: getattr(args, key) for key in ("action", "x", "y", "text", "key", "dy") if getattr(args, key) is not None
    }
    name = f"{now()}-{uuid.uuid4().hex}.json"
    write(out / "commands" / name, command)
    answer = out / "answers" / name
    deadline = time.monotonic() + 20
    while not answer.exists():
        if time.monotonic() >= deadline:
            raise RuntimeError("Desk did not answer; do not retry an action blindly")
        time.sleep(.06)
    print(answer.read_text(encoding="utf-8"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    server = commands.add_parser("start")
    server.add_argument("--out", type=Path, required=True)
    location = server.add_mutually_exclusive_group(required=True)
    location.add_argument("--url")
    location.add_argument("--url-file", type=Path)
    task = commands.add_parser("act")
    task.add_argument("--out", type=Path, required=True)
    method = task.add_mutually_exclusive_group(required=True)
    method.add_argument("--json")
    method.add_argument("--action", choices=["snapshot","click","type","key","scroll","reopen","close"])
    for option, cast in [("x",int),("y",int),("dy",int),("key",str),("text",str)]:
        task.add_argument("--" + option, type=cast)
    options = parser.parse_args()
    (start if options.mode == "start" else act)(options)
