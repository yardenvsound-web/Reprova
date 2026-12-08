// Reprova report template: one renderer for the in-browser preview and for the runner's PDF.
// A classic script with no import/export, so it loads in a page, in Playwright (file://) and in
// node --test alike. It sets globalThis.ReprovaReport = { render, toHTML, STRINGS }.
// toHTML(content, opts) is pure: content in, HTML string out. render() writes it into the page.
//   content: renderContent(report) from assets/js/report-logic.js
//   opts.images: { "<finding id>/<evidence id>": "data:image/png;base64,..." } (the runner embeds them)
(function () {
  const STRINGS = {
    en: {
      title: 'QA report', client: 'Client', product: 'Product', version: 'Version', build: 'Build',
      date: 'Date', prepared_by: 'Prepared by', approved: 'Approved', draft: 'Draft — not approved',
      scope: 'Scope', exclusions: 'Exclusions & limits', summary: 'Execution summary', coverage: 'Test coverage',
      findings: 'Verified findings', clusters: 'Root-cause clusters', risks: 'Risks',
      recommendations: 'Recommendations', untested: 'Untested areas',
      passed: 'Passed', failed: 'Failed', error: 'Error', flaky: 'Flaky', blocked: 'Blocked', skipped: 'Skipped',
      not_run: 'Not run', runs: 'Runs', cases: 'Cases', methodology: 'Methodology',
      id: 'ID', finding: 'Finding', severity: 'Severity', priority: 'Priority', target: 'Target', seen: 'Seen',
      critical: 'Critical', high: 'High', medium: 'Medium', low: 'Low', none: '—',
      steps: 'Steps to reproduce', expected: 'Expected', actual: 'Actual', evidence: 'Evidence', purged: 'deleted by retention policy on {date}',
      decision: 'Decision', verified_by: 'Verified by {actor} on {at}', fix_prompt: 'Fix prompt',
      no_findings: 'No verified findings in this version.', none_listed: 'Nothing to list.',
      only_verified: 'Only findings verified by the QA operator are listed as issues. Suspected findings and test-engine faults are not.',
      clusters_na: 'Not available in this version.', reason_skipped: 'Skipped', reason_blocked: 'Blocked',
      reason_not_run: 'Not run', reason_no_cases: 'No test cases', part: 'Part', times: '{n}×',
      page: 'Page', no_snapshot: 'The data for this version has not been built yet.',
      fixed: 'Fixed since last report', fixed_intro: 'A retest of the original reproduction passed on every attempt, so these findings are fixed. They are no longer open issues.',
      date_fixed: 'Retested',
    },
    he: {
      title: 'דו״ח QA', client: 'לקוח', product: 'מוצר', version: 'גרסה', build: 'Build',
      date: 'תאריך', prepared_by: 'הוכן על ידי', approved: 'מאושר', draft: 'טיוטה, לא מאושר',
      scope: 'היקף', exclusions: 'החרגות ומגבלות', summary: 'סיכום הרצה', coverage: 'כיסוי בדיקות',
      findings: 'ממצאים מאומתים', clusters: 'אשכולות שורש', risks: 'סיכונים',
      recommendations: 'המלצות', untested: 'מה לא נבדק',
      passed: 'עברו', failed: 'נכשלו', error: 'תקלת הרצה', flaky: 'Flaky', blocked: 'חסומות', skipped: 'דולגו',
      not_run: 'לא רצו', runs: 'הרצות', cases: 'בדיקות', methodology: 'מתודולוגיה',
      id: 'מזהה', finding: 'ממצא', severity: 'חומרה', priority: 'עדיפות', target: 'יעד', seen: 'הופעות',
      critical: 'קריטית', high: 'גבוהה', medium: 'בינונית', low: 'נמוכה', none: '—',
      steps: 'צעדים לשחזור', expected: 'צפוי', actual: 'בפועל', evidence: 'ראיות', purged: 'נמחק לפי מדיניות השמירה ב-{date}',
      decision: 'החלטה', verified_by: 'אומת על ידי {actor} ב-{at}', fix_prompt: 'פרומפט לתיקון',
      no_findings: 'אין ממצאים מאומתים בגרסה הזו.', none_listed: 'אין מה לפרט.',
      only_verified: 'רק ממצאים שאומתו על ידי מפעיל ה-QA מופיעים כבעיות. ממצאים חשודים ותקלות של מנוע הבדיקות לא מופיעים.',
      clusters_na: 'לא זמין בגרסה הזו.', reason_skipped: 'דולגה', reason_blocked: 'חסומה',
      reason_not_run: 'לא רצה', reason_no_cases: 'אין בדיקות', part: 'חלק', times: '{n}×',
      page: 'עמוד', no_snapshot: 'הנתונים לגרסה הזו עוד לא נבנו.',
      fixed: 'תוקנו מאז הדו״ח הקודם', fixed_intro: 'בדיקה חוזרת של השחזור המקורי עברה בכל הניסיונות, ולכן הממצאים האלה תוקנו. הם כבר לא בעיות פתוחות.',
      date_fixed: 'נבדק שוב',
    },
  };

  const SEV_CLASS = { critical: 'bad', high: 'bad', medium: 'warn', low: 'info' };

  function esc(v) {
    return String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  // ids, paths, code and prompts stay left-to-right inside a Hebrew report
  function ltr(v, cls = 'mono') {
    return `<bdi dir="ltr" class="${cls}">${esc(v)}</bdi>`;
  }
  // free text from the data (titles, steps, expected/actual) keeps its own direction
  function auto(v) {
    return `<bdi>${esc(v)}</bdi>`;
  }
  function para(text, t) {
    const s = String(text || '').trim();
    if (!s) return `<p class="muted">${esc(t.none_listed)}</p>`;
    return s.split(/\n{2,}/).map((p) => `<p>${esc(p).replace(/\n/g, '<br>')}</p>`).join('');
  }
  function fmtDate(iso, lang) {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return esc(iso);
    return d.toLocaleDateString(lang === 'he' ? 'he-IL' : 'en-GB', { year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC' });
  }
  function fill(s, vars) {
    return s.replace(/\{(\w+)\}/g, (_, k) => vars[k] ?? '');
  }
  function sevPill(sev, t) {
    if (!sev) return `<span class="pill err"><span class="dot"></span>${esc(t.none)}</span>`;
    return `<span class="pill ${SEV_CLASS[sev] || 'err'}"><span class="dot"></span>${esc(t[sev] || sev)}</span>`;
  }
  function section(id, title, body) {
    return `<section id="sec-${id}" class="sec"><h2>${esc(title)}</h2>${body}</section>`;
  }

  function summaryBlock(snap, t) {
    const s = snap.summary || {};
    const keys = ['passed', 'failed', 'error', 'flaky', 'blocked', 'skipped'];
    const cls = { passed: 'ok', failed: 'bad', error: 'err', flaky: 'flaky', blocked: 'blk', skipped: 'blk' };
    const pills = keys.map((k) => `<span class="pill ${cls[k]}"><span class="dot"></span>${esc(t[k])} <b>${Number(s[k] || 0)}</b></span>`).join(' ');
    const runs = (snap.runs || []).length;
    return `<div class="pills">${pills}</div><p class="muted">${esc(t.runs)}: ${runs}</p>`;
  }

  function coverageBlock(snap, t) {
    const rows = snap.coverage || [];
    if (!rows.length) return `<p class="muted">${esc(t.none_listed)}</p>`;
    const head = ['methodology', 'cases', 'passed', 'failed', 'flaky', 'error', 'blocked', 'skipped', 'not_run'];
    return `<table><thead><tr>${head.map((h) => `<th>${esc(t[h])}</th>`).join('')}</tr></thead><tbody>${
      rows.map((r) => `<tr><td>${esc(r.name || r.methodology)}</td>${head.slice(1).map((h) => `<td class="num">${Number(r[h] || 0)}</td>`).join('')}</tr>`).join('')
    }</tbody></table>`;
  }

  function findingsTable(list, t) {
    if (!list.length) return `<p class="muted">${esc(t.no_findings)}</p>`;
    return `<table><thead><tr><th>${esc(t.id)}</th><th>${esc(t.finding)}</th><th>${esc(t.severity)}</th><th>${esc(t.target)}</th><th>${esc(t.seen)}</th></tr></thead><tbody>${
      list.map((f) => `<tr><td>${ltr(f.case_id)}</td><td><a href="#f-${esc(f.id)}">${auto(f.title)}</a></td><td>${sevPill(f.severity, t)}</td><td>${ltr(f.target_id || '')}</td><td class="num">${esc(fill(t.times, { n: f.occurrences || 1 }))}</td></tr>`).join('')
    }</tbody></table>`;
  }

  function findingCard(f, t, lang, withPrompt, images) {
    const steps = (f.steps || []).length
      ? `<ol class="steps">${f.steps.map((s) => `<li>${auto(typeof s === 'string' ? s : JSON.stringify(s))}</li>`).join('')}</ol>`
      : `<p class="muted">${esc(t.none)}</p>`;
    const ev = (f.evidence || []);
    const shots = ev.map((e) => images[`${f.id}/${e.id}`]).filter(Boolean)
      .map((src) => `<img class="shot" src="${esc(src)}" alt="">`).join('');
    const evList = ev.length
      ? `<ul class="evidence">${ev.map((e) => `<li>${ltr(e.id)} · ${esc(e.kind)} · ${ltr(String(e.path).split('/').pop())}${e.purged_at ? ` · <span class="muted">${esc(fill(t.purged, { date: fmtDate(e.purged_at, lang) }))}</span>` : ''}</li>`).join('')}</ul>`
      : `<p class="muted">${esc(t.none)}</p>`;
    const d = f.decision;
    const decision = d ? esc(fill(t.verified_by, { actor: d.actor, at: fmtDate(d.at, lang) })) + (d.note ? ` — ${auto(d.note)}` : '') : esc(t.none);
    // With the switch off the prompt is not built at all, so it is in neither the HTML nor the PDF.
    const prompt = withPrompt && f.fix_prompt
      ? `<h4>${esc(t.fix_prompt)}</h4><pre dir="ltr" class="prompt">${esc(f.fix_prompt)}</pre>` : '';
    return `<article class="finding" id="f-${esc(f.id)}">
      <header><h3>${ltr(f.case_id)} ${auto(f.title)}</h3><div>${sevPill(f.severity, t)}${f.priority ? ` ${ltr(f.priority.toUpperCase())}` : ''}</div></header>
      <h4>${esc(t.steps)}</h4>${steps}
      <div class="ea"><div><h4>${esc(t.expected)}</h4><p>${auto(f.expected)}</p></div><div><h4>${esc(t.actual)}</h4><p>${auto(f.actual)}</p></div></div>
      <h4>${esc(t.evidence)}</h4>${shots}${evList}
      <h4>${esc(t.decision)}</h4><p>${decision}</p>
      ${prompt}
    </article>`;
  }

  function fixedBlock(list, t, lang) {
    return `<p class="muted">${esc(t.fixed_intro)}</p><table><thead><tr><th>${esc(t.id)}</th><th>${esc(t.finding)}</th><th>${esc(t.severity)}</th><th>${esc(t.build)}</th><th>${esc(t.date_fixed)}</th></tr></thead><tbody>${
      list.map((f) => `<tr><td>${ltr(f.case_id)}</td><td>${auto(f.title)}</td><td>${sevPill(f.severity, t)}</td><td>${ltr(f.build || '')}</td><td>${esc(fmtDate(f.fixed_at, lang))}</td></tr>`).join('')
    }</tbody></table>`;
  }

  function untestedBlock(snap, t) {
    const rows = snap.untested || [];
    if (!rows.length) return `<p class="muted">${esc(t.none_listed)}</p>`;
    return `<ul class="untested">${rows.map((u) => (u.part
      ? `<li>${esc(t.part)}: ${ltr(u.part)} · ${esc(t.reason_no_cases)}</li>`
      : `<li>${ltr(u.case_id)} ${auto(u.title)} · ${esc(t['reason_' + u.reason] || u.reason)}</li>`)).join('')}</ul>`;
  }

  function toHTML(content, opts = {}) {
    const lang = content?.language === 'he' ? 'he' : 'en';
    const t = STRINGS[lang];
    const snap = content?.snapshot;
    const sec = content?.sections || {};
    const images = opts.images || {};
    const p = snap?.project || {};
    const build = snap?.build?.version || snap?.runs?.[snap.runs.length - 1]?.build?.version || '';
    const approved = content?.status === 'approved';
    const meta = [
      [t.client, auto(p.client || '')], [t.product, auto(p.name || '')],
      [t.version, ltr('v' + (content?.version ?? ''))], [t.build, build ? ltr(build) : esc(t.none)],
      [t.date, fmtDate(content?.approved_at || content?.created_at, lang)],
      [t.prepared_by, ltr(content?.approved_by || content?.created_by || '', 'plain')],
    ].map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${v}</dd></div>`).join('');

    const head = `<header class="cover">
      <div class="brand">Reprova</div>
      <h1>${esc(t.title)}${p.name ? ` · ${auto(p.name)}` : ''}</h1>
      <p class="state ${approved ? 'ok' : 'draft'}">${esc(approved ? `${t.approved} · ${fmtDate(content.approved_at, lang)}` : t.draft)}</p>
      <dl class="meta">${meta}</dl>
      <p class="note">${esc(t.only_verified)}</p>
    </header>`;

    if (!snap) {
      return head + section('scope', t.scope, para(sec.scope, t)) + `<p class="muted">${esc(t.no_snapshot)}</p>`;
    }
    const list = snap.findings || [];
    const withPrompt = !!content.include_fix_prompts;
    return head
      + section('scope', t.scope, para(sec.scope, t))
      + section('exclusions', t.exclusions, para(sec.exclusions, t))
      + section('summary', t.summary, summaryBlock(snap, t))
      + section('coverage', t.coverage, coverageBlock(snap, t))
      + section('findings', t.findings, findingsTable(list, t) + list.map((f) => findingCard(f, t, lang, withPrompt, images)).join(''))
      + ((snap.fixed || []).length ? section('fixed', t.fixed, fixedBlock(snap.fixed, t, lang)) : '')
      + section('clusters', t.clusters, `<p class="muted">${esc(t.clusters_na)}</p>`)
      + section('risks', t.risks, para(sec.risks, t))
      + section('recommendations', t.recommendations, para(sec.recommendations, t))
      + section('untested', t.untested, untestedBlock(snap, t));
  }

  // Writes the report into the current page and sets its language and direction.
  function render(content, opts = {}) {
    const doc = opts.document || globalThis.document;
    const lang = content?.language === 'he' ? 'he' : 'en';
    doc.documentElement.lang = lang;
    doc.documentElement.dir = lang === 'he' ? 'rtl' : 'ltr';
    doc.title = `${STRINGS[lang].title}${content?.snapshot?.project?.name ? ' · ' + content.snapshot.project.name : ''} · v${content?.version ?? ''}`;
    const root = doc.getElementById('report');
    root.innerHTML = toHTML(content, opts);
    return root;
  }

  globalThis.ReprovaReport = { render, toHTML, STRINGS };
})();
