import { workflow, node, trigger, ifElse, newCredential, expr } from '@n8n/workflow-sdk';

// Reprova F30: one email when a test run or a retest closes.
// The runner (runner/reprova_runner/notify.py) posts counts only. The recipient is fixed below and is
// never read from the payload, so this webhook cannot be used to mail anyone else.
// After importing: pick "Reprova webhook secret" on the webhook, connect a Gmail credential,
// and replace RECIPIENT_PLACEHOLDER in "Send email" with the test address.

const BUILD_JS = `// Build the subject and an HTML body from the payload. Every value is escaped; nothing else is read.
const b = $input.first().json.body || {};
if (b.ping === true) return [{ json: { mode: 'ping' } }];

const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const line = (v, n) => String(v == null ? '' : v).replace(/[\\r\\n\\t]+/g, ' ').slice(0, n);
const num = (v) => { const n = Number(v); return Number.isFinite(n) && n >= 0 ? Math.floor(n) : 0; };
const KINDS = { test_run: 'Run', retest: 'Retest' };
const STATUSES = ['done', 'error', 'cancelled'];

const kind = KINDS[b.kind] ? b.kind : 'test_run';
const status = STATUSES.includes(b.status) ? b.status : 'done';
const project = line(b.project, 80) || 'Project';
const s = b.summary || {};
const f = b.findings || {};
const r = b.retest || {};

let subject = '[Reprova] ' + project + ' · ' + KINDS[kind] + ' ' + status;
if (status === 'done' && kind === 'retest') {
  subject += ' · ' + num(r.fixed) + ' fixed, ' + num(r.still_failing) + ' still failing'
    + (num(r.inconclusive) ? ', ' + num(r.inconclusive) + ' inconclusive' : '');
} else if (status === 'done') {
  subject += ' · ' + num(s.passed) + ' passed, ' + num(s.failed) + ' failed';
}

const row = (k, v) => '<tr><td style="padding:2px 12px 2px 0;color:#555">' + esc(k) + '</td><td><b>' + esc(v) + '</b></td></tr>';
const rows = [
  row('Project', project), row('Client', line(b.client, 80)), row('Kind', KINDS[kind]), row('Status', status),
  row('Build', line(b.build, 60) || '—'), row('Environment', line(b.environment, 80) || '—'),
  row('Started', line(b.started_at, 40)), row('Finished', line(b.finished_at, 40)),
];
const counts = [
  row('Passed', num(s.passed)), row('Failed', num(s.failed)), row('Error', num(s.error)),
  row('Flaky', num(s.flaky)), row('Skipped', num(s.skipped)), row('Blocked', num(s.blocked)),
];
if (kind === 'retest') {
  counts.push(row('Fixed', num(r.fixed)), row('Still failing', num(r.still_failing)), row('Inconclusive', num(r.inconclusive)));
} else {
  counts.push(row('New findings', num(f.new)), row('Pending', num(f.pending)), row('Needs manual triage', num(f.needs_manual_triage)));
}
// only http(s) links are shown
const link = /^https?:\\/\\/[^\\s"<>]+$/.test(String(b.link || '')) ? String(b.link).slice(0, 300) : '';
const html = '<div style="font-family:system-ui,Arial,sans-serif;font-size:14px">'
  + '<p>' + esc(subject) + '</p>'
  + '<table>' + rows.join('') + '</table><br><table>' + counts.join('') + '</table>'
  + (link ? '<p><a href="' + esc(link) + '">Open the run in Reprova</a></p>' : '')
  + '<p style="color:#888;font-size:12px">Counts only. Steps, results and evidence stay in Reprova.</p></div>';
return [{ json: { mode: 'email', subject, html } }];`;

const webhook = trigger({
  type: 'n8n-nodes-base.webhook',
  version: 2.2,
  config: {
    name: 'Webhook run-finished',
    parameters: {
      httpMethod: 'POST',
      path: 'reprova-run-finished',
      authentication: 'headerAuth',
      responseMode: 'responseNode',
      options: {},
    },
    credentials: { httpHeaderAuth: { id: '6L9pUDU3jm1iJwoH', name: 'Reprova webhook secret' } },
  },
});

const build = node({
  type: 'n8n-nodes-base.code',
  version: 2,
  config: { name: 'Build email', parameters: { mode: 'runOnceForAllItems', language: 'javaScript', jsCode: BUILD_JS } },
});

const isPing = ifElse({
  version: 2.2,
  config: {
    name: 'Ping?',
    parameters: {
      conditions: {
        options: { caseSensitive: true, leftValue: '', typeValidation: 'strict' },
        conditions: [{ leftValue: expr('{{ $json.mode }}'), operator: { type: 'string', operation: 'equals' }, rightValue: 'ping' }],
        combinator: 'and',
      },
    },
  },
});

const respondPing = node({
  type: 'n8n-nodes-base.respondToWebhook',
  version: 1.5,
  config: { name: 'Respond ping', parameters: { respondWith: 'json', responseBody: '{"ok": true, "stage": "run-finished", "received_ping": true}', options: {} } },
});

const send = node({
  type: 'n8n-nodes-base.gmail',
  version: 2.2,
  config: {
    name: 'Send email',
    parameters: {
      resource: 'message',
      operation: 'send',
      sendTo: 'RECIPIENT_PLACEHOLDER',
      subject: expr('{{ $json.subject }}'),
      emailType: 'html',
      message: expr('{{ $json.html }}'),
      options: { appendAttribution: false, senderName: 'Reprova' },
    },
    credentials: { gmailOAuth2: newCredential('Gmail') },
  },
});

const respondSent = node({
  type: 'n8n-nodes-base.respondToWebhook',
  version: 1.5,
  config: { name: 'Respond sent', parameters: { respondWith: 'json', responseBody: '{"ok": true, "sent": true}', options: {} } },
});

export default workflow('reprova-run-finished', 'Reprova · run-finished (F30)')
  .add(webhook)
  .to(build)
  .to(isPing.onTrue(respondPing).onFalse(send.to(respondSent)));
