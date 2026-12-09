"""Build the local Korean timeline from observed Edge paints and a source-based review."""
import argparse
from collections import Counter
from hashlib import sha256
from html import escape
import json
from pathlib import Path


VIEW = {
    "FULL": "전부 보임", "PARTIAL": "일부 보임", "BELOW_FOLD": "스크롤 필요",
    "ABSENT": "내려감", "REVISED": "문구 변경", "HIDDEN_PAGE": "창 비활성",
    "NOT_CAPTURED": "미측정",
}
VERDICTS = {"USEFUL": "유용", "PARTIAL": "일부 유용", "SPENT": "이미 지나감", "UNKNOWN": "판단 불가"}


def stamp(seconds):
    if seconds is None:
        return "—"
    centis = round(seconds * 100)
    minutes, remainder = divmod(centis, 6000)
    return f"{minutes:02}:{remainder // 100:02}.{remainder % 100:02}"


def render(folder):
    def read(name):
        return json.loads((folder / name).read_text(encoding="utf-8"))

    data = read("timeline.json")
    reviews = read("card-review.json")
    summary = read("run-summary.json")
    cards = data["cards"]
    by_id = {r["display_id"]: r for r in reviews}
    if (len(by_id) != len(reviews) or len(cards) != len(by_id)
            or {c["display_id"] for c in cards} != set(by_id)):
        raise ValueError("Every measured display needs exactly one review")
    rows = []
    markers = []
    counts = Counter()
    readable_and_useful = 0
    for c in cards:
        r = by_id[c["display_id"]]
        if sha256(c["message"].encode()).hexdigest() != r["message_sha256"]:
            raise ValueError("Reviewed wording differs from the measured display")
        g = c["glance_30s"]
        verdict = r["verdict"]
        if c["inside_episode"]:
            counts[verdict] += 1
            if verdict == "USEFUL" and g["view"] == "FULL":
                readable_and_useful += 1
        status = VIEW.get(g["view"], g["view"])
        first_view = VIEW.get(c["first_view"], c["first_view"])
        ids = ", ".join(c["evidence_ids"])
        later_ids = ", ".join(r.get("source_turns", []))
        later_evidence = f"<small>평가 근거 발언 {escape(later_ids)}</small>" if later_ids else ""
        glance_time = stamp(g["at_s"])
        if g["at_s"] is not None and g["source_phase"] == "DISCUSSION":
            original = f"https://www.youtube.com/watch?v=m8BjVqbn7h8&amp;t={int(g['at_s'])}s"
            glance_time = f'<a href="{original}" title="이 시점의 원본 대화 듣기">{glance_time}</a>'
        if c["inside_episode"]:
            position = 100 * c["paint_s"] / 1008
            label = escape(f"{c['n']}번 카드 · {stamp(c['paint_s'])} · {VERDICTS[verdict]}")
            markers.append(f'<a href="#card-{int(c["n"])}" class="dot" style="left:{position:.4f}%" title="{label}" aria-label="{label}"></a>')
        rows.append(f"""<tr id="card-{int(c['n'])}"><td>{int(c['n'])}</td><td>{stamp(c['paint_s'])}<small>{escape(first_view)}</small></td>
<td><b lang="en">{escape(c['message'])}</b><small>인용 발언 {escape(ids)}</small></td>
<td>{glance_time}<small>{escape(status)}</small></td>
<td><strong>{VERDICTS[verdict]}</strong> {escape(r['reason_ko'])}{later_evidence}</td></tr>""")
    content = f"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>급식 토론 · 실제 코칭 타임라인</title><style>
body{{margin:2rem auto;max-width:1120px;padding:0 1rem;color:#172826;background:white;font:16px/1.55 system-ui,sans-serif}}
h1{{line-height:1.2}}table{{width:100%;border-collapse:collapse;text-align:left}}th,td{{vertical-align:top;border-bottom:1px solid #cad4ce;padding:.7rem .4rem}}th{{background:#eef4f0}}td:nth-child(2),td:nth-child(4){{white-space:nowrap;font-variant-numeric:tabular-nums}}td:nth-child(3){{width:40%}}td:nth-child(5){{width:36%}}td b{{font-weight:500}}small{{display:block;color:#50615a}}a{{color:#135b43}}.table{{overflow:auto}}@media(max-width:650px){{table{{min-width:790px}}}}
.track{{position:relative;margin:1rem .6rem .35rem;height:12px;border-bottom:2px solid #8ca298}}.dot{{position:absolute;bottom:-6px;height:10px;width:10px;border-radius:50%;transform:translateX(-50%);background:#23664e}}.dot:focus{{outline:3px solid #815200}}.ends{{display:flex;justify-content:space-between;font-size:.85rem}}tr:target{{background:#f0f6e8}}
</style><main><h1>16분 48초 급식 토론의 코칭 타임라인</h1>
<p>{escape(summary['result_ko'])}</p>
<p>{escape(summary['gap_ko'])}</p>
<p>30초 뒤 문구 평가 · 유용 {counts['USEFUL']}장 · 일부 유용 {counts['PARTIAL']}장 · 이미 지나감 {counts['SPENT']}장 · 판단 불가 {counts['UNKNOWN']}장.</p>
<p>그 시점에 바로 쓸 만하고 스크롤 없이 끝까지 읽을 수 있었던 카드는 {readable_and_useful}장입니다.</p>
<p>표시 시각은 Edge에 카드가 그려진 순간입니다. ‘스크롤 필요’는 카드가 목록에 있었으나 현재 위치에서는 보이지 않았다는 뜻입니다. 문구 평가는 당시 가족이 실제로 이야기한 내용과 비교한 판단입니다. 부모가 읽거나 사용했는지는 측정하지 않았습니다. 원문의 발언 시각은 근사치이며 끝부분에는 음악이 포함됩니다.</p>
<nav aria-label="시간별 카드"><div class="track">{''.join(markers)}</div><div class="ends"><span>00:00</span><span>16:48</span></div></nav>
<div class="table"><table><thead><tr><th>#</th><th>처음 표시</th><th>실제 영어 카드</th><th>30초 뒤 화면</th><th>그때도 쓸 만했나?</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<p><a href="../family-dialogue-review/school-lunch-turns.md">근거 발언과 원문 시각</a> · <a href="timeline.json">측정값</a> · <a href="card-review.json">문구 평가</a> · <a href="REPORT.md">검증 범위</a></p></main></html>"""
    (folder / "timeline.html").write_text(content, encoding="utf-8")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    render(cli.parse_args().folder)
