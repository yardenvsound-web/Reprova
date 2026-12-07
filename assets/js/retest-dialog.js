// F31 Retest dialog, shared by Findings and Test Plan & Run. Asks for the build, shows the
// target and environment of each finding, warns on the original build, and queues one
// retest run per project.
import { supabase, el, toast, t } from './ui.js';
import { retestRows, sameBuild, buildLabel } from './retest-logic.js';

let dialog = null;
let ctx = null;   // { findings, projects, runs, ownerId, onQueued }

function build() {
  dialog = el('dialog', { id: 'retest-dialog', 'aria-labelledby': 'rt-h' },
    el('form', { id: 'rt-form', novalidate: true },
      el('h2', { id: 'rt-h' }, t('rt.title')),
      el('p', { class: 'muted', id: 'rt-help', style: 'margin:0' }, t('rt.help')),
      el('div', { class: 'field' },
        el('label', { for: 'rt-build' }, t('rt.build')),
        el('input', { id: 'rt-build', type: 'text', required: true, autocomplete: 'off', placeholder: '1.4.1', 'aria-describedby': 'rt-warn' })),
      el('p', { class: 'hint-warn', id: 'rt-warn', hidden: true }),
      el('div', {}, el('div', { style: 'font-size:12px;font-weight:600;margin-bottom:6px' }, t('rt.list')),
        el('ul', { class: 'rt-list', id: 'rt-list' })),
      el('p', { class: 'form-error', id: 'rt-error', role: 'alert' }),
      el('div', { class: 'foot' },
        el('button', { class: 'btn btn-ghost btn-sm', type: 'button', id: 'rt-cancel' }, t('common.cancel')),
        el('button', { class: 'btn btn-primary btn-sm', type: 'submit', id: 'rt-ok' }, `↻ ${t('rt.queue')}`))));
  document.body.append(dialog);
  dialog.querySelector('#rt-cancel').addEventListener('click', () => dialog.close());
  dialog.querySelector('#rt-build').addEventListener('input', warn);
  dialog.querySelector('#rt-form').addEventListener('submit', submit);
}

function targetOf(f) {
  return (ctx.projects.get(f.project_id)?.targets || []).find((x) => x.id === f.target_id) || null;
}

function warn() {
  const same = sameBuild(ctx.findings, dialog.querySelector('#rt-build').value);
  const box = dialog.querySelector('#rt-warn');
  box.hidden = !same.length;
  box.textContent = same.length ? `⚠ ${t('rt.sameBuild', { ids: same.map((f) => f.test_case_id).join(', ') })}` : '';
}

async function submit(e) {
  e.preventDefault();
  const input = dialog.querySelector('#rt-build');
  const planVersion = Object.fromEntries([...ctx.projects.values()].map((p) => [p.id, p.test_plan?.version ?? null]));
  const { rows, error } = retestRows(ctx.findings, { build: input.value, ownerId: ctx.ownerId, runs: ctx.runs, planVersion });
  if (error) { dialog.querySelector('#rt-error').textContent = `⚠ ${t(`rt.err.${error}`)}`; input.focus(); return; }
  const ok = dialog.querySelector('#rt-ok');
  ok.disabled = true;
  try {
    const { data, error: dbErr } = await supabase.from('runs').insert(rows).select('id, project_id, kind, status, payload, build, retest_of, output, created_at, finished_at');
    if (dbErr) { dialog.querySelector('#rt-error').textContent = t('common.error', { msg: dbErr.message }); return; }
    dialog.close();
    toast(t(ctx.findings.length === 1 ? 'rt.queuedOne' : 'rt.queued', { n: ctx.findings.length }));
    await ctx.onQueued?.(data || []);
  } finally {
    ok.disabled = false;
  }
}

// findings: the findings to retest. projects: Map id -> {id, targets, test_plan}.
export function openRetest({ findings, projects, runs, ownerId, onQueued }) {
  if (!dialog) build();
  ctx = { findings, projects, runs, ownerId, onQueued };
  // the texts follow the current language
  dialog.querySelector('#rt-h').textContent = t('rt.title');
  dialog.querySelector('#rt-help').textContent = t('rt.help');
  dialog.querySelector('label[for="rt-build"]').textContent = t('rt.build');
  dialog.querySelector('#rt-cancel').textContent = t('common.cancel');
  dialog.querySelector('#rt-ok').textContent = `↻ ${t('rt.queue')}`;
  dialog.querySelector('#rt-list').previousSibling.textContent = t('rt.list');
  dialog.querySelector('#rt-error').textContent = '';
  dialog.querySelector('#rt-build').value = '';
  dialog.querySelector('#rt-list').replaceChildren(...findings.map((f) => {
    const tg = targetOf(f);
    const was = buildLabel(f.runs?.build);
    return el('li', {},
      el('span', { class: 'mono' }, f.test_case_id), ' ', el('bdi', {}, f.title),
      el('div', { class: 'muted mono', style: 'font-size:11.5px' },
        [tg ? `${tg.id} · ${tg.environment || '–'}` : f.target_id || '–', was ? `${t('rt.foundOn')} ${was}` : null].filter(Boolean).join('  ·  ')));
  }));
  warn();
  dialog.showModal();
  dialog.querySelector('#rt-build').focus();
}
