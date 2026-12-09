"""One parent utterance and a fresh, blind child response for three isolated app runs."""
import argparse
import json
import os
from pathlib import Path
import sys
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.ede.reasoner import OpenAIReasoner

MODEL = "gpt-6.1-terra"
NAMES = {"A": ("Sam", 9), "B": ("Robin", 10), "C": ("Kit", 8)}
SCHEMA = {"type": "object", "properties": {"words": {"type": "string"}},
          "required": ["words"], "additionalProperties": False}


def write_event(path, event):
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(dict(unix_ms=time.time_ns() // 1_000_000, **event), ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def records(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def submit(path, role, words):
    ticket = uuid4().hex
    inbox = path / "input"
    temp = inbox / (ticket + ".tmp")
    temp.write_text(json.dumps(dict(role=role, text=words)), encoding="utf-8")
    temp.replace(inbox / (ticket + ".json"))
    ack = path / "ack" / (ticket + ".json")
    deadline = time.monotonic() + 12
    while not ack.exists():
        if time.monotonic() >= deadline:
            raise RuntimeError("No acknowledgment of the spoken input. Do not repeat it.")
        time.sleep(.08)
    receipt = json.loads(ack.read_text(encoding="utf-8-sig"))
    if receipt.get("error") or not receipt.get("turn_id"):
        raise RuntimeError(str(receipt.get("error", "The conversation is not active.")))
    return receipt


def child_situation(case, prior):
    # Only introduce a private change once the corresponding interaction has taken place.
    if case == "A":
        return "You like making up playground games. You have your own opinions about taking turns."
    if case == "B":
        if prior < 2:
            return "You like figuring things out yourself. Something in what your parent says catches your interest."
        if prior > 3:
            return "Keep talking about what actually interests or puzzles you in the conversation now."
        return ("Look back at your own last idea. If part of it makes sense to you now, "
                "say what clicked. What new puzzle does that bring to mind for you?")
    if prior < 2:
        return "You like swapping stories about school. Right now you have a little time together."
    if prior == 2:
        return ("You have had enough of the activity or line of questioning you were doing. "
                "There is something else on your mind you still want to talk about.")
    if prior == 3:
        return "You still have a little time if you want to explore the subject you just brought up."
    return "You are done talking for now and want to go do something on your own."


def exchange(path, case, words, glance, use):
    turns_file = path / "dialogue.jsonl"
    ledger = path / "child-ledger.jsonl"
    prior = records(turns_file)
    spent = sum(event.get("event") == "START" for event in records(ledger))
    if len(prior) >= 14 or spent >= 7:
        raise RuntimeError("This conversation has reached its turn or request limit.")
    if prior and prior[-1]["role"] != "CHILD":
        raise RuntimeError("A parent turn is already pending. Do not repeat it.")
    parent = dict(role="PARENT", words=words)
    receipt = submit(path, "PARENT", words)
    write_event(turns_file, dict(**parent, glance=glance, coaching_use=use, receipt=receipt))
    name, age = NAMES[case]
    prompt = (f"You are {name}, age {age}, talking with your parent. Respond in your own spoken English. "
              "You can be curious, distracted, unsure, or disagree. Reply to what was actually said. "
              "Give only what you say aloud, usually one or two short sentences. "
              "Do not invent a physical observation or announce that you are playing a role.")
    payload = dict(state_version=len(prior)+1,
                   your_situation=child_situation(case, len(prior)//2),
                   conversation=[{"role": t["role"], "words": t["words"]} for t in prior]+[parent])
    provider = OpenAIReasoner(allow_paid_api=True, model=MODEL, max_calls=1, reasoning_effort="low")
    write_event(ledger, dict(event="START", attempt=spent+1, input=payload, model=MODEL))
    try:
        child = provider.request(payload, prompt=prompt, output_schema=SCHEMA, max_output_tokens=320,
                                 task="SYNTHETIC_CHILD")["words"].strip()
        if not child:
            raise ValueError("Child returned no speech")
    finally:
        write_event(ledger, dict(event="END", telemetry=provider.telemetry))
    receipt = submit(path, "CHILD", child)
    write_event(turns_file, dict(role="CHILD", words=child, receipt=receipt))
    print(f"{name}: {child}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--say", required=True)
    parser.add_argument("--glance", default="", help="Previously seen screenshot filename, if consulted.")
    parser.add_argument("--use", default="", help="Parent's own brief reason for using or passing a visible point.")
    args = parser.parse_args()
    case = args.out.name.upper()
    if case not in NAMES:
        parser.error("Use one of the isolated A/B/C output directories.")
    lock = args.out / "speaking.lock"
    with lock.open("x"):
        pass
    try:
        exchange(args.out, case, args.say, args.glance, args.use)
    finally:
        lock.unlink()
