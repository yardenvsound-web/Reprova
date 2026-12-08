"""F10: turn an approved report version into a PDF (job kind report_pdf).

The console queues runs {kind: 'report_pdf', payload: {report_version: N}}. The runner:
  1. reads the project and the version; only an approved version gets a PDF (decision 3);
  2. downloads up to 2 screenshots per finding from the evidence bucket (decision 2);
     a missing screenshot is listed but does not fail the job; each is cropped to its top
     screen and shrunk to a JPEG in Chromium (prepare_shots), so it stays readable and light;
  3. redacts the text fields with the project's Keychain values and the secret patterns (F05);
  4. renders report-template/report.html, the same template as the preview, in Chromium;
  5. uploads report-<lang>.pdf and report-<lang>.html to reports/<project>/v<N>/ and
     finishes with output {pdf_path, html_path, pages, bytes}.

The runner never writes projects (ARCHITECTURE decision 6): the console copies the paths
into the version when it sees the finished run.
"""
from __future__ import annotations

import base64
import copy
import json
import logging
import re
from pathlib import Path
from typing import Any, Callable

from . import secrets as secretsmod
from .queue import Queue
from .redact import Redactor

log = logging.getLogger("reprova_runner.pdf")

TEMPLATE = Path(__file__).resolve().parents[2] / "report-template" / "report.html"
SHOTS_PER_FINDING = 2
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


class ReportError(Exception):
    """A request the runner cannot turn into a PDF (an operator problem, not an engine one)."""


def find_version(project: dict, version: Any) -> dict:
    for r in project.get("reports") or []:
        if r.get("version") == version:
            return r
    raise ReportError(f"report version {version} not found")


def render_content(report: dict) -> dict:
    """The same shape as renderContent() in assets/js/report-logic.js."""
    return {
        "version": report.get("version"), "status": report.get("status"), "language": report.get("language") or "en",
        "include_fix_prompts": bool(report.get("include_fix_prompts")),
        "approved_at": report.get("approved_at"), "approved_by": report.get("approved_by"),
        "created_at": report.get("created_at"),
        "sections": report.get("sections") or {}, "snapshot": report.get("snapshot"),
    }


def redact_content(content: dict, redactor: Redactor) -> dict:
    """Redact the free text. IDs, dates and the approver stay as they are."""
    c = copy.deepcopy(content)
    c["sections"] = {k: redactor.text(v) for k, v in (c.get("sections") or {}).items()}
    snap = c.get("snapshot") or {}
    for f in snap.get("findings") or []:
        for key in ("title", "expected", "actual", "fix_prompt"):
            if isinstance(f.get(key), str):
                f[key] = redactor.text(f[key])
        f["steps"] = redactor.obj(f.get("steps") or [])
        if isinstance(f.get("decision"), dict) and f["decision"].get("note"):
            f["decision"]["note"] = redactor.text(f["decision"]["note"])
        for e in f.get("evidence") or []:
            e["path"] = redactor.text(str(e.get("path") or ""), structured=True)
    if not c.get("include_fix_prompts"):   # never ship a prompt the operator switched off
        for f in snap.get("findings") or []:
            f.pop("fix_prompt", None)
    return c


def pick_shots(evidence: list[dict], n: int = SHOTS_PER_FINDING) -> list[dict]:
    """The screenshots a report shows: the screen at the moment of failure first, then the full page.
    Same rule as pickShots() in assets/js/report-logic.js."""
    # F37: a screenshot the retention policy deleted is missing, never a broken image
    shots = [e for e in evidence if e.get("kind") == "screenshot" and not e.get("purged_at")]
    moment = [e for e in shots if str(e.get("path", "")).endswith("_failure.png")]
    full = [e for e in shots if e not in moment]
    first = moment[:1] + full[:1]
    rest = [e for e in moment[1:] + full[1:]]
    return (first + rest)[:n]


def collect_images(content: dict, download: Callable[[str, str], bytes]) -> tuple[dict[str, str], list[str]]:
    """Data URIs for the first screenshots of each finding, keyed "<finding>/<evidence>"."""
    images: dict[str, str] = {}
    missing: list[str] = []
    for f in (content.get("snapshot") or {}).get("findings") or []:
        for e in pick_shots(f.get("evidence") or []):
            path = str(e.get("path") or "")
            try:
                data = download("evidence", path)
            except Exception as exc:
                log.warning("screenshot %s not available: %s", path, exc)
                missing.append(path)
                continue
            mime = IMAGE_TYPES.get(Path(path).suffix.lower(), "image/png")
            images[f"{f.get('id')}/{e.get('id')}"] = f"data:{mime};base64,{base64.b64encode(data).decode()}"
    return images, missing


def project_secrets(project: dict, lookup: Callable[[str, str], str | None]) -> dict[str, str]:
    found: dict[str, str] = {}
    for t in project.get("targets") or []:
        for ref in t.get("secret_refs") or []:
            value = lookup(project["id"], ref)
            if value:
                found[ref] = value
    return found


def footer(lang: str) -> str:
    page = "עמוד" if lang == "he" else "Page"
    of = "מתוך" if lang == "he" else "of"
    direction = "rtl" if lang == "he" else "ltr"
    return (f'<div dir="{direction}" style="width:100%;font:8px sans-serif;color:#667;padding:0 16mm;'
            f'text-align:center">{page} <span class="pageNumber"></span> {of} <span class="totalPages"></span></div>')


# Screenshots are full-page captures. Squeezed into the 90 mm box of the report, a long page
# becomes unreadable, so the PDF shows the top screen of each one (the 1280x720 viewport the
# web adapter uses) at full width, as JPEG; the full file stays in the evidence list.
SHOT_MAX_WIDTH = 1200
SHOT_ASPECT = 720 / 1280
SHOT_QUALITY = 0.85

PREPARE_SHOTS_JS = """async ([images, maxW, aspect, quality]) => {
  const out = {};
  for (const [key, src] of Object.entries(images)) {
    try {
      const img = new Image();
      img.src = src;
      await img.decode();
      const cropH = Math.min(img.naturalHeight, Math.round(img.naturalWidth * aspect));
      const scale = Math.min(1, maxW / img.naturalWidth);
      const c = document.createElement('canvas');
      c.width = Math.round(img.naturalWidth * scale);
      c.height = Math.round(cropH * scale);
      const g = c.getContext('2d');
      g.fillStyle = '#fff';
      g.fillRect(0, 0, c.width, c.height);
      g.imageSmoothingQuality = 'high';
      g.drawImage(img, 0, 0, img.naturalWidth, cropH, 0, 0, c.width, c.height);
      out[key] = c.toDataURL('image/jpeg', quality);
    } catch (e) {
      out[key] = src;   // an image Chromium cannot decode is passed on unchanged
    }
  }
  return out;
}"""


def prepare_shots(page, images: dict[str, str]) -> dict[str, str]:
    if not images:
        return {}
    return page.evaluate(PREPARE_SHOTS_JS, [images, SHOT_MAX_WIDTH, SHOT_ASPECT, SHOT_QUALITY])


def render_pdf(content: dict, images: dict[str, str]) -> tuple[bytes, str]:
    """Chromium renders the template exactly like the preview iframe. Returns (pdf, html)."""
    from playwright.sync_api import sync_playwright

    lang = "he" if content.get("language") == "he" else "en"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.goto(TEMPLATE.as_uri(), wait_until="load")
            images = prepare_shots(page, images)
            page.evaluate("([c, i]) => ReprovaReport.render(c, { images: i })", [content, images])
            page.evaluate("() => document.fonts.ready.then(() => true)")
            page.wait_for_function("() => Array.from(document.images).every((i) => i.complete)")
            html = page.content()
            pdf = page.pdf(format="A4", print_background=True, display_header_footer=True,
                           header_template="<div></div>", footer_template=footer(lang),
                           prefer_css_page_size=True)
        finally:
            browser.close()
    return pdf, html


def count_pages(pdf: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", pdf))


def standalone_html(html: str) -> str:
    """The saved HTML points at report.css by relative path; inline it so the file stands alone."""
    css = (TEMPLATE.parent / "report.css").read_text(encoding="utf-8")
    html = re.sub(r'<link rel="stylesheet" href="report.css">', f"<style>\n{css}\n</style>", html)
    return re.sub(r'<script src="render.js"></script>\s*', "", html)


def run(job: dict[str, Any], queue: Queue, *,
        renderer: Callable[[dict, dict], tuple[bytes, str]] = render_pdf,
        secret_lookup: Callable[[str, str], str | None] = secretsmod.get_client) -> str:
    db = queue.db
    run_id, pid = job["id"], job.get("project_id")
    payload = job.get("payload") or {}
    if isinstance(payload, str):
        payload = json.loads(payload)
    try:
        project = db.get_project(pid) if pid else None
        if not project:
            raise ReportError("project not found")
        report = find_version(project, payload.get("report_version"))
        if report.get("status") != "approved":
            raise ReportError(f"report v{report.get('version')} is not approved; only an approved version gets a PDF")
        if not report.get("snapshot"):
            raise ReportError(f"report v{report.get('version')} has no snapshot")
    except ReportError as exc:
        queue.fail(run_id, str(exc))
        return "error"

    queue.beat(run_id)
    content = redact_content(render_content(report), Redactor(project_secrets(project, secret_lookup)))
    images, missing = collect_images(content, db.download)
    queue.beat(run_id)

    pdf, html = renderer(content, images)
    lang = content["language"]
    base = f"{pid}/v{report['version']}/report-{lang}"
    db.upload("reports", base + ".pdf", pdf, "application/pdf")
    db.upload("reports", base + ".html", standalone_html(html).encode("utf-8"), "text/html; charset=utf-8")
    output = {"pdf_path": base + ".pdf", "html_path": base + ".html", "pages": count_pages(pdf), "bytes": len(pdf),
              "language": lang, "screenshots": len(images), "missing_screenshots": missing}
    queue.finish(run_id, extra={"output": output})
    log.info("report v%s of %s: %s (%s pages)", report["version"], pid, base + ".pdf", output["pages"])
    return "done"
