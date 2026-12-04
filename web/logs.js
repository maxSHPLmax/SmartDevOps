// Logs page (S6, mock 09, D61 to D69): errors and warnings of the last 24 hours from the journal, grouped.
// Data comes from the root logs helper; every text is masked before it is stored. The full journal is never shown.
import { api } from './api.js';
import { refreshAll } from './apps.js';
import { h } from './dom.js';
import { columnsButton, dataTable } from './table.js';
import { folderTabs, viewButtons } from './tabs.js';
import { fresh, localTime, setLogsBadge } from './util.js';

let view = null;
let data = null;
let tab = 'messages';
let filter = 'all';
let search = '';
let selected = null;
let opened = false;          // phone: the detail replaces the list until "back"

const TABS = ['messages', 'services'];
const KIND = { own: 'your app', host: 'host', system: 'system', smartdevops: 'smartdevops' };

const short = (u) => (u || '').replace(/\.service$/, '');
// D72: a user service shows under its user manager, e.g. 'user@1000 · app-five-vnc'.
const name = (g) => (g.user_unit ? `${short(g.unit)} · ${short(g.user_unit)}` : short(g.unit));
const lvTag = (g) => h('span', { class: `lv ${g.level}`, text: g.level === 'err' ? 'error' : 'warning' });
const today = (iso) => iso && new Date(iso).toDateString() === new Date().toDateString();
const when = (iso) => (iso ? localTime(iso, !today(iso)) : '?');

function kpi(label, value, note, lvl = '', extra = null) {
  return h('div', { class: 'card' }, h('div', { class: 'k', text: label }),
    h('div', { class: `v ${lvl} ${extra && extra.classList.contains('spark') ? 'vrow' : ''}` }, String(value), extra),
    h('div', { class: 'note', text: note, title: note }));
}

function spark(values, cls, max = 16) {
  const top = Math.max(1, ...values);
  return h('span', { class: 'spark', 'aria-hidden': 'true' }, values.map((v) => {
    const i = h('i', { class: v ? cls : '' });
    i.style.height = `${v ? Math.max(3, Math.round((v / top) * max)) : 1}px`;
    return i;
  }));
}

function matches(g) {
  if (filter === 'err' && g.level !== 'err') return false;
  if (filter === 'warn' && g.level !== 'warn') return false;
  if (filter === 'own' && g.kind !== 'own') return false;
  if (filter === 'sys' && g.kind === 'own') return false;
  if (search) {
    const s = search.toLowerCase();
    return `${name(g)} ${g.app || ''} ${g.message}`.toLowerCase().includes(s);
  }
  return true;
}

// ---- Messages tab --------------------------------------------------------------------------

const MSG_COLUMNS = [
  { key: 'last', label: 'Last seen', width: 110, cls: 'mono', always: true, cell: (g) => when(g.last_seen) },
  { key: 'level', label: 'Level', width: 80, cell: lvTag },
  { key: 'unit', label: 'Service', width: 190, cell: (g) => (g.kind === 'own' ? h('b', { text: name(g) }) : name(g)) },
  { key: 'n', label: 'Times', width: 64, num: true, cell: (g) => h('b', { text: String(g.n24) }) },
  { key: 'message', label: 'Message', width: 560, cls: 'mono',
    cell: (g) => h('span', { title: g.message }, g.new ? h('span', { class: 'pill p-info lnew', text: 'new' }) : null, g.message) },
  { key: 'app', label: 'App', width: 120, hidden: true, cell: (g) => g.app },
  { key: 'n7', label: '7 days', width: 70, num: true, hidden: true, cell: (g) => String(g.n7) },
];

function bars(values, cls) {
  const top = Math.max(1, ...values);
  return h('div', { class: 'hbars', 'aria-label': 'per hour, last 24 hours' }, values.map((v) => {
    const i = h('i', { class: v ? cls : '' });
    i.style.height = `${v ? Math.max(8, Math.round((v / top) * 100)) : 3}%`;
    i.title = String(v);
    return i;
  }));
}

function command(g) {
  if (g.user_unit) return `journalctl _SYSTEMD_USER_UNIT=${g.user_unit} --since "-24h" -p warning`;
  return g.unit === 'kernel' ? 'journalctl -k --since "-24h" -p warning'
    : `journalctl -u ${g.unit} --since "-24h"${g.kind === 'own' ? '' : ' -p warning'}`;
}

function detail(g) {
  if (!g) return h('aside', { class: 'panel detail' }, h('p', { class: 'note', text: 'Select a message.' }));
  const kv = (k, v) => [h('dt', { text: k }), h('dd', {}, v === null || v === undefined || v === '' ? '—' : v)];
  return h('aside', { class: 'panel detail' },
    h('button', { class: 'btn back', type: 'button', 'data-act': 'back' }, '‹ Messages'),
    h('div', { class: 'ph' }, lvTag(g), h('h3', { text: name(g) }),
      h('span', { class: 'r' }, g.kind === 'own' ? h('a', { href: '#/apps', text: `app ${g.app || short(g.unit)}` }) : h('span', { class: 'dim', text: KIND[g.kind] || g.kind }))),
    h('dl', { class: 'kv' },
      kv('Times', h('span', {}, h('b', { text: String(g.n24) }), ` in 24 h · ${g.n7} in 7 d`)),
      kv('Last seen', g.last_seen ? localTime(g.last_seen, true) : null),
      kv('First seen', g.first_seen ? h('span', {}, localTime(g.first_seen, true), g.new ? h('span', { class: 'pill p-info lnew2', text: 'new' }) : null)
        : 'already there at the first logs reading'),
      kv('Why listed', h('span', { class: 'dim', text: g.why }))),
    h('div', { class: 'sec', text: 'Last 24 h, per hour' }),
    bars(g.hours24, g.level),
    h('div', { class: 'axis' }, h('span', { text: '24 h ago' }), h('span', { text: 'now' })),
    h('div', { class: 'sec', text: 'Latest occurrence (masked)' }),
    h('pre', { class: 'logtext', text: g.text || g.message }),
    g.recent && g.recent.length ? h('div', { class: 'sec', text: 'Recent times' }) : null,
    g.recent && g.recent.length ? h('div', { class: 'when' }, g.recent.map((t) => h('div', { class: 'mono', text: localTime(t, true) }))) : null,
    h('div', { class: 'sec', text: 'More on the Pi' }),
    h('div', { class: 'cmd' }, h('code', { text: command(g) }), h('button', { class: 'btn', type: 'button', 'data-act': 'copy', 'data-text': command(g) }, 'Copy')),
    h('p', { class: 'note', text: 'Read by the root logs helper with allow-listed journalctl calls. Values that look secret are masked before the text is stored; the board never shows the full journal.' }));
}

function messagesTab(snap) {
  const live = snap.groups.filter((g) => g.n24);
  const list = live.filter(matches);
  if (!selected || !list.some((g) => g.id === selected)) selected = (list[0] || {}).id || null;
  const helper = snap.helper || {};
  const errs = [...(helper.errors || [])];
  const limit = helper.limit || helper.truncated || [];
  const searchBox = h('input', { class: 'search', type: 'search', placeholder: 'Filter messages', value: search, 'aria-label': 'Filter messages' });
  searchBox.addEventListener('input', () => { search = searchBox.value; drawKeepFocus(); });
  return [
    h('div', { class: 'tbar' },
      h('span', { text: `Read ${helper.written_at ? localTime(helper.written_at) : '?'} · last 24 h · warning and above, plus error lines of your apps · masked before storing` }),
      h('span', { class: 'spacer' }), searchBox, columnsButton('logs-msg')),
    errs.length ? h('p', { class: 'pad warn', text: `Logs helper: ${errs.join('; ')}` }) : null,
    limit.length ? h('p', { class: 'pad warn', text: `Line limit reached for ${limit.join(', ')}: counts are a lower bound, older lines were not read.` }) : null,
    !helper.ok && snap.read ? h('p', { class: 'pad warn', text: 'The last logs reading failed; the groups shown are from the reading before.' }) : null,
    live.length ? h('div', { class: `split logs ${opened ? 'open' : ''}` },
      h('div', {},
        dataTable('logs-msg', { columns: MSG_COLUMNS, rows: list, rowKey: (g) => g.id, selected }),
        h('div', { class: 'cards-s' }, list.map((g) => h('div', { class: `mrow ${g.id === selected ? 'sel' : ''}`, 'data-act': 'select', 'data-key': g.id },
          h('div', { class: 'l1' }, lvTag(g), name(g), g.new ? h('span', { class: 'pill p-info', text: 'new' }) : null,
            h('span', { class: 'r dim mono', text: `${when(g.last_seen)} · ×${g.n24}` })),
          h('div', { class: 'l2 mono wrap', text: g.message })))),
        list.length ? null : h('p', { class: 'note pad', text: 'Nothing matches.' }),
        h('div', { class: 'tfoot' }, h('span', { text: 'Times = in the last 24 h. Numbers, addresses, ids and paths are ignored when grouping. A message not seen for 7 days is dropped; older counts stay on By service.' }))),
      detail(list.find((g) => g.id === selected)))
      : h('div', { class: 'pad' }, h('p', { class: 'note', text: snap.read ? 'No error or warning in the last 24 hours.' : 'No logs reading yet. The logs helper runs about hourly; press Refresh to start it.' })),
  ].filter(Boolean);
}

// ---- By service tab ------------------------------------------------------------------------

const count = (n, cls) => (n ? h('b', { class: cls, text: String(n) }) : h('span', { class: 'dim', text: '0' }));
const SVC_COLUMNS = [
  { key: 'unit', label: 'Service', width: 220, always: true, cell: (u) => h('b', { text: name(u) }) },
  { key: 'kind', label: 'Kind', width: 100, cell: (u) => KIND[u.kind] || u.kind },
  { key: 'e24', label: 'Errors 24 h', width: 90, num: true, cell: (u) => count(u.e24, 'bad') },
  { key: 'w24', label: 'Warnings 24 h', width: 100, num: true, cell: (u) => count(u.w24, 'warn') },
  { key: 'e7', label: 'Errors 7 d', width: 80, num: true, cell: (u) => String(u.e7) },
  { key: 'w7', label: 'Warnings 7 d', width: 90, num: true, hidden: true, cell: (u) => String(u.w7) },
  { key: 'hours', label: 'Last 24 h', width: 200,
    cell: (u) => (u.e24 || u.w24 ? spark(u.hours24, u.e24 ? 'err' : 'warn') : h('span', { class: 'dim', text: u.last_seen ? `last ${localTime(u.last_seen, true)}` : '' })) },
];

function servicesTab(snap) {
  const rows = snap.by_service;
  return [
    h('div', { class: 'tbar' }, h('span', { text: 'Per service · last 24 h and 7 days · hourly bars' }), h('span', { class: 'spacer' }), columnsButton('logs-svc')),
    rows.length ? h('div', { class: 'pad' },
      dataTable('logs-svc', { columns: SVC_COLUMNS, rows }),
      h('div', { class: 'cards-s' }, rows.map((u) => h('div', { class: 'mrow' },
        h('div', { class: 'l1' }, name(u), h('span', { class: 'r dim', text: KIND[u.kind] || u.kind })),
        h('div', { class: 'l2', text: `${u.e24} errors · ${u.w24} warnings in 24 h · ${u.e7} errors in 7 d` })))),
      h('div', { class: 'tfoot' }, h('span', { text: 'Services with nothing at warning or above in 7 days are not listed.' })))
      : h('div', { class: 'pad' }, h('p', { class: 'note', text: 'No service logged an error or warning in 7 days.' })),
  ];
}

// ---- page ----------------------------------------------------------------------------------

function draw() {
  if (!view) return;
  view.replaceChildren();
  if (!data || !data.snapshot) {
    view.append(h('div', { class: 'card empty' }, h('h2', { text: 'No data yet' }),
      h('p', { class: 'muted', text: 'The journal is read about hourly by the logs helper. Press Refresh to read now.' })));
    return;
  }
  const snap = data.snapshot;
  const c = data.counts;
  setLogsBadge(c.error_groups);
  const sysErr = snap.groups.filter((g) => g.n24 && g.level === 'err' && g.kind !== 'own');
  const least = (c.limit || []).length ? 'at least · ' : '';
  const perDay = c.errors_per_day || [];
  const mean = perDay.length ? Math.round(perDay.slice(0, 6).reduce((a, b) => a + b, 0) / 6) : 0;
  view.append(...[
    h('section', { class: 'kpis' },
      kpi('Errors 24 h', c.errors, `${least}${c.error_groups} kind${c.error_groups === 1 ? '' : 's'} · ${c.error_units} service${c.error_units === 1 ? '' : 's'}`, c.errors ? 'bad' : ''),
      kpi('Warnings 24 h', c.warnings, `${least}${c.warning_groups} kind${c.warning_groups === 1 ? '' : 's'} · ${c.warning_units} service${c.warning_units === 1 ? '' : 's'}`, c.warnings ? 'warn' : ''),
      kpi('Your apps', c.own_apps_with_errors.length, c.own_apps_with_errors.join(', ') || 'no errors', '',
        h('span', { class: 'of', text: ` of ${c.own_apps} with errors` })),
      kpi('System', c.system_errors, sysErr.length ? `${name(sysErr[0])}: ${sysErr[0].message}` : 'no system errors', c.system_errors ? 'bad' : ''),
      kpi('Errors per day, 7 d', perDay.length ? perDay[perDay.length - 1] : 0, `last 24 h · mean before ${mean}`, '', spark(perDay, 'err', 20))),
    tab === 'messages' ? viewButtons([
      { key: 'all', label: 'All', count: c.groups },
      { key: 'err', label: 'Errors', count: c.error_groups },
      { key: 'warn', label: 'Warnings', count: c.warning_groups },
      { key: 'own', label: 'Your apps', count: c.own },
      { key: 'sys', label: 'System', count: c.system },
    ], filter) : null,
    folderTabs([
      { key: 'messages', label: 'Messages', count: c.groups, warn: c.error_groups > 0, href: '#/logs' },
      { key: 'services', label: 'By service', count: c.services, href: '#/logs/services' },
    ], tab),
    h('div', { class: 'tabbody', role: 'tabpanel' }, ...(tab === 'services' ? servicesTab(snap) : messagesTab(snap))),
  ].filter(Boolean));
}

function drawKeepFocus() {
  const at = document.activeElement && document.activeElement.classList.contains('search') ? document.activeElement.selectionStart : null;
  draw();
  if (at !== null) {
    const box = view && view.querySelector('.search');
    if (box) { box.focus(); box.setSelectionRange(at, at); }
  }
}

async function load() {
  try { data = await api.get('/api/logs'); fresh(data, 2 * 3600, 6 * 3600); draw(); } catch (e) {
    if (view) view.replaceChildren(h('div', { class: 'card empty' }, h('h2', { text: 'Could not load' }), h('p', { class: 'muted', text: e.message })));
  }
}

export const logs = {
  title: 'Logs',
  subtitle: 'errors and warnings from the journal, last 24 hours, repeated messages grouped',
  async render(v, sub) {
    view = v;
    tab = TABS.includes(sub) ? sub : 'messages';
    opened = false;
    document.getElementById('refresh').hidden = false;
    await load();
  },
  route(sub) {
    tab = TABS.includes(sub) ? sub : 'messages';
    opened = false;
    draw();
  },
  refresh() { return refreshAll(() => (view ? load() : null)); },
  actions: {
    view(el) { filter = el.dataset.view; opened = false; draw(); },
    select(el) { selected = el.dataset.key; opened = true; draw(); },
    back() { opened = false; draw(); },
    copy(el) {
      const text = el.dataset.text || '';
      if (navigator.clipboard) navigator.clipboard.writeText(text).then(() => { el.textContent = 'Copied'; }).catch(() => {});
    },
  },
  leave() {
    view = null;
    for (const id of ['host', 'fresh', 'refresh']) document.getElementById(id).hidden = true;
  },
};
