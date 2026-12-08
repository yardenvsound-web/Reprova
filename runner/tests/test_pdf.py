"""F10: the report_pdf job (pdf.py)."""
import pytest

from fakes import FakeDB
from reprova_runner import pdf
from reprova_runner.queue import Queue
from reprova_runner.worker import handle

PID = "p1"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def finding(fid="f1", prompt="Fix the >= check in the date validator", shots=("e1", "e2", "e3")):
    return {"id": fid, "case_id": "WEB-1", "title": "Checkout date accepts the past", "severity": "high",
            "priority": "p1", "target_id": "web", "steps": ["Open /book", "Pick yesterday"],
            "expected": "Error", "actual": "Booked with password=hunter2",
            "evidence": [{"id": e, "kind": "screenshot", "path": f"{PID}/run1/{e}.png"} for e in shots]
                        + [{"id": "log", "kind": "log", "path": f"{PID}/run1/test.log"}],
            "decision": {"actor": "op@example.com", "at": "2026-12-01T10:00:00Z", "note": "seen twice"},
            "fix_prompt": prompt, "occurrences": 2}


def report(status="approved", lang="en", fix=False, **kw):
    return {"version": 2, "status": status, "language": lang, "include_fix_prompts": fix,
            "created_at": "2026-12-01T09:00:00Z", "approved_at": "2026-12-02T09:00:00Z" if status == "approved" else None,
            "approved_by": "op@example.com",
            "sections": {"scope": "Web booking flow", "exclusions": "", "risks": "Token sk_live_abc in logs", "recommendations": ""},
            "snapshot": {"generated_at": "2026-12-01T09:00:00Z", "project": {"name": "Demo", "client": "Demo client",
                         "targets": [{"id": "web", "kind": "web"}]},
                         "runs": [], "summary": {}, "coverage": [], "untested": [], "findings": [finding()]},
            **kw}


def setup(rep, *, refs=("login",)):
    db = FakeDB([{"id": "hb", "kind": "runner_heartbeat", "status": "running", "claimed_by": "r", "created_at": "0"},
                 {"id": "pdf1", "kind": "report_pdf", "status": "queued", "project_id": PID,
                  "payload": {"report_version": rep["version"]}, "created_at": "1"}])
    db.projects[PID] = {"id": PID, "targets": [{"id": "web", "kind": "web", "secret_refs": list(refs)}], "reports": [rep]}
    return db, Queue(db, "r")


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, content, images):
        self.calls.append((content, images))
        return b"%PDF-1.7\n1 0 obj << /Type /Page >> endobj\n2 0 obj << /Type /Page >> endobj\n/Type /Pages", "<html></html>"


def go(db, q, renderer, secret="sk_live_abc"):
    job = q.claim_next()
    return pdf.run(job, q, renderer=renderer, secret_lookup=lambda pid, ref: secret)


def test_approved_version_is_uploaded_and_the_run_finishes_with_paths():
    db, q = setup(report())
    for e in ("e1", "e2"):
        db.uploads[("evidence", f"{PID}/run1/{e}.png")] = PNG
    rec = Recorder()
    assert go(db, q, rec) == "done"
    row = db.rows["pdf1"]
    assert row["status"] == "done"
    out = row["output"]
    assert out["pdf_path"] == f"{PID}/v2/report-en.pdf" and out["html_path"] == f"{PID}/v2/report-en.html"
    assert out["pages"] == 2 and out["bytes"] > 0
    assert ("reports", out["pdf_path"]) in db.uploads and ("reports", out["html_path"]) in db.uploads
    # only the first two screenshots are embedded, as data URIs
    _, images = rec.calls[0]
    assert sorted(images) == ["f1/e1", "f1/e2"]
    assert images["f1/e1"].startswith("data:image/png;base64,")


def test_a_draft_is_rejected():
    db, q = setup(report(status="draft"))
    rec = Recorder()
    assert go(db, q, rec) == "error"
    assert "not approved" in db.rows["pdf1"]["error"]
    assert rec.calls == [] and not any(b == "reports" for b, _ in db.uploads)


def test_unknown_version_is_an_error():
    db, q = setup(report())
    db.rows["pdf1"]["payload"] = {"report_version": 9}
    assert go(db, q, Recorder()) == "error"
    assert "not found" in db.rows["pdf1"]["error"]


def test_a_missing_screenshot_does_not_fail_the_job():
    db, q = setup(report())
    db.uploads[("evidence", f"{PID}/run1/e1.png")] = PNG     # e2 is gone
    rec = Recorder()
    assert go(db, q, rec) == "done"
    out = db.rows["pdf1"]["output"]
    assert out["screenshots"] == 1 and out["missing_screenshots"] == [f"{PID}/run1/e2.png"]


def test_fix_prompt_is_dropped_when_the_switch_is_off_and_kept_when_on():
    db, q = setup(report(fix=False))
    rec = Recorder()
    go(db, q, rec)
    assert "fix_prompt" not in rec.calls[0][0]["snapshot"]["findings"][0]
    db, q = setup(report(fix=True))
    rec = Recorder()
    go(db, q, rec)
    assert rec.calls[0][0]["snapshot"]["findings"][0]["fix_prompt"].startswith("Fix the")


def test_text_is_redacted_but_ids_dates_and_approver_stay():
    db, q = setup(report())
    rec = Recorder()
    go(db, q, rec)
    content = rec.calls[0][0]
    assert "sk_live_abc" not in str(content)
    assert "[REDACTED:login]" in content["sections"]["risks"]
    assert "hunter2" not in content["snapshot"]["findings"][0]["actual"]
    assert content["approved_by"] == "op@example.com"
    assert content["approved_at"] == "2026-12-02T09:00:00Z"
    assert content["snapshot"]["findings"][0]["case_id"] == "WEB-1"


def test_the_stored_version_is_not_changed():
    rep = report()
    db, q = setup(rep)
    go(db, q, Recorder())
    assert db.projects[PID]["reports"][0]["sections"]["risks"] == "Token sk_live_abc in logs"


def test_worker_routes_report_pdf(monkeypatch):
    db, q = setup(report())
    seen = []
    monkeypatch.setattr(pdf, "run", lambda job, queue: seen.append(job["id"]) or "done")
    assert handle(q.claim_next(), q) == "done"
    assert seen == ["pdf1"]


# ---------------------------------------------------------------- real Chromium

def chromium_or_skip():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            pw.chromium.launch(headless=True).close()
    except Exception as exc:   # pragma: no cover
        pytest.skip(f"Chromium not available: {exc}")


@pytest.mark.parametrize("lang,direction", [("en", "ltr"), ("he", "rtl")])
def test_real_render_direction_and_prompt(lang, direction):
    chromium_or_skip()
    content = pdf.render_content(report(lang=lang, fix=False))
    content = pdf.redact_content(content, pdf.Redactor({}))
    data, html = pdf.render_pdf(content, {"f1/e1": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="})
    assert data.startswith(b"%PDF")
    assert pdf.count_pages(data) >= 1
    assert f'dir="{direction}"' in html.split(">", 2)[1] or f'dir="{direction}"' in html[:300]
    assert "Fix the &gt;= check" not in html and "Fix the >= check" not in html
    assert 'class="shot"' in html
    standalone = pdf.standalone_html(html)
    assert "<style>" in standalone and 'href="report.css"' not in standalone and "render.js" not in standalone


def long_screenshot():
    """A real full-page Playwright capture of a 1280-wide, 4000-tall page."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        p = b.new_page(viewport={"width": 1280, "height": 720})
        p.set_content("<body style='margin:0;font:16px sans-serif'>"
                      + "".join(f"<p style='height:40px;margin:0'>Row {i}: Booking failed with error 500</p>" for i in range(100))
                      + "</body>")
        data = p.screenshot(full_page=True)
        b.close()
    return data


def test_real_long_screenshot_is_cropped_to_one_screen_and_shrunk():
    chromium_or_skip()
    import base64
    from playwright.sync_api import sync_playwright
    png = long_screenshot()
    src = "data:image/png;base64," + base64.b64encode(png).decode()
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        page = b.new_page()
        page.goto(pdf.TEMPLATE.as_uri())
        out = pdf.prepare_shots(page, {"f1/e1": src, "f1/bad": "data:image/png;base64,AAAA"})
        size = page.evaluate("async (s) => { const i = new Image(); i.src = s; await i.decode(); return [i.naturalWidth, i.naturalHeight]; }",
                             out["f1/e1"])
        b.close()
    assert out["f1/e1"].startswith("data:image/jpeg;base64,")
    assert size == [1200, 675]
    assert len(out["f1/e1"]) < len(src) / 2
    assert out["f1/bad"] == "data:image/png;base64,AAAA"     # undecodable: passed on unchanged


def test_pick_shots_puts_the_moment_of_failure_first():
    ev = [{"id": "a", "kind": "log", "path": "x/t_W.log"},
          {"id": "b", "kind": "screenshot", "path": "x/t_W.png"},
          {"id": "c", "kind": "screenshot", "path": "x/t_W_failure.png"},
          {"id": "d", "kind": "screenshot", "path": "x/t_W_try2.png"},
          {"id": "e", "kind": "screenshot", "path": "x/t_W_try2_failure.png"}]
    assert [e["id"] for e in pdf.pick_shots(ev)] == ["c", "b"]
    assert [e["id"] for e in pdf.pick_shots(ev, 4)] == ["c", "b", "e", "d"]
    # older findings have full-page shots only
    assert [e["id"] for e in pdf.pick_shots([ev[1], ev[3]])] == ["b", "d"]


def test_pick_shots_skips_screenshots_deleted_by_retention():
    ev = [{"id": "b", "kind": "screenshot", "path": "x/t_W.png"},
          {"id": "c", "kind": "screenshot", "path": "x/t_W_failure.png", "purged_at": "2026-12-07T10:00:00Z"}]
    assert [e["id"] for e in pdf.pick_shots(ev)] == ["b"]
