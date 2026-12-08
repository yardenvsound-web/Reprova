"""Web adapter: per-step timeout_ms, and assert_text that waits for slow pages (a sign-in that redirects,
a list that shows "Loading…" first). The page changes its text after 1.2 s and adds an element after 1.2 s.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from reprova_runner.adapters.base import RunContext
from reprova_runner.adapters.web_playwright import WebPlaywrightAdapter, step_timeout
from test_adapters_demo import chromium_available

PAGE = b"""<!doctype html><html><body>
<p id="status">Loading...</p>
<script>
setTimeout(() => {
  document.getElementById('status').textContent = 'Ready';
  const late = document.createElement('p'); late.id = 'late'; late.textContent = 'Arrived late';
  document.body.appendChild(late);
}, 1200);
</script></body></html>"""


class SlowHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def adapter(tmp_path_factory):
    if not chromium_available():
        pytest.skip("Playwright Chromium is not installed")
    server = ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
    Thread(target=server.serve_forever, daemon=True).start()
    a = WebPlaywrightAdapter({"id": "t-slow", "location": f"http://127.0.0.1:{server.server_port}"},
                             RunContext("p", "r", tmp_path_factory.mktemp("ev")))
    assert a.validate_configuration() is None
    yield a
    a.cleanup()
    server.shutdown()


def run(adapter, cid, *steps):
    return adapter.execute({"id": cid, "title": cid, "steps": [{"action": "goto", "path": "/"}, *steps]})


def test_text_that_arrives_within_timeout_ms_passes(adapter):
    r = run(adapter, "T-01", {"action": "assert_text", "selector": "#status", "contains": "Ready", "timeout_ms": 3000})
    assert r.state == "passed", r.actual


def test_text_that_arrives_after_timeout_ms_fails_with_the_text_seen(adapter):
    r = run(adapter, "T-02", {"action": "assert_text", "selector": "#status", "contains": "Ready", "timeout_ms": 600})
    assert r.state == "failed"
    assert "Loading" in r.actual


def test_default_wait_covers_an_element_added_late(adapter):
    r = run(adapter, "T-03", {"action": "assert_text", "selector": "#late", "contains": "Arrived"})
    assert r.state == "passed", r.actual


def test_element_that_never_appears_is_an_execution_error(adapter):
    r = run(adapter, "T-04", {"action": "assert_text", "selector": "#never", "contains": "x", "timeout_ms": 600})
    assert r.state == "error"


@pytest.mark.parametrize("bad", ["3000", 100, 60001, True])
def test_bad_timeout_ms_is_an_execution_error(adapter, bad):
    r = run(adapter, "T-05", {"action": "assert_text", "selector": "#status", "contains": "Ready", "timeout_ms": bad})
    assert r.state == "error"
    assert "timeout_ms" in r.execution_error


def test_step_timeout_rules():
    assert step_timeout({}, 4000) == 4000
    assert step_timeout({"timeout_ms": 15000}, 4000) == 15000
    assert step_timeout({"timeout_ms": 500}, 4000) == 500
    assert step_timeout({"timeout_ms": 60000.0}, 4000) == 60000
    for bad in (None,):
        assert step_timeout({"timeout_ms": bad}, 8000) == 8000
    for bad in ("15000", 499, 60001, False, [1]):
        with pytest.raises(ValueError):
            step_timeout({"timeout_ms": bad}, 4000)
