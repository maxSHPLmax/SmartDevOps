// Host page (S4, mock 07, D43): the system services the apps rely on. Shown only when installed.
// State from systemd, version from the package list; settings files, keys and logins are never read.
import { api } from './api.js';
import { refreshAll } from './apps.js';
import { h } from './dom.js';
import { markBlock } from './guide.js';
import { columnsButton, dataTable } from './table.js';
import { viewButtons } from './tabs.js';
import { fresh, localTime, since } from './util.js';

let view = null;
let data = null;
let filter = 'all';
let selected = null;

const KNOWN = 'Tailscale, Cloudflare Tunnel, SSH, remote desktop, Samba, NFS, mail (Postfix or Exim), Docker';
const SCOPE = {
  localhost: { cls: 't-loc', label: (p) => `${p.address || '127.0.0.1'}:${p.port}` },
  tailnet: { cls: 't-tail', label: (p) => `${p.address}:${p.port}` },
  public: { cls: 't-pub', label: (p) => `funnel :${p.port}` },
  all: { cls: 't-lan', label: (p) => `*:${p.port}${p.proto === 'udp' ? '/udp' : ''}` },
  lan: { cls: 't-lan', label: (p) => `${p.address}:${p.port}` },
};

const dot = (x) => (x.active === 'failed' ? 'bad' : x.active === 'active' ? 'ok' : 'mute');
const isProblem = (x) => x.active === 'failed' || (x.active !== 'active' && x.enabled === 'enabled');
const onLan = (x) => (x.listens || []).some((p) => p.scope === 'all' || p.scope === 'lan');

function portTags(list) {
  const own = (list || []).filter((p) => p.proto !== 'https');
  if (!own.length) return null;
  return h('span', {}, own.slice(0, 4).map((p) => {
    const s = SCOPE[p.scope] || SCOPE.lan;
    return h('span', { class: `tag ${s.cls}`, text: s.label(p) });
  }), own.length > 4 ? h('span', { class: 'dim', text: ` +${own.length - 4}` }) : null);
}

function stateCell(x) {
  const text = x.active === 'active' ? `running ${since(x.since)}` : x.active === 'failed' ? 'failed' : (x.active || 'unknown');
  return h('span', { class: 'st' }, h('span', { class: `s ${dot(x)}` }), text);
}

function matches(x) {
  if (filter === 'problem') return isProblem(x);
  if (filter === 'remote') return x.kind === 'remote access';
  if (filter === 'sharing') return x.kind === 'sharing';
  return true;
}

function kpi(label, value, note, lvl = '') {
  return h('div', { class: 'card' }, h('div', { class: 'k', text: label }),
    h('div', { class: `v ${lvl}`, text: String(value) }), h('div', { class: 'note', text: note, title: note }));
}

const COLUMNS = [
  { key: 'name', label: 'Host service', width: 220, always: true,
    cell: (x) => h('span', {}, h('b', { text: x.label }), ' ', h('span', { class: 'dim mono', text: x.name })) },
  { key: 'state', label: 'State', width: 130, cell: stateCell },
  { key: 'version', label: 'Version', width: 110, cls: 'mono', cell: (x) => x.version },
  { key: 'kind', label: 'Kind', width: 120, cell: (x) => x.kind },
  { key: 'listens', label: 'Listens / note', width: 280,
    cell: (x) => h('span', {}, portTags(x.listens), x.note ? h('span', { class: 'dim', text: ` ${x.note}` }) : null,
      x.active !== 'active' && x.active !== 'failed' ? h('span', { class: 'dim', text: 'installed, not running' }) : null) },
  { key: 'enabled', label: 'At boot', width: 90, hidden: true, cell: (x) => x.enabled },
];

function detail(x) {
  if (!x) return h('aside', { class: 'panel detail' }, h('p', { class: 'note', text: 'Select a host service.' }));
  const kv = (k, v) => [h('dt', { text: k }), h('dd', {}, v === null || v === undefined || v === '' ? '—' : v)];
  return h('aside', { class: 'panel detail' },
    h('div', { class: 'ph' }, h('span', { class: `s ${dot(x)}` }), h('h3', { text: x.label }),
      h('span', { class: 'r' }, h('span', { class: 'pill p-mute', text: 'host' }))),
    markBlock(x.marks),
    h('dl', { class: 'kv' },
      kv('Unit', h('span', { class: 'mono', text: x.unit })),
      kv('State', `${x.active || 'unknown'}${x.sub ? ` (${x.sub})` : ''}${x.since ? ` since ${localTime(x.since, true)}` : ''} · ${x.restarts ?? 0} restarts`),
      kv('Version', x.version ? h('span', {}, h('span', { class: 'mono', text: x.version }), ` (package ${x.package})`) : null),
      kv('Listens on', portTags(x.listens)),
      x.note ? kv('Note', x.note) : null,
      x.unit === 'cloudflared.service' || x.unit === 'tailscaled.service' ? kv('Details', h('a', { href: '#/network', text: 'Network page' })) : null,
      kv('Used by', x.used_by && x.used_by.length ? h('span', {}, x.used_by.flatMap((n, i) => [i ? ', ' : null, h('a', { href: '#/apps', text: n })])) : null),
      kv('Started at boot', x.enabled === 'enabled' ? 'yes' : x.enabled ? `no (${x.enabled})` : null)),
    h('p', { class: 'note', text: 'State comes from systemd and the version from the package list. Settings files, keys and logins are never read; serve entries, routes and connections are on Network.' }));
}

function draw() {
  if (!view) return;
  view.replaceChildren();
  if (!data || !data.snapshot) {
    view.append(h('div', { class: 'card empty' }, h('h2', { text: 'No data yet' }),
      h('p', { class: 'muted', text: 'Host services are read about hourly. Press Refresh to read now.' })));
    return;
  }
  const rows = data.snapshot.host || [];
  const list = rows.filter(matches).sort((a, b) => isProblem(b) - isProblem(a) || a.label.localeCompare(b.label));
  if (!selected || !rows.some((x) => x.unit === selected)) selected = (list[0] || {}).unit;
  const notRunning = rows.filter((x) => x.active !== 'active').map((x) => x.name);
  const lan = rows.filter(onLan).map((x) => x.name);
  const problems = rows.filter(isProblem).length;
  const restarts = rows.reduce((s, x) => s + (x.restarts || 0), 0);
  view.append(
    h('section', { class: 'kpis' },
      kpi('Host services', rows.length, 'installed, of the known list'),
      kpi('Running', rows.filter((x) => x.active === 'active').length, notRunning.length ? `not running: ${notRunning.join(', ')}` : 'all running',
        rows.some((x) => x.active === 'failed') ? 'bad' : ''),
      kpi('On the LAN', lan.length, lan.join(', ') || 'none'),
      kpi('Problems', problems, problems ? 'failed, or enabled but not running' : 'none', problems ? 'warn' : ''),
      kpi('Restarts', restarts, 'since each service started')),
    viewButtons([
      { key: 'all', label: 'All', count: rows.length },
      { key: 'problem', label: 'Problems', count: problems },
      { key: 'remote', label: 'Remote access', count: rows.filter((x) => x.kind === 'remote access').length },
      { key: 'sharing', label: 'Sharing', count: rows.filter((x) => x.kind === 'sharing').length },
    ], filter),
    h('div', { class: 'tabbody' },
      h('div', { class: 'tbar' }, h('span', { text: `Read ${data.taken_at ? localTime(data.taken_at) : '?'} · read-only · shown only when installed.` }),
        h('span', { class: 'spacer' }), h('button', { class: 'btn', type: 'button', 'data-act': 'refresh' }, 'Refresh'), columnsButton('host')),
      rows.length ? h('div', { class: 'split' },
        h('div', {},
          dataTable('host', { columns: COLUMNS, rows: list, rowKey: (x) => x.unit, selected }),
          h('div', { class: 'cards-s' }, list.map((x) => h('div', { class: `mrow ${x.unit === selected ? 'sel' : ''}`, 'data-act': 'select', 'data-key': x.unit },
            h('div', { class: 'l1' }, h('span', { class: `s ${dot(x)}` }), x.label, h('span', { class: 'r dim', text: x.version || '' })),
            h('div', { class: 'l2', text: [x.active === 'active' ? `running ${since(x.since)}` : x.active, x.note].filter(Boolean).join(' · ') }),
            portTags(x.listens)))),
          list.length ? null : h('p', { class: 'note', text: 'Nothing matches.' }),
          h('div', { class: 'tfoot' }, h('span', { text: `Known host services: ${KNOWN}.` }))),
        detail(rows.find((x) => x.unit === selected)))
        : h('div', { class: 'pad' }, h('p', { class: 'note', text: `None of the known host services is installed (${KNOWN}).` }))),
  );
}

async function load() {
  try { data = await api.get('/api/apps'); fresh(data, 2 * 3600, 6 * 3600); draw(); } catch (e) {
    if (view) view.replaceChildren(h('div', { class: 'card empty' }, h('h2', { text: 'Could not load' }), h('p', { class: 'muted', text: e.message })));
  }
}

export const host = {
  title: 'Host',
  redraw() { draw(); },
  subtitle: 'the system services your apps rely on: state, version, where they listen',
  async render(v) {
    view = v;
    document.getElementById('refresh').hidden = false;
    await load();
  },
  refresh() { return refreshAll(() => (view ? load() : null)); },
  actions: {
    view(el) { filter = el.dataset.view; draw(); },
    select(el) { selected = el.dataset.key; draw(); },
  },
  leave() {
    view = null;
    for (const id of ['host', 'fresh', 'refresh']) document.getElementById(id).hidden = true;
  },
};
