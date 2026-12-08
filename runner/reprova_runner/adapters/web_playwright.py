"""F15: Web adapter (Playwright), from the PoC step runner.

Case steps:
  {"action": "goto", "path": "/"}
  {"action": "fill", "selector": "#nights", "value": "0"}
  {"action": "fill", "selector": "#password", "secret": "demo_web_login"}   value from the Keychain
  {"action": "click", "selector": "button[type=submit]"}
  {"action": "assert_text", "selector": "#message", "contains": "Please enter"}
  {"action": "select", "selector": "#city", "value": "Haifa"}         picks the option by its value or label
  {"action": "assert_no_text", "selector": "#results", "contains": "0 items"}
  {"action": "viewport", "width": 375, "height": 812}                 a phone-size screen from here on

assert_no_text reads the element once, as soon as it exists: put an assert_text before it that proves the
content has loaded, otherwise it can pass on a page that is still empty.

Any step may carry "timeout_ms" (500-60000): how long that step waits, for a slow page such as a sign-in
that redirects. Without it a step waits step_timeout_ms (4 s) and goto waits 8 s. assert_text waits until
the element exists and then until its text contains the value (it re-reads the text while the page loads);
an element that never appears is an execution error, text that never matches is a failure.

When a case fails or errors, two screenshots are kept:
  <case>_failure.png  the screen at the moment of failure: the element of the failing step is scrolled
                      into view and outlined in red (when it exists). The report shows this one first.
  <case>.png          the whole page, top to bottom.
"""
from __future__ import annotations

from time import perf_counter
from typing import Any

import httpx

from ..results import now_iso
from .base import TestAdapter

# Navigation errors that mean "the environment is not there", not "the product is wrong".
MIN_STEP_MS, MAX_STEP_MS = 500, 60000
GOTO_TIMEOUT_MS = 8000
MIN_SIDE, MAX_SIDE = 200, 4000   # viewport width and height, in pixels
UNREACHABLE = ("ERR_CONNECTION_REFUSED", "ERR_NAME_NOT_RESOLVED", "ERR_CONNECTION_TIMED_OUT",
               "ERR_ADDRESS_UNREACHABLE", "ERR_BLOCKED_BY_ADMINISTRATOR", "ERR_INTERNET_DISCONNECTED")


class _SharedBrowser:
    """One Playwright and one Chromium for every Web target of a run.

    Playwright's sync API allows a single instance per thread, so a second Web target that started its
    own failed with "Sync API inside the asyncio loop". Each target takes the browser in
    validate_configuration and gives it back in cleanup; the last one closes it. Every case still gets
    its own browser context, so cookies and storage never pass between cases or targets.
    """

    def __init__(self):
        self.pw = None
        self.browser = None
        self.users = 0

    def acquire(self):
        if self.browser is None:
            from playwright.sync_api import sync_playwright
            pw = sync_playwright().start()
            try:
                self.browser = pw.chromium.launch(headless=True)
            except Exception:
                pw.stop()
                raise
            self.pw = pw
        self.users += 1
        return self.browser

    def release(self):
        if self.users == 0:
            return
        self.users -= 1
        if self.users == 0:
            for closer in (getattr(self.browser, "close", None), getattr(self.pw, "stop", None)):
                try:
                    if closer:
                        closer()
                except Exception:
                    pass
            self.browser = self.pw = None


_SHARED = _SharedBrowser()


class WebPlaywrightAdapter(TestAdapter):
    name = "web_playwright"
    step_timeout_ms = 4000

    def __init__(self, target, ctx):
        super().__init__(target, ctx)
        self._browser = None

    @property
    def base_url(self) -> str:
        return self.target["location"].rstrip("/")

    def validate_configuration(self) -> str | None:
        try:
            httpx.get(self.base_url + "/", timeout=5, follow_redirects=False)
        except httpx.HTTPError as exc:
            return f"Environment unreachable: {type(exc).__name__} for {self.base_url}"
        try:
            self._browser = _SHARED.acquire()
        except Exception as exc:  # missing browser is our setup problem: reported as error per case
            self._setup_error = f"Playwright could not start: {exc}"[:400]
        return None

    def discover_capabilities(self) -> dict[str, Any]:
        return {"steps": ["goto", "fill", "click", "select", "assert_text", "assert_no_text", "viewport"], "evidence": ["log", "trace", "screenshot"]}

    def execute(self, case, attempt=1):
        started_at, t0 = now_iso(), perf_counter()
        log_path = self.safe_name(case["id"], attempt, ".log")
        lines = [f"case {case['id']} attempt {attempt} on {self.base_url}"]
        if getattr(self, "_setup_error", None) or not self._browser:
            return self.result(case, "error", execution_error=getattr(self, "_setup_error", "browser not started"),
                               actual="Execution error (engine)", started_at=started_at, finished_at=now_iso())

        context = self._browser.new_context(accept_downloads=False)
        page = context.new_page()
        page.set_default_timeout(self.step_timeout_ms)
        page.on("console", lambda m: lines.append(f"console.{m.type}: {m.text}"))
        page.on("pageerror", lambda e: lines.append(f"pageerror: {e}"))
        context.tracing.start(screenshots=True, snapshots=True, sources=False)
        state, actual, expected, exec_error = "passed", "Assertions passed", case.get("expected", ""), ""
        evidence: list[str] = []
        focus = None   # selector of the step being run, to show it in the failure screenshot
        try:
            for step in case.get("steps", []):
                op = step.get("action")
                focus = step.get("selector")
                wait = step_timeout(step, GOTO_TIMEOUT_MS if op == "goto" else self.step_timeout_ms)
                if op == "goto":
                    url = self.base_url + step.get("path", "/")
                    lines.append(f"goto {url}")
                    page.goto(url, wait_until="domcontentloaded", timeout=wait)
                elif op == "fill":
                    value = self.secret(step["secret"]) if step.get("secret") else str(step.get("value", ""))
                    lines.append(f"fill {step['selector']} = {value}")   # redacted before upload (F05)
                    page.locator(step["selector"]).fill(value, timeout=wait)
                elif op == "click":
                    lines.append(f"click {step['selector']}")
                    page.locator(step["selector"]).click(timeout=wait)
                elif op == "select":
                    value = str(step.get("value", ""))
                    lines.append(f"select {step['selector']} = {value}")
                    page.locator(step["selector"]).select_option(value, timeout=wait)
                elif op == "viewport":
                    width, height = viewport_size(step)
                    lines.append(f"viewport {width}x{height}")
                    page.set_viewport_size({"width": width, "height": height})
                elif op == "assert_no_text":
                    expected = expected or f"{step['selector']} does not contain {step['contains']!r}"
                    loc = page.locator(step["selector"])
                    loc.wait_for(state="attached", timeout=wait)
                    text = loc.inner_text(timeout=1000)
                    lines.append(f"assert_no_text {step['selector']} contains {step['contains']!r}: got {text!r}")
                    if step["contains"] in text:
                        raise AssertionError(f"Did not expect {step['contains']!r} in {step['selector']}, got {text!r}")
                elif op == "assert_text":
                    expected = expected or f"{step['selector']} contains {step['contains']!r}"
                    text = self._wait_for_text(page, step["selector"], step["contains"], wait)
                    lines.append(f"assert_text {step['selector']} contains {step['contains']!r}: got {text!r}")
                    if step["contains"] not in text:
                        raise AssertionError(f"Expected {step['contains']!r} in {step['selector']}, got {text!r}")
                else:
                    raise ValueError(f"Unsupported web step: {op}")
        except AssertionError as exc:
            state, actual = "failed", str(exc)[:500]
        except LookupError as exc:
            state, actual = "blocked", str(exc)
        except Exception as exc:
            detail = str(exc)[:500]
            if any(code in detail for code in UNREACHABLE):
                state, actual = "blocked", "Environment unreachable during navigation"
            else:
                # a step that cannot run (timeout, missing element, bad selector) is our engine/test problem
                state, actual, exec_error = "error", "Execution error (engine)", detail
            lines.append(f"{type(exc).__name__}: {detail}")
        finally:
            # F37: the trace (the heavy file) is kept only for a test that failed or hit an error.
            # A test that passed keeps its log and one screenshot.
            heavy = state in ("failed", "error")
            trace = self.safe_name(case["id"], attempt, "_trace.zip")
            try:
                if heavy:
                    context.tracing.stop(path=str(trace))
                    evidence.append(trace.name)
                else:
                    context.tracing.stop()
            except Exception:
                pass
            if state == "passed":
                shot = self.safe_name(case["id"], attempt, ".png")
                try:
                    page.screenshot(path=str(shot), full_page=False, timeout=self.step_timeout_ms)
                    evidence.append(shot.name)
                except Exception:
                    pass
            if heavy:
                moment = self.safe_name(case["id"], attempt, "_failure.png")
                try:
                    self._show(page, focus)
                    page.screenshot(path=str(moment), full_page=False, timeout=self.step_timeout_ms)
                    evidence.append(moment.name)
                except Exception:
                    pass
                shot = self.safe_name(case["id"], attempt, ".png")
                try:
                    page.screenshot(path=str(shot), full_page=True)
                    evidence.append(shot.name)
                except Exception:
                    pass
            context.close()
            lines.append(f"state {state}")
            log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            evidence.insert(0, log_path.name)

        return self.result(case, state, expected=expected, actual=actual, execution_error=exec_error,
                           duration_ms=round((perf_counter() - t0) * 1000), started_at=started_at,
                           finished_at=now_iso(), evidence=evidence)

    @staticmethod
    def _wait_for_text(page, selector, contains, wait_ms):
        """The element's text once it contains `contains`, or its last text when wait_ms runs out.
        An element that never appears raises (an execution error, not a product failure)."""
        loc = page.locator(selector)
        deadline = perf_counter() + wait_ms / 1000
        loc.wait_for(state="attached", timeout=wait_ms)
        while True:
            text = loc.inner_text(timeout=1000)   # the element is there: reading its text is quick
            left = (deadline - perf_counter()) * 1000
            if contains in text or left <= 0:
                return text
            page.wait_for_timeout(min(200, left))

    @staticmethod
    def _show(page, selector):
        """Scroll the failing step's element into view and outline it. Missing element: leave the screen as is."""
        if not selector:
            return
        try:
            el = page.locator(selector).first
            if el.count() == 0:
                return
            el.scroll_into_view_if_needed(timeout=1000)
            el.evaluate("(n) => { n.style.outline = '3px solid #EF4444'; n.style.outlineOffset = '2px'; }", timeout=1000)
        except Exception:
            pass

    def cleanup(self):
        if self._browser is not None:
            self._browser = None
            _SHARED.release()


def step_timeout(step: dict[str, Any], default_ms: int) -> int:
    """The step's own wait in ms, or default_ms. A bad value is the test's problem (an execution error)."""
    value = step.get("timeout_ms")
    if value is None:
        return default_ms
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not MIN_STEP_MS <= value <= MAX_STEP_MS:
        raise ValueError(f"timeout_ms must be a number from {MIN_STEP_MS} to {MAX_STEP_MS}, got {value!r}")
    return int(value)


def viewport_size(step: dict[str, Any]) -> tuple[int, int]:
    """Width and height of a viewport step. A bad value is the test's problem (an execution error)."""
    sides = []
    for key in ("width", "height"):
        value = step.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or not MIN_SIDE <= value <= MAX_SIDE:
            raise ValueError(f"viewport {key} must be a whole number from {MIN_SIDE} to {MAX_SIDE}, got {value!r}")
        sides.append(value)
    return sides[0], sides[1]
