// Services page (S2, mock 02): systemd services, restarts, memory, ports, timers.
import { api } from './api.js';
import { h } from './dom.js';
import { ago, bytes, fresh, localTime, since, until } from './util.js';

let view = null;
let data = null;
let filter = 'all';
let query = '';
let selected = null;

const SCOPE = {
  localhost: { cls: 'port', label: (p) => `${p.address || '127.0.0.1'}:${p.port}` },
  tailnet: { cls: 'port tail', label: (p) => (p.proto === 'https' ? `tailnet :${p.port}` : `${p.address}:${p.port}`) },
  public: { cls: 'port pub', label: (p) => `funnel :${p.port}` },
  all: { cls: 'port lan', label: (p) => `*:${p.port}${p.proto === 'udp' ? '/udp' : ''}` },
  lan: { cls: 'port lan', label: (p) => `${p.address}:${p.port}` },
};

function portChips(list) {
  if (!list || !list.length) return h('span', { class: 'later', text: '—' });
  return h('div', { class: 'ports' }, list.map((p) => {
    const s = SCOPE[p.scope] || SCOPE.lan;
    return h('span', { class: s.cls, text: s.label(p) });
  }));
}

const isProblem = (u) => u.active === 'failed' || u.restarts_24h > 0;
const dotClass = (u) => (u.active === 'failed' ? 'bad' : u.restarts_24h > 0 ? 'warn' : u.active === 'active' ? 'ok' : 'mute');

function statePill(u) {
  if (u.active === 'failed') return h('span', { class: 'pill p-bad', text: 'failed' });
  if (u.active !== 'active') return h('span', { class: 'pill p-mute', text: u.sub || u.active || '?' });
  return h('span', { class: 'pill p-ok', text: u.sub || 'running' });
}

function matches(u) {
  if (query && !u.name.toLowerCase().includes(query) && !(u.description || '').toLowerCase().includes(query)) return false;
  if (filter === 'problem') return isProblem(u);
  if (filter === 'yours') return u.own;
  if (filter === 'system') return !u.own;
  if (filter === 'lan') return u.listens.some((p) => p.scope === 'all' || p.scope === 'lan');
  return true;
}

function countCard(label, value, note, level = '') {
  return h('div', { class: 'card' }, h('div', { class: 'k', text: label }),
    h('div', { class: `v ${level}`, text: String(value) }), h('div', { class: 'note', text: note }));
}

function restartsCell(u) {
  if (u.restarts_24h) return h('span', { class: 'pill p-warn', text: String(u.restarts_24h) });
  return h('span', { class: 'later', text: '0' });
}

function table(list) {
  const mem = list.some((u) => u.memory !== null && u.memory !== undefined);   // the Pi may not account memory per unit
  const body = h('tbody', {}, list.map((u) => h('tr', { 'data-act': 'select', 'data-unit': u.unit, class: u.unit === selected ? 'sel' : '' },
    h('td', {}, h('span', { class: `s ${dotClass(u)}` })),
    h('td', {}, h('div', { class: 'nm', text: u.name }), h('div', { class: 'desc', text: `${u.description}${u.own ? '' : ' · system'}` })),
    h('td', {}, statePill(u)),
    h('td', { class: 'mono', text: since(u.since) }),
    h('td', {}, restartsCell(u)),
    mem ? h('td', { class: 'mono', text: u.memory === null ? '—' : bytes(u.memory) }) : null,
    h('td', {}, portChips(u.listens)))));
  return h('div', { class: 'table-wrap' }, h('table', { class: 'svc' },
    h('thead', {}, h('tr', {}, ['', 'Service', 'State', 'Since', 'Restarts 24 h', mem ? 'Memory' : null, 'Listens on'].filter((t) => t !== null).map((t) => h('th', { text: t })))),
    body));
}

function cards(list) {
  return h('div', { class: 'cards-s' }, list.map((u) => h('div', { class: 'svc-card', 'data-act': 'select', 'data-unit': u.unit },
    h('div', { class: 'top2' }, h('span', { class: `s ${dotClass(u)}` }), h('b', { text: u.name }),
      h('span', { class: 'r' }, u.restarts_24h ? h('span', { class: 'pill p-warn', text: `${u.restarts_24h} restarts` }) : statePill(u))),
    h('div', { class: 'sub2', text: [u.description, u.since ? `since ${since(u.since)}` : '', u.memory ? bytes(u.memory) : ''].filter(Boolean).join(' · ') }),
    portChips(u.listens))));
}

function detail(u) {
  if (!u) return h('aside', { class: 'card detail' }, h('p', { class: 'muted', text: 'Select a service.' }));
  const kv = (k, v) => [h('dt', { text: k }), h('dd', {}, v)];
  return h('aside', { class: 'card detail' },
    h('div', { class: 'area-h' }, h('span', { class: `s ${dotClass(u)}` }), h('h3', { text: u.name }),
      h('span', { class: `pill ${u.own ? 'p-info' : 'p-mute'} r`, text: u.own ? 'yours' : 'system' })),
    h('div', { class: 'note', text: u.description }),
    h('dl', { class: 'kv' },
      kv('State', `${u.active || 'unknown'}${u.sub ? ` (${u.sub})` : ''}${u.since ? ` since ${localTime(u.since, true)}` : ''}`),
      kv('Runs as', h('span', { class: 'mono', text: u.user })),
      kv('Restart policy', u.restart_policy || '—'),
      kv('Restarts', `${u.restarts_24h || 0} in 24 h · ${u.restarts ?? '—'} since start`),
      kv('Last exit', u.exited_at ? `${localTime(u.exited_at, true)} · status ${u.exit_status ?? '?'} · ${u.result || ''}` : '—'),
      kv('Memory', u.memory === null ? '—' : `${bytes(u.memory)}${u.memory_peak ? ` (peak ${bytes(u.memory_peak)})` : ''}`),
      kv('Listens on', portChips(u.listens)),
      kv('Unit file', h('span', { class: 'mono wrap', text: u.unit_file || '—' })),
      kv('Enabled', u.enabled || '—')),
    h('p', { class: 'note', text: 'History of starts and stops arrives with Logs (S6). Settings that may hold secrets (environment, command line) are never read.' }));
}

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
  const nextTimer = snap.timers.filter((t) => t.next_at).sort((a, b) => a.next_at.localeCompare(b.next_at))[0];
  const list = snap.units.filter(matches)
    .sort((a, b) => (b.own - a.own) || (isProblem(b) - isProblem(a)) || a.name.localeCompare(b.name));
  if (!selected || !snap.units.some((u) => u.unit === selected)) selected = (list.find(isProblem) || list[0] || {}).unit;
  const cron = Object.values(snap.cron || {}).reduce((a, b) => a + b, 0);
  const ports = snap.ports || {};

  const chip = (key, label, n) => h('button', { class: `chip ${filter === key ? 'on' : ''}`, 'data-act': 'filter', 'data-filter': key },
    label, h('b', { text: String(n) }));
  const search = h('input', { class: 'search', placeholder: 'Filter by name', 'aria-label': 'Filter by name', value: query, id: 'svc-q' });

  view.append(
    h('section', { class: 'counts2' },
      countCard('Running', c.running, `${snap.units.filter((u) => u.own && u.active === 'active').length} yours · ${snap.units.filter((u) => !u.own && u.active === 'active').length} system`),
      countCard('Failed', c.failed, failed.slice(0, 2).join(', ') || 'none', c.failed ? 'bad' : ''),
      countCard('Restarts 24 h', c.restarts_24h, restarted.slice(0, 2).join(', ') || 'none', c.restarts_24h ? 'warn' : ''),
      countCard('Timers', c.timers, nextTimer ? `next: ${nextTimer.timer.replace('.timer', '')} ${until(nextTimer.next_at)}` : '')),
    h('div', { class: 'toolbar' },
      chip('all', 'All', snap.units.length), chip('problem', 'Problems', snap.units.filter(isProblem).length),
      chip('yours', 'Yours', c.own), chip('system', 'System', snap.units.length - c.own), chip('lan', 'Listens on LAN', c.lan),
      search),
    h('div', { class: 'split' },
      h('div', { class: 'card' }, table(list), cards(list),
        list.length ? null : h('p', { class: 'muted', text: 'No service matches.' }),
        h('div', { class: 'legend' },
          h('span', { class: 'port', text: 'localhost' }), h('span', { class: 'port tail', text: 'tailnet' }),
          h('span', { class: 'port lan', text: 'every interface (LAN)' }), h('span', { class: 'port pub', text: 'public (funnel)' })),
        h('p', { class: 'note', text: ports.ok ? `Ports from the helper, ${ago(ports.age_s)}.` : 'Ports unknown: the ports helper has not written its file yet.' })),
      detail(snap.units.find((u) => u.unit === selected))),
    h('section', { class: 'card timers' },
      h('div', { class: 'area-h' }, h('h2', { text: 'Timers and scheduled jobs' }),
        h('span', { class: 'pill p-mute', text: `${snap.timers.length} timers · ${cron} cron lines` })),
      h('div', { class: 'rows' }, snap.timers.map((t) => h('div', { class: 'row' },
        h('span', { class: `s ${t.ok ? 'ok' : 'bad'}` }), h('span', { class: 'nm', text: t.timer }),
        h('span', { class: 'r' },
          h('span', { class: 'meta hide-s', text: t.last_at ? `last ${localTime(t.last_at, true)}` : 'never ran' }),
          h('span', { class: `pill ${t.ok ? 'p-mute' : 'p-bad'}`, text: t.ok ? (t.next_at ? `next ${localTime(t.next_at, true)}` : 'no next run') : 'last run failed' }))))),
      h('p', { class: 'note', text: 'Cron lines are counted only, never read. Their runs and errors appear on Logs (S6).' })),
  );
  const q = document.getElementById('svc-q');
  q.addEventListener('input', (e) => { query = e.target.value.toLowerCase(); const pos = e.target.selectionStart; draw(); const n = document.getElementById('svc-q'); n.focus(); n.setSelectionRange(pos, pos); });
}

async function load() {
  try { data = await api.get('/api/services'); fresh(data, 2 * 3600, 6 * 3600); draw(); } catch (e) {
    if (view) view.replaceChildren(h('div', { class: 'card empty' }, h('h2', { text: 'Could not load' }), h('p', { class: 'muted', text: e.message })));
  }
}

export const services = {
  title: 'Services',
  async render(v) {
    view = v;
    document.getElementById('refresh').hidden = false;
    await load();
  },
  async refresh() {
    const b = document.getElementById('refresh');
    b.disabled = true;
    try { await api.post('/api/refresh', {}); } catch { /* shown by load */ }
    await load();
    b.disabled = false;
  },
  actions: {
    filter(el) { filter = el.dataset.filter; draw(); },
    select(el) { selected = el.dataset.unit; draw(); },
  },
  leave() {
    view = null;
    for (const id of ['host', 'fresh', 'refresh']) document.getElementById(id).hidden = true;
  },
};
