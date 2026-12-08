"""Web adapter: select (a drop-down list), assert_no_text and viewport, on a small local page.
The page shows the chosen city, and says "wide" or "narrow" from the window width.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from reprova_runner.adapters.base import RunContext
from reprova_runner.adapters.web_playwright import WebPlaywrightAdapter, viewport_size
from test_adapters_demo import chromium_available

PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"></head><body>
<select id="city"><option value="ta">תל אביב</option><option value="hz">הרצליה</option></select>
<p id="chosen">תל אביב</p>
<p id="size"></p>
<script>
const city = document.getElementById('city');
city.addEventListener('change', () => { document.getElementById('chosen').textContent = city.selectedOptions[0].textContent; });
const size = () => { document.getElementById('size').textContent = innerWidth < 500 ? 'narrow' : 'wide'; };
addEventListener('resize', size); size();
</script></body></html>""".encode("utf-8")


class Handler(BaseHTTPRequestHandler):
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
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    a = WebPlaywrightAdapter({"id": "t-sel", "location": f"http://127.0.0.1:{server.server_port}"},
                             RunContext("p", "r", tmp_path_factory.mktemp("ev")))
    assert a.validate_configuration() is None
    yield a
    a.cleanup()
    server.shutdown()


def run(adapter, cid, *steps):
    return adapter.execute({"id": cid, "title": cid, "steps": [{"action": "goto", "path": "/"}, *steps]})


def test_select_by_label(adapter):
    r = run(adapter, "S-01", {"action": "select", "selector": "#city", "value": "הרצליה"},
            {"action": "assert_text", "selector": "#chosen", "contains": "הרצליה"})
    assert r.state == "passed", r.actual


def test_select_by_value(adapter):
    r = run(adapter, "S-02", {"action": "select", "selector": "#city", "value": "hz"},
            {"action": "assert_text", "selector": "#chosen", "contains": "הרצליה"})
    assert r.state == "passed", r.actual


def test_select_of_a_missing_option_is_an_error(adapter):
    r = run(adapter, "S-03", {"action": "select", "selector": "#city", "value": "חיפה", "timeout_ms": 1000})
    assert r.state == "error"


def test_assert_no_text_passes_when_the_text_is_absent(adapter):
    r = run(adapter, "S-04", {"action": "assert_no_text", "selector": "#chosen", "contains": "הרצליה"})
    assert r.state == "passed", r.actual


def test_assert_no_text_fails_when_the_text_is_there(adapter):
    r = run(adapter, "S-05", {"action": "assert_no_text", "selector": "#chosen", "contains": "תל אביב"})
    assert r.state == "failed"
    assert "Did not expect" in r.actual


def test_assert_no_text_on_a_missing_element_is_an_error(adapter):
    r = run(adapter, "S-06", {"action": "assert_no_text", "selector": "#nothing", "contains": "x", "timeout_ms": 500})
    assert r.state == "error"


def test_viewport_makes_the_page_narrow(adapter):
    wide = run(adapter, "S-07", {"action": "assert_text", "selector": "#size", "contains": "wide"})
    assert wide.state == "passed", wide.actual
    r = run(adapter, "S-08", {"action": "viewport", "width": 375, "height": 812},
            {"action": "assert_text", "selector": "#size", "contains": "narrow"})
    assert r.state == "passed", r.actual


@pytest.mark.parametrize("step", [
    {"width": 375}, {"width": 100, "height": 800}, {"width": 375, "height": 5000},
    {"width": "375", "height": 812}, {"width": 375.5, "height": 812}, {"width": True, "height": 812},
])
def test_bad_viewport_values_are_rejected(step):
    with pytest.raises(ValueError):
        viewport_size(step)


def test_bad_viewport_in_a_case_is_an_error(adapter):
    r = run(adapter, "S-09", {"action": "viewport", "width": 50, "height": 50})
    assert r.state == "error"
    assert "viewport width" in r.execution_error


def test_capabilities_list_the_new_steps(adapter):
    steps = adapter.discover_capabilities()["steps"]
    assert {"select", "assert_no_text", "viewport"} <= set(steps)
