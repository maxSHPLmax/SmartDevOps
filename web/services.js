// Services page (S2, look of mock 03 / UI-1): view buttons, folder tabs Services, Timers and cron, Ports.
import { api } from './api.js';
import { h } from './dom.js';
import { markBlock, marksCard, pageMarks } from './guide.js';
import { columnsButton, dataTable } from './table.js';
import { folderTabs, viewButtons } from './tabs.js';
import { ago, bytes, fresh, localTime, since, until } from './util.js';

let view = null;
let data = null;
let tab = 'list';
let filter = 'all';
let query = '';
let selected = null;

const TABS = ['list', 'timers', 'ports'];
const SCOPE = {
  localhost: { cls: 't-loc', name: 'localhost', label: (p) => `${p.address || '127.0.0.1'}:${p.port}` },
  tailnet: { cls: 't-tail', name: 'tailnet', label: (p) => (p.proto === 'https' ? `tailnet :${p.port}` : `${p.address}:${p.port}`) },
  public: { cls: 't-pub', name: 'public', label: (p) => `funnel :${p.port}` },
  all: { cls: 't-lan', name: 'every interface', label: (p) => `*:${p.port}${p.proto === 'udp' ? '/udp' : ''}` },
  lan: { cls: 't-lan', name: 'LAN', label: (p) => `${p.address}:${p.port}` },
};

const isProblem = (u) => u.active === 'failed' || u.restarts_24h > 0;
const dotClass = (u) => (u.active === 'failed' ? 'bad' : u.restarts_24h > 0 ? 'warn' : u.active === 'active' ? 'ok' : 'mute');

function portTags(list) {
  if (!list || !list.length) return null;
  return h('span', {}, list.map((p) => {
    const s = SCOPE[p.scope] || SCOPE.lan;
    return h('span', { class: `tag ${s.cls}`, text: s.label(p) });
  }));
}

function stateCell(u) {
  return h('span', { class: 'st' }, h('span', { class: `s ${dotClass(u)}` }), u.active === 'active' ? (u.sub || 'running') : (u.sub || u.active || 'unknown'));
}

function matches(u) {
  if (query && !u.name.toLowerCase().includes(query) && !(u.description || '').toLowerCase().includes(query)) return false;
  if (filter === 'problem') return isProblem(u);
  if (filter === 'yours') return u.own;
  if (filter === 'system') return !u.own;
  return true;
}

function kpi(label, value, note, level = '') {
  return h('div', { class: 'card' }, h('div', { class: 'k', text: label }),
    h('div', { class: `v ${level}`, text: String(value) }), h('div', { class: 'note', text: note, title: note }));
}

// ---- Services tab --------------------------------------------------------------------------

const SERVICE_COLUMNS = [
  { key: 'name', label: 'Service', width: 200, always: true,
    cell: (u) => h('span', {}, h('b', { text: u.name }), u.own ? h('span', { class: 'pill p-info', text: 'yours' }) : null) },
  { key: 'desc', label: 'Description', width: 220, cls: 'dim', cell: (u) => u.description },
  { key: 'state', label: 'State', width: 100, cell: stateCell },
  { key: 'since', label: 'Since', width: 100, num: true, cls: 'mono', cell: (u) => (u.since ? since(u.since) : null) },
  { key: 'restarts', label: 'Restarts 24 h', width: 90, num: true,
    cell: (u) => (u.restarts_24h ? h('span', { class: 'pill p-warn', text: String(u.restarts_24h) }) : '0') },
  { key: 'mem', label: 'Memory', width: 90, num: true, hidden: true, cls: 'mono', cell: (u) => (u.memory === null || u.memory === undefined ? null : bytes(u.memory)) },
  { key: 'user', label: 'Runs as', width: 110, hidden: true, cls: 'mono', cell: (u) => u.user },
  { key: 'listens', label: 'Listens on', width: 260, cell: (u) => portTags(u.listens) },
];

function cards(list) {
  return h('div', { class: 'cards-s' }, list.map((u) => h('div', { class: `mrow ${u.unit === selected ? 'sel' : ''}`, 'data-act': 'select', 'data-key': u.unit },
    h('div', { class: 'l1' }, h('span', { class: `s ${dotClass(u)}` }), u.name,
      h('span', { class: 'r' }, u.active === 'failed' ? h('span', { class: 'pill p-bad', text: 'failed' })
        : u.restarts_24h ? h('span', { class: 'pill p-warn', text: `${u.restarts_24h} restarts` })
          : h('span', { class: 'muted', text: since(u.since) }))),
    h('div', { class: 'l2', text: [u.description, u.own ? 'yours' : 'system'].filter(Boolean).join(' · ') }),
    portTags(u.listens))));
}

function detail(u) {
  if (!u) return h('aside', { class: 'panel detail' }, h('p', { class: 'note', text: 'Select a service.' }));
  const kv = (k, v) => [h('dt', { text: k }), h('dd', {}, v === null || v === undefined || v === '' ? '—' : v)];
  return h('aside', { class: 'panel detail' },
    h('div', { class: 'ph' }, h('span', { class: `s ${dotClass(u)}` }), h('h3', { text: u.name }),
      h('span', { class: 'r' }, h('span', { class: `pill ${u.own ? 'p-info' : 'p-mute'}`, text: u.own ? 'yours' : 'system' }))),
    markBlock(u.marks),
    h('dl', { class: 'kv' },
      kv('Description', u.description),
      kv('State', `${u.active || 'unknown'}${u.sub ? ` (${u.sub})` : ''}${u.since ? ` since ${localTime(u.since, true)}` : ''}`),
      kv('Runs as', h('span', { class: 'mono', text: u.user })),
      kv('Restart policy', u.restart_policy),
      kv('Restarts', `${u.restarts_24h || 0} in 24 h · ${u.restarts ?? '—'} since start`),
      kv('Last exit', u.exited_at ? `${localTime(u.exited_at, true)} · status ${u.exit_status ?? '?'} · ${u.result || ''}` : null),
      kv('Memory', u.memory === null || u.memory === undefined ? null : `${bytes(u.memory)}${u.memory_peak ? ` (peak ${bytes(u.memory_peak)})` : ''}`),
      kv('Listens on', portTags(u.listens)),
      kv('Unit file', u.unit_file ? h('span', { class: 'mono wrap', text: u.unit_file }) : null),
      kv('Enabled', u.enabled)),
    h('p', { class: 'note', text: 'History of starts and stops arrives with Logs (S6). Settings that may hold secrets (environment, command line) are never read.' }));
}

function readLine() {
  return h('span', { text: `Read ${data.taken_at ? localTime(data.taken_at) : '?'} · read-only, nothing here changes the Pi.` });
}

function searchBox() {
  return h('input', { class: 'search', id: 'svc-q', placeholder: 'Filter by name', 'aria-label': 'Filter by name', value: query });
}

function listTab(snap) {
  const list = snap.units.filter(matches)
    .sort((a, b) => (b.own - a.own) || (isProblem(b) - isProblem(a)) || a.name.localeCompare(b.name));
  if (!selected || !snap.units.some((u) => u.unit === selected)) selected = (list.find(isProblem) || list[0] || {}).unit;
  return [
    h('div', { class: 'tbar' }, readLine(), h('span', { class: 'spacer' }), searchBox(),
      h('button', { class: 'btn', type: 'button', 'data-act': 'refresh' }, 'Refresh'), columnsButton('services')),
    pageMarks(data),
    h('div', { class: 'split' },
      h('div', {},
        dataTable('services', { columns: SERVICE_COLUMNS, rows: list, rowKey: (u) => u.unit, selected }),
        cards(list),
        list.length ? null : h('p', { class: 'note', text: 'No service matches.' }),
        h('div', { class: 'tfoot' }, h('span', { text: `Showing ${list.length} of ${snap.units.length}` }),
          h('span', { class: 'hide-s', text: '· drag a column edge to resize, drag a header to move it' }), h('span', { class: 'spacer' }),
          ['localhost', 'tailnet', 'all', 'public'].map((k) => h('span', { class: `tag ${SCOPE[k].cls}`, text: SCOPE[k].name })))),
      detail(snap.units.find((u) => u.unit === selected))),
  ];
}

// ---- Timers tab ----------------------------------------------------------------------------

const TIMER_COLUMNS = [
  { key: 'timer', label: 'Timer', width: 220, always: true, cell: (t) => h('b', { text: t.timer.replace(/\.timer$/, '') }) },
  { key: 'result', label: 'Last result', width: 120,
    cell: (t) => (t.ok ? h('span', { class: 'st' }, h('span', { class: 's ok' }), t.last_at ? (t.result || 'success') : 'not run yet')
      : h('span', { class: 'pill p-bad', text: t.result || 'failed' })) },
  { key: 'last', label: 'Last run', width: 150, cls: 'mono', cell: (t) => (t.last_at ? localTime(t.last_at, true) : null) },
  { key: 'next', label: 'Next run', width: 150, cls: 'mono', cell: (t) => (t.next_at ? `${localTime(t.next_at, true)} (${until(t.next_at)})` : null) },
  { key: 'service', label: 'Service', width: 220, cls: 'dim', cell: (t) => t.service },
];

function timersTab(snap) {
  const cron = Object.values(snap.cron || {}).reduce((a, b) => a + b, 0);
  const rows = [...snap.timers].sort((a, b) => (a.ok - b.ok) || (a.next_at || '~').localeCompare(b.next_at || '~'));
  return [
    h('div', { class: 'tbar' }, h('span', { text: `${snap.timers.length} timers · ${cron} cron lines (counted, never read). Runs and errors appear on Logs (S6).` }),
      h('span', { class: 'spacer' }), columnsButton('timers')),
    h('div', { class: 'pad' }, dataTable('timers', { columns: TIMER_COLUMNS, rows }),
      h('div', { class: 'cards-s' }, rows.map((t) => h('div', { class: 'mrow' },
        h('div', { class: 'l1' }, h('span', { class: `s ${t.ok ? 'ok' : 'bad'}` }), t.timer.replace(/\.timer$/, ''),
          h('span', { class: 'r' }, t.ok ? h('span', { class: 'muted', text: t.next_at ? until(t.next_at) : '' }) : h('span', { class: 'pill p-bad', text: 'failed' }))),
        h('div', { class: 'l2', text: t.last_at ? `last ${localTime(t.last_at, true)}` : 'not run yet' })))),
      marksCard('What the marks mean', rows, (t) => t.timer.replace(/\.timer$/, ''))),
  ];
}

// ---- Ports tab -----------------------------------------------------------------------------

function portRows(snap) {
  const rows = [];
  for (const u of snap.units) {
    const published = u.listens.filter((p) => p.proto === 'https');
    for (const p of u.listens) {
      if (p.proto === 'https') continue;
      rows.push({ ...p, service: u.name, published: p.scope === 'localhost' ? published : [] });
    }
  }
  const rank = { public: 0, all: 1, lan: 2, tailnet: 3, localhost: 4 };
  return rows.sort((a, b) => (rank[a.scope] ?? 5) - (rank[b.scope] ?? 5) || a.port - b.port);
}

const PORT_COLUMNS = [
  { key: 'scope', label: 'Scope', width: 130, always: true, cell: (p) => h('span', { class: `tag ${(SCOPE[p.scope] || SCOPE.lan).cls}`, text: (SCOPE[p.scope] || SCOPE.lan).name }) },
  { key: 'port', label: 'Port', width: 80, num: true, cls: 'mono', cell: (p) => `${p.port}${p.proto === 'udp' ? '/udp' : ''}` },
  { key: 'address', label: 'Address', width: 200, cls: 'mono', cell: (p) => p.address || null },
  { key: 'service', label: 'Service', width: 180, cell: (p) => h('b', { text: p.service }) },
  { key: 'published', label: 'Published as', width: 200, cell: (p) => portTags(p.published) },
];

function portsTab(snap) {
  const ports = snap.ports || {};
  const rows = portRows(snap);
  return [
    h('div', { class: 'tbar' }, h('span', {
      text: ports.ok ? `From the ports helper, ${ago(ports.age_s)}. Ports of a known service only.` : 'Ports unknown: the ports helper has not written its file yet.',
    }), h('span', { class: 'spacer' }), columnsButton('ports')),
    h('div', { class: 'pad' }, dataTable('ports', { columns: PORT_COLUMNS, rows }),
      h('div', { class: 'cards-s' }, rows.map((p) => h('div', { class: 'mrow' },
        h('div', { class: 'l1' }, h('span', { class: 'mono', text: `${p.port}${p.proto === 'udp' ? '/udp' : ''}` }), p.service,
          h('span', { class: 'r' }, h('span', { class: `tag ${(SCOPE[p.scope] || SCOPE.lan).cls}`, text: (SCOPE[p.scope] || SCOPE.lan).name }))),
        h('div', { class: 'l2', text: p.address || '' }), portTags(p.published))))),
  ];
}

// ---- page ----------------------------------------------------------------------------------

function draw() {
  if (!view) return;
  view.replaceChildren();
  if (!data || !data.snapshot) {
    view.append(h('div', { class: 'card empty' }, h('h2', { text: 'No data yet' }),
      h('p', { class: 'muted', text: 'Services are collected about hourly. Press Refresh to collect now.' })));
    return;
  }
  const snap = data.snapshot;
  const c = data.counts;
  const failed = snap.units.filter((u) => u.active === 'failed').map((u) => u.name);
  const restarted = snap.units.filter((u) => u.restarts_24h).map((u) => u.name);
  const failedTimers = snap.timers.filter((t) => !t.ok).length;
  const nextTimer = snap.timers.filter((t) => t.next_at).sort((a, b) => a.next_at.localeCompare(b.next_at))[0];
  const running = (own) => snap.units.filter((u) => u.own === own && u.active === 'active').length;
  const problems = snap.units.filter(isProblem).length;
  const portCount = portRows(snap).length;

  view.append(...[
    h('section', { class: 'kpis' },
      kpi('Running', c.running, `${running(true)} yours · ${running(false)} system`),
      kpi('Failed', c.failed, failed.slice(0, 2).join(', ') || 'none', c.failed ? 'bad' : ''),
      kpi('Restarts 24 h', c.restarts_24h, restarted.slice(0, 2).join(', ') || 'none', c.restarts_24h ? 'warn' : ''),
      kpi('Timers', c.timers, nextTimer ? `next: ${nextTimer.timer.replace('.timer', '')} ${until(nextTimer.next_at)}` : ''),
      kpi('Listen on LAN', c.lan, 'services open to every interface or the LAN')),
    tab === 'list' ? viewButtons([
      { key: 'all', label: 'All services', count: snap.units.length },
      { key: 'problem', label: 'Problems', count: problems },
      { key: 'yours', label: 'Yours', count: c.own },
      { key: 'system', label: 'System', count: snap.units.length - c.own },
    ], filter) : null,
    folderTabs([
      { key: 'list', label: 'Services', count: problems || snap.units.length, warn: problems > 0, href: '#/services' },
      { key: 'timers', label: 'Timers and cron', count: failedTimers || snap.timers.length, warn: failedTimers > 0, href: '#/services/timers' },
      { key: 'ports', label: 'Ports', count: portCount, href: '#/services/ports' },
    ], tab),
    h('div', { class: 'tabbody', role: 'tabpanel' }, ...(tab === 'timers' ? timersTab(snap) : tab === 'ports' ? portsTab(snap) : listTab(snap))),
  ].filter(Boolean));
  const q = document.getElementById('svc-q');
  if (q) {
    q.addEventListener('input', (e) => {
      query = e.target.value.toLowerCase();
      const pos = e.target.selectionStart;
      draw();
      const n = document.getElementById('svc-q');
      n.focus();
      n.setSelectionRange(pos, pos);
    });
  }
}

async function load() {
  try { data = await api.get('/api/services'); fresh(data, 2 * 3600, 6 * 3600); draw(); } catch (e) {
    if (view) view.replaceChildren(h('div', { class: 'card empty' }, h('h2', { text: 'Could not load' }), h('p', { class: 'muted', text: e.message })));
  }
}

export const services = {
  title: 'Services',
  redraw() { draw(); },
  subtitle: 'systemd services, timers and the ports they listen on',
  async render(v, sub) {
    view = v;
    tab = TABS.includes(sub) ? sub : 'list';
    document.getElementById('refresh').hidden = false;
    await load();
  },
  route(sub) {
    tab = TABS.includes(sub) ? sub : 'list';
    draw();
  },
  async refresh() {
    const b = document.getElementById('refresh');
    b.disabled = true;
    try { await api.post('/api/refresh', {}); } catch { /* shown by load */ }
    await load();
    b.disabled = false;
  },
  actions: {
    view(el) { filter = el.dataset.view; draw(); },
    select(el) { selected = el.dataset.key; draw(); },
  },
  leave() {
    view = null;
    for (const id of ['host', 'fresh', 'refresh']) document.getElementById(id).hidden = true;
  },
};
