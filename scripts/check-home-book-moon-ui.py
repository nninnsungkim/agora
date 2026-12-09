"""Open the two household sessions from the real home screen with offline audio."""
import argparse
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from tests.ui_onboarding import finish_onboarding


ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT / "scripts/check-korean-pilot-ui.py"))


def verify(pw, database, language, case, width):
    ko = language == "ko"
    with fixture["family_window"](pw, database, width=width,
                                  provider_factory=fixture["FixtureProvider"]) as (page, family, _, _):
        if ko:
            page.locator("#family-language").select_option("ko")
        finish_onboarding(page)
        if case == "moon":
            label = "내 엄지 뒤에 뭐가 보일까?" if ko else "What's behind my thumb?"
            page.get_by_role("button", name=label, exact=True).click()
        else:
            label = "우리 집 책으로 토론" if ko else "Talk about our book"
            page.get_by_role("button", name=label, exact=True).click()
            entry = page.locator("#agora-book-form")
            line = ("샬롯의 거미줄 — 거미줄에 처음 글씨가 나온 데까지 읽었어." if ko else
                    "Charlotte’s Web — we just read the first words in the web.")
            entry.get_by_role("textbox").fill(line)
            with page.expect_response("**/companion/reply") as reply:
                entry.get_by_role("button", name="계획 열기" if ko else "Open the plan").click()
            assert reply.value.ok
            brief = reply.value.json()["starting_choice"]["brief"]

        detail = page.locator(".agora-one-page")
        expect(detail.locator("dl dt")).to_have_count(3)
        readings = detail.locator("details")
        expect(readings).not_to_have_attribute("open", "")
        readings.locator("summary").click()
        expect(readings.locator("a").first).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        title = page.locator("#plan-title").inner_text()
        start = page.get_by_role("button", name="함께 시작" if ko else "Start together", exact=True)
        if case == "moon":
            with page.expect_response("**/family/plans/save") as saved:
                start.click()
            assert saved.value.ok
            brief = saved.value.json()["plan"]["brief"]
        else:
            start.click()
        assert title == brief["title"]
        expect(page.locator("#plan-opening:visible, #companion-recording-opening:visible")).to_have_text(brief["opening"])
        page.locator("#recording-assent").check()
        page.locator("#start-recording").click()
        expect(page.locator("#recording-indicator")).to_have_text("녹음 중" if ko else "Recording", timeout=24000)
        active = family.rehearsal.engine.state.session_brief
        for field in ("saved_plan", "session_guide", "inquiry_routes", "background_facts", "parent_briefing"):
            assert active[field] == brief[field], field
        return dict(case=case, language=language, width=width, title=title,
                    next_moves=len(brief["parent_briefing"]["responses"]),
                    readings=len(brief["background_facts"]), saved_version=brief["saved_plan"]["version"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as temp, sync_playwright() as playwright:
        cases = []
        for lang, width in (("en", 1100), ("ko", 390), ("en", 390)):
            for case in ("moon", "book"):
                database = Path(temp) / f"{lang}-{width}-{case}.db"
                cases.append(verify(playwright, database, lang, case, width))
                print(f"{lang} {width}px {case}: saved and started", flush=True)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(dict(browser="Edge", audio_and_model="fixtures", paid_calls=0,
                                            cases=cases), ensure_ascii=False, indent=2), encoding="utf-8")
