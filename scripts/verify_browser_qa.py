#!/usr/bin/env python3
"""
Browser checks of the console and the city map against a running stack.

Drives the controls a person would use, and fails on a wrong result, a JavaScript error, a request
to any other host, or sideways scrolling on a phone or tablet.

    python scripts/verify_browser_qa.py                 # check only
    python scripts/verify_browser_qa.py --screenshots   # also refresh showcase/screenshots/

Needs the API and two simulated nodes running (scripts/showcase_start.sh) and Playwright.
"""

from __future__ import annotations

import argparse
import math
import os
import re
import sys
from pathlib import Path

from playwright.sync_api import Browser, Page, expect, sync_playwright

SHOTS = Path(__file__).resolve().parent.parent / "showcase" / "screenshots"
VIEWS = ("home", "twin", "scenarios", "validation", "chennai", "flood", "mitigation", "emergency", "system")
GPU = ["--use-gl=angle", "--use-angle=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"]
SLOW = 60_000


class Checks:
    def __init__(self, browser: Browser, base: str, shots: bool):
        self.browser, self.base, self.shots = browser, base, shots
        self.failures: list[str] = []

    def record(self, name: str, passed: bool, detail: object = "") -> None:
        print(f"[{'PASS' if passed else 'FAIL'}] {name}{'' if passed else f': {detail}'}")
        if not passed:
            self.failures.append(name)

    def page(self, width: int = 1440, height: int = 900, scale: float = 1) -> tuple[Page, list[str]]:
        page = self.browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=scale).new_page()
        problems: list[str] = []
        page.on("pageerror", lambda e: problems.append(str(e)))
        page.on("console", lambda m: problems.append(m.text) if m.type == "error" and "422" not in m.text else None)

        def local_only(route):
            url = route.request.url
            if url.startswith((self.base, "data:", "blob:")):
                route.continue_()
            else:
                problems.append(f"external request {url}")
                route.abort()

        page.route("**/*", local_only)
        return page, problems

    def run(self, name: str, fn) -> None:
        page, problems = self.page(scale=2 if self.shots else 1)
        try:
            fn(page)
            self.record(name, True)
        except Exception as exc:  # noqa: BLE001 - report every failure, then continue with the next check
            self.record(name, False, str(exc).splitlines()[0])
        self.record(f"{name}: no script errors or external requests", not problems, problems[:3])
        page.context.close()

    def shot(self, page: Page, name: str, full: bool = False) -> None:
        if self.shots:
            # Let entrance fades finish; the flow animation never does.
            page.evaluate("Promise.all(document.getAnimations().filter(a => a.effect.getTiming().iterations !== Infinity).map(a => a.finished.catch(() => {})))")
            page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=full)

    # -- views ---------------------------------------------------------------------------------
    def home(self, page: Page) -> None:
        page.goto(self.base)
        expect(page.locator(".mc-tank .level").first).to_contain_text("cm")
        expect(page.locator(".mc-city .res")).to_contain_text("km²", timeout=SLOW)
        live = page.request.get(f"{self.base}/api/twin/state").json()["tanks"][0]["estimated_level_cm"]
        shown = float(page.locator(".mc-tank .level span").first.inner_text())
        assert abs(shown - live) < 1.5, f"page shows {shown} cm, the twin estimates {live}"
        self.shot(page, "00_mission_control")
        # The level is remembered, and Engineering only adds.
        expect(page.locator(".mc-tank .eng").first).to_be_hidden()
        page.click(".level-switch >> text=Engineering")
        expect(page.locator(".mc-tank .eng").first).to_be_visible()
        page.reload()
        expect(page.locator(".mc-tank .eng").first).to_be_visible()

    def navigation(self, page: Page) -> None:
        """Follows every link in the header, then the tour from start to finish."""
        page.goto(self.base)
        page.wait_for_selector(".mc-tank .level")
        links = {a.get_attribute("href") for a in page.locator("header.bar a").all()}
        for href in sorted(links):
            page.goto(f"{self.base}{href}")
            section = page.locator('header.bar [aria-current="page"]').first
            expect(section).to_be_visible()
            links |= {a.get_attribute("href") for a in page.locator("header.bar a").all()}
        for href in sorted(links):
            page.goto(f"{self.base}{href}")
            expect(page.locator("h1").first).to_be_visible(timeout=SLOW)
        page.goto(self.base)
        page.click(".tour")
        for _ in range(12):
            title = page.locator(".guide h2")
            expect(title).to_be_visible()
            before = title.inner_text()
            last = page.locator(".guide .next").inner_text() == "Finish"
            page.click(".guide .next")
            if last:
                break
            expect(title).not_to_have_text(before)
        expect(page.locator(".guide")).to_be_hidden()

    def twin(self, page: Page) -> None:
        page.goto(f"{self.base}/#twin")
        expect(page.locator(".level small").first).to_have_text("cm")
        page.wait_for_selector(".hist .plot svg")
        self.shot(page, "01_tank_twin")
        page.click('[data-w="5"]')
        expect(page.locator(".plot").first).to_have_attribute("aria-label", re.compile("5 minutes"))
        # Just left of "now": on a fresh start there is nothing further back to point at.
        box = page.locator(".plot").first.bounding_box()
        page.hover(".plot >> nth=0", position={"x": box["width"] * 0.74, "y": box["height"] / 2})
        expect(page.locator(".tip").first).to_be_visible()
        page.locator(".tbl").first.click()
        expect(page.locator(".chart-table tbody tr").first).to_be_visible()
        page.wait_for_selector(".stage canvas")
        page.click('[data-look="tank_01"]')
        page.click('[data-cut="1"]')
        for part in page.locator("[data-part]").all():
            part.click()
            expect(page.locator(".part-text")).not_to_be_empty()
        for cam in page.locator("[data-cam]").all():
            cam.click()
        page.click('button[data-mode="drawing"]')
        expect(page.locator(".flat .drawing").first).to_be_visible()
        page.click('button[data-mode="3d"]')

    def without_webgl(self, page: Page) -> None:
        page.add_init_script("const g = HTMLCanvasElement.prototype.getContext; HTMLCanvasElement.prototype.getContext = function (t, ...a) { return /webgl/.test(t) ? null : g.call(this, t, ...a); };")
        page.goto(f"{self.base}/#twin")
        expect(page.locator(".no3d")).to_be_visible()
        expect(page.locator(".flat .drawing").first).to_be_visible()

    def sensor_fault(self, page: Page) -> None:
        page.goto(f"{self.base}/#twin")
        state = page.locator(".tank-state").first
        expect(state).to_contain_text("Tracking", timeout=SLOW)
        try:
            page.click('[data-node="node_01"][data-act="sensor_fault"]')
            expect(state).to_contain_text("Estimating", timeout=SLOW)
            expect(state).to_contain_text("no usable echo")
            page.wait_for_timeout(8000)
            page.evaluate("scrollTo(0, 0)")
            self.shot(page, "02_sensor_fault")
        finally:
            page.click('[data-node="node_01"][data-act="reconnect"]')
        expect(state).to_contain_text("Tracking", timeout=SLOW)
        expect(page.locator(".gaps tbody tr").first).to_be_visible(timeout=SLOW)

    def demonstration(self, page: Page) -> None:
        """A demonstration changes the real bench, says so on screen, and puts it back when ended."""
        status = f"{self.base}/api/showcase/status"
        page.goto(self.base)
        page.click('[data-demo="failure"]')
        expect(page.locator(".bench-strip")).to_be_visible(timeout=SLOW)
        assert page.request.get(status).json()["active"]
        expect(page.locator(".guide-live")).to_contain_text("no usable echo", timeout=SLOW)
        page.click("text=End demonstration")
        expect(page.locator(".guide")).to_be_hidden()
        expect(page.locator(".bench-strip")).to_be_hidden(timeout=SLOW)
        assert not page.request.get(status).json()["active"]

    def scenarios(self, page: Page) -> None:
        page.goto(f"{self.base}/#scenarios")
        peak = page.locator(".sum tbody tr").first
        expect(peak).to_contain_text("cm")
        self.shot(page, "03_scenarios")
        before = peak.inner_text()
        page.select_option("#preset", "design")
        expect(peak).not_to_have_text(before)
        page.focus(".hit")
        page.keyboard.press("PageUp")
        expect(page.locator(".start").first).to_have_value("level")
        page.fill("#tank_01-q", "5000")
        expect(page.locator(".run-err")).to_contain_text("less than or equal")
        page.fill("#tank_01-q", "40")
        expect(page.locator(".run-err")).to_be_hidden()
        page.click(".play")
        expect(page.locator(".now-t")).not_to_have_text("0 s")

    def validation(self, page: Page) -> None:
        page.goto(f"{self.base}/#validation")
        page.wait_for_selector(".bench td")
        page.click('[data-i="not_metered"]')
        expect(page.locator(".bench tbody tr")).to_have_count(5)
        expect(page.locator(".bench thead th")).to_have_count(6)
        page.fill("#cr", "junk")
        page.click("text=Fit coefficient")
        expect(page.locator(".fit .error")).to_be_visible()
        # Exact Torricelli drain of tank 1 with k = 4.2; not applied to the live twin.
        rows = [(t, (math.sqrt(40) - 4.2 * t / (2 * 299.87)) ** 2) for t in range(0, 180, 20)]
        page.fill("#cr", "\n".join(f"{t}, {h:.3f}" for t, h in rows))
        page.click("text=Fit coefficient")
        expect(page.locator(".fit p").first).to_contain_text("k = 4.2")
        page.locator(".free svg").first.wait_for()
        self.shot(page, "04_validation", full=True)

    def chennai(self, page: Page) -> None:
        page.goto(f"{self.base}/#chennai")
        page.wait_for_selector(".storm svg rect")
        self.shot(page, "05_rainfall_and_reservoirs")
        page.click(".level-switch >> text=Engineering")
        page.click('[data-r="reset"]')
        page.click('[data-r="step"]')
        expect(page.locator(".rs")).to_contain_text("hour 1 of 144")
        page.click('[data-r="reset"]')

    def flood(self, page: Page) -> None:
        page.goto(f"{self.base}/#flood")
        areas = page.locator(".areas")
        expect(areas).to_contain_text("Thandalam", timeout=SLOW)
        self.shot(page, "06_flood_model")
        names = areas.locator("tbody th").all_inner_texts()
        assert len(names) == len(set(names)), f"areas listed twice: {names}"
        page.select_option("#bt", "places")
        expect(areas).to_contain_text("Velachery", timeout=SLOW)
        page.click(".level-switch >> text=Engineering")
        page.fill("#sn", "3")
        page.click("text=Run sweep")
        page.locator(".sens-out svg").first.wait_for(timeout=SLOW)
        page.click("text=Reduced Drainage")
        expect(page.locator(".result h2")).to_contain_text("Reduced", timeout=SLOW)
        for link in page.locator(".dl a").all():
            reply = page.request.get(self.base + link.get_attribute("href"), timeout=SLOW)
            assert reply.ok and len(reply.body()) > 200, link.inner_text()

    def mitigation(self, page: Page) -> None:
        page.goto(f"{self.base}/#mitigation?event=heavy_rainfall&run=1")
        expect(page.locator(".ms-facts")).to_contain_text("km²", timeout=SLOW)
        expect(page.locator(".ms-compare")).to_be_visible(timeout=SLOW)
        expect(page.locator(".all")).to_be_enabled(timeout=SLOW)
        self.shot(page, "10_mitigation_studio", full=True)
        page.click(".tomap")
        expect(page.locator("#compare-split-pane")).to_be_visible(timeout=SLOW)

    def emergency(self, page: Page) -> None:
        page.goto(f"{self.base}/#emergency")
        expect(page.locator(".em-line").first).to_be_visible()
        for number in ("112", "1070", "1077", "1913", "108", "101"):
            expect(page.locator(f'.em-line a[href="tel:{number}"]')).to_be_visible()
            expect(page.locator(f'.em-line [data-copy="{number}"]')).to_be_visible()
        for a in page.locator("main a[target=_blank]").all():
            assert a.get_attribute("href").startswith("https://") and "noopener" in a.get_attribute("rel")
        self.shot(page, "11_emergency", full=True)

    def system(self, page: Page) -> None:
        page.goto(f"{self.base}/#system")
        expect(page.locator(".topo svg")).to_be_visible()
        for part in page.locator(".topo [data-part]").all():
            part.focus()
            page.keyboard.press("Enter")
            expect(page.locator(".topo-more b")).to_be_visible()
        self.shot(page, "12_system")
        page.click(".level-switch >> text=Engineering")
        page.click(".older")
        expect(page.locator(".pos")).to_have_text(re.compile("^16 to"))
        expect(page.locator(".mq code").first).to_be_visible()

    def city_map(self, page: Page) -> None:
        page.goto(f"{self.base}/urban-twin?preset=heavy_rainfall")
        expect(page.locator("#kpi-area")).to_contain_text(re.compile(r"[1-9][\d.]* km"), timeout=SLOW)
        page.wait_for_timeout(5000)
        self.shot(page, "07_city_map")
        expect(page.locator("#map-limits")).to_contain_text("not current flooding")
        page.click("text=Difference")
        expect(page.locator("#delta-legend")).to_be_visible(timeout=SLOW)
        page.click("#btn-swipe-cmp")
        expect(page.locator("#compare-split-pane")).to_be_visible(timeout=SLOW)
        # Both halves show depth: the difference colours must not stay on one side.
        expect(page.locator("#delta-legend")).to_be_hidden()
        page.wait_for_timeout(4000)
        self.shot(page, "08_scenario_comparison")

    def cancelled_run(self, page: Page) -> None:
        """A cancelled run leaves the earlier result, and the picture and its figures still agree."""
        page.goto(f"{self.base}/urban-twin?preset=heavy_rainfall")
        area = page.locator("#kpi-area")
        expect(area).to_contain_text(re.compile(r"[1-9]"), timeout=SLOW)
        before = area.inner_text()
        page.route("**/api/urban/scenario", lambda route: None)
        page.select_option("#preset-select", "reduced_drainage")
        page.click("#run-status button")
        expect(page.locator("#sim-error-box")).to_contain_text("Cancelled")
        expect(page.locator("#run-status")).to_be_hidden()
        assert area.inner_text() == before

    def layouts(self) -> None:
        for label, width, height in (("tablet", 820, 1180), ("phone", 390, 844)):
            for path in [f"/#{v}" for v in VIEWS] + ["/urban-twin"]:
                page, _ = self.page(width, height, 2 if self.shots else 1)
                page.goto(self.base + path)
                page.wait_for_timeout(2500)
                extra = page.evaluate("document.documentElement.scrollWidth - innerWidth")
                self.record(f"{label} {path} fits the screen", extra <= 0, f"{extra}px too wide")
                if path == "/#twin":
                    self.shot(page, f"09_{label}")
                page.context.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="Browser checks of the CivicTwin-R interface")
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--screenshots", action="store_true")
    ap.add_argument("--only", help="run one check, e.g. flood")
    args = ap.parse_args()
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.getenv("CHROME_PATH"), args=GPU)
        checks = Checks(browser, args.base.rstrip("/"), args.screenshots)
        names = ["home", "navigation", "without_webgl", "twin", "sensor_fault", "demonstration", "scenarios", "validation", "chennai", "flood", "mitigation", "emergency", "system", "city_map", "cancelled_run"]
        for name in [args.only] if args.only and args.only != "layouts" else [] if args.only else names:
            checks.run(name, getattr(checks, name))
        if args.only in (None, "layouts"):
            checks.layouts()
        browser.close()
    print(f"{len(checks.failures)} failed" if checks.failures else "All browser checks passed")
    return 1 if checks.failures else 0


if __name__ == "__main__":
    sys.exit(main())
