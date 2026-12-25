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
VIEWS = ("twin", "scenarios", "validation", "chennai", "flood", "system")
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
        page.click('[data-mode="3d"]')
        page.wait_for_selector(".stage3d canvas")

    def sensor_fault(self, page: Page) -> None:
        page.goto(f"{self.base}/#twin")
        state = page.locator(".tank-state").first
        expect(state).to_contain_text("Tracking", timeout=SLOW)
        try:
            page.click('[data-node="node_01"][data-act="sensor_fault"]')
            expect(state).to_contain_text("Estimating", timeout=SLOW)
            expect(state).to_contain_text("no usable echo")
            page.wait_for_timeout(8000)
            self.shot(page, "02_sensor_fault")
        finally:
            page.click('[data-node="node_01"][data-act="reconnect"]')
        expect(state).to_contain_text("Tracking", timeout=SLOW)
        expect(page.locator(".gaps tbody tr").first).to_be_visible(timeout=SLOW)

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
        page.fill("#sn", "3")
        page.click("text=Run sweep")
        page.locator(".sens-out svg").first.wait_for(timeout=SLOW)
        page.click("text=Reduced Drainage")
        expect(page.locator(".result h2")).to_contain_text("Reduced", timeout=SLOW)
        for link in page.locator(".dl a").all():
            reply = page.request.get(self.base + link.get_attribute("href"), timeout=SLOW)
            assert reply.ok and len(reply.body()) > 200, link.inner_text()

    def system(self, page: Page) -> None:
        page.goto(f"{self.base}/#system")
        expect(page.locator(".sv tr").first).to_contain_text("Running")
        page.click(".older")
        expect(page.locator(".pos")).to_have_text(re.compile("^16 to"))
        expect(page.locator(".mq code").first).to_be_visible()

    def city_map(self, page: Page) -> None:
        page.goto(f"{self.base}/urban-twin?preset=heavy_rainfall")
        expect(page.locator("#kpi-area")).to_contain_text(re.compile(r"[1-9][\d.]* km"), timeout=SLOW)
        page.wait_for_timeout(5000)
        self.shot(page, "07_city_map")
        page.click("#btn-swipe-cmp")
        expect(page.locator("#compare-split-pane")).to_be_visible(timeout=SLOW)
        page.wait_for_timeout(4000)
        self.shot(page, "08_scenario_comparison")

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
        names = ["twin", "sensor_fault", "scenarios", "validation", "chennai", "flood", "system", "city_map"]
        for name in [args.only] if args.only and args.only != "layouts" else [] if args.only else names:
            checks.run(name, getattr(checks, name))
        if args.only in (None, "layouts"):
            checks.layouts()
        browser.close()
    print(f"{len(checks.failures)} failed" if checks.failures else "All browser checks passed")
    return 1 if checks.failures else 0


if __name__ == "__main__":
    sys.exit(main())
