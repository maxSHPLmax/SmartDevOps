// Network page (S5, mock 08, D46 to D53): every way into the Pi, established connections, outside services.
// Data comes from the root ports helper (read-only). Public URLs and outside services are never called.
import { api } from './api.js';
import { refreshAll } from './apps.js';
import { h } from './dom.js';
import { columnsButton, dataTable } from './table.js';
import { folderTabs, viewButtons } from './tabs.js';
import { fresh, localTime } from './util.js';

let view = null;
let data = null;
let tab = 'entries';
let filter = 'all';
const selected = { entries: null, connections: null, outside: null };

const TABS = ['entries', 'connections', 'outside'];
const KIND = {
  funnel: { cls: 't-pub', label: 'funnel', name: 'Tailscale Funnel: public on the internet' },
  cloudflare: { cls: 't-pub', label: 'cloudflare', name: 'Cloudflare Tunnel: public on the internet' },
  quick: { cls: 't-pub', label: 'quick tunnel', name: 'Cloudflare quick tunnel: public on the internet, no login, address changes on restart' },
  tailnet: { cls: 't-tail', label: 'tailnet', name: 'Tailscale serve: your tailnet only' },
  lan: { cls: 't-lan', label: 'LAN', name: 'listens on the local network' },
};
const SCOPE_LABEL = { localhost: 'localhost', tailnet: 'tailnet', lan: 'LAN', internet: 'internet' };
const VIA = { funnel: 'in via funnel', tailscale: 'in via Tailscale serve', tunnel: 'in via Cloudflare Tunnel' };

const kindTag = (e) => h('span', { class: `tag ${(KIND[e.kind] || KIND.lan).cls}`, text: (KIND[e.kind] || KIND.lan).label });
// D59: cloudflared's own /ready, shown on the quick tunnel and route entries.
function tunnelText(t) {
  if (!t || t.state === 'unknown') return `state unknown${t && t.note ? ` (${t.note})` : ''}`;
  if (t.state === 'up') return `up · ${t.connections} connection${t.connections === 1 ? '' : 's'} to Cloudflare`;
  return `down${t.note ? ` (${t.note})` : ''}`;
}
const tunnelCell = (t) => h('span', { class: t && t.state === 'down' ? 'bad' : t && t.state === 'up' ? '' : 'dim', text: tunnelText(t) });

const entryLevel = (e) => e.level || (e.answer && (e.answer.level === 'bad' || e.answer.level === 'warn') ? e.answer.level : null);

function kpi(label, value, note, lvl = '') {
  return h('div', { class: 'card' }, h('div', { class: 'k', text: label }),
    h('div', { class: `v ${lvl}`, text: String(value) }), h('div', { class: 'note', text: note, title: note }));
}

function answerCell(e) {
  if (e.kind === 'lan') return h('span', { class: 'dim', text: e.level ? '' : 'not checked' }, e.level ? h('span', { class: `pill p-${e.level}`, text: e.why }) : null);
  const a = e.answer;
  if (!a) return null;
  if (!a.level) return h('span', { class: 'dim', text: a.note || '—' });
  const text = a.status === null || a.status === undefined ? 'no answer' : `${a.status} · ${a.ms} ms`;
  if (a.level === 'ok') return h('span', { class: 'st' }, h('span', { class: 's ok' }), text);
  return h('span', { class: `pill p-${a.level}`, text });
}

function sinceCell(e) {
  if (e.gone) return h('span', { class: 'pill p-mute', text: `gone ${localTime(e.gone_since, true)}` });
  if (!e.first_seen) return h('span', { class: 'dim', text: 'before S5' });
  return localTime(e.first_seen, true);
}

function matches(e) {
  if (filter === 'public') return e.reach === 'public';
  if (filter === 'lan') return e.reach === 'lan';
  if (filter === 'problem') return !!entryLevel(e) || e.new;
  return true;
}

// ---- Entry points tab ----------------------------------------------------------------------

const ENTRY_COLUMNS = [
  { key: 'kind', label: 'Reach', width: 100, always: true, cell: kindTag },
  { key: 'entry', label: 'Entry', width: 240, cls: 'mono',
    cell: (e) => h('span', {}, e.entry, e.new ? h('span', { class: 'pill p-bad new', text: 'NEW' }) : null,
      e.declared ? h('span', { class: 'pill p-mute new', text: 'declared' }) : null,
      e.kind === 'quick' ? h('span', { class: 'pill p-mute new', text: 'address changes on restart' }) : null) },
  { key: 'target', label: 'Target', width: 170, cls: 'mono', cell: (e) => e.target },
  { key: 'app', label: 'App', width: 130,
    cell: (e) => (e.app ? h('span', {}, e.app, e.host_service ? h('span', { class: 'pill p-mute new', text: 'host' }) : null) : null) },
  { key: 'answer', label: 'Target answers', width: 160, cell: answerCell },
  { key: 'since', label: 'Since', width: 110, cell: sinceCell },
  { key: 'unit', label: 'Unit', width: 170, hidden: true, cls: 'mono dim', cell: (e) => e.unit },
];

function entryDetail(e) {
  if (!e) return h('aside', { class: 'panel detail' }, h('p', { class: 'note', text: 'Select an entry point.' }));
  const kv = (k, v) => [h('dt', { text: k }), h('dd', {}, v === null || v === undefined || v === '' ? '—' : v)];
  const a = e.answer;
  return h('aside', { class: 'panel detail' },
    h('div', { class: 'ph' }, kindTag(e), h('h3', { class: 'mono', text: e.entry }),
      h('span', { class: 'r' }, e.new ? h('span', { class: 'pill p-bad', text: 'NEW' }) : e.gone ? h('span', { class: 'pill p-mute', text: 'gone' }) : null)),
    h('dl', { class: 'kv' },
      kv('Reach', (KIND[e.kind] || KIND.lan).name),
      e.kind !== 'lan' ? kv('Target', h('span', { class: 'mono', text: e.target || '' })) : null,
      kv('Listening', e.unit ? h('span', { class: 'mono', text: e.unit }) : e.process ? h('span', { class: 'mono', text: e.process }) : null),
      kv('App', e.app ? h('a', { href: '#/apps', text: e.app }) : null),
      e.level ? kv('Needs a look', h('span', { class: e.level, text: e.why })) : null,
      e.kind !== 'lan' ? kv('Answers', a && a.level ? `${a.status === null || a.status === undefined ? 'no answer' : a.status}${a.ms !== null && a.ms !== undefined ? ` · ${a.ms} ms` : ''} at ${localTime(a.at)} (${a.from || 'GET /'})`
        : a && a.note ? a.note : null) : kv('Answers', 'not checked (LAN ports are only listed)'),
      e.declared ? kv('Declared', `network.conf line ${e.line}`) : null,
      e.kind === 'quick' || e.kind === 'cloudflare' ? kv('Tunnel', tunnelCell(data.snapshot.tunnel)) : null,
      e.kind === 'quick' ? kv('Address', e.address ? h('span', { class: 'mono', text: e.address }) : 'address not found in the journal') : null,
      kv('First seen', e.first_seen ? `${localTime(e.first_seen, true)}${e.new ? ' · new for 7 days' : ''}` : 'already there at the first S5 reading'),
      e.gone ? kv('Gone', `since ${localTime(e.gone_since, true)}`) : null),
    h('p', { class: 'note', text: e.kind === 'cloudflare'
      ? 'Cloudflare routes are declared by you in /etc/smartdevops/network.conf; the board cannot read the Cloudflare dashboard. The public hostname is never called.'
      : e.kind === 'quick'
        ? 'Found on its own from the start command of cloudflared.service (--url). Anyone with the address reaches the app; there is no Cloudflare login, and the address changes each time cloudflared restarts. The address comes from the cloudflared journal and is never called.'
        : 'A new public entry adds a warning to "Needs a look" on the overview; an entry that disappears stays here as "gone" for 7 days. Public URLs are never called.' }));
}

function entriesTab(snap) {
  const all = snap.entries;
  const order = { public: 0, tailnet: 1, lan: 2 };
  const list = all.filter(matches).sort((x, y) => (y.new - x.new) || (!!entryLevel(y) - !!entryLevel(x)) || (!!x.gone - !!y.gone)
    || ((order[x.reach] ?? 3) - (order[y.reach] ?? 3)) || x.entry.localeCompare(y.entry));
  if (!selected.entries || !all.some((e) => e.id === selected.entries)) selected.entries = (list[0] || {}).id;
  const fresh1 = all.filter((e) => e.new);
  const errors = [...(snap.helper.errors || []), ...(snap.routes.errors || [])];
  const routes = snap.routes.declared ? `Cloudflare routes declared in network.conf (${snap.routes.count})` : 'no Cloudflare routes declared (network.conf)';
  return [
    h('div', { class: 'tbar' }, h('span', { text: `Read ${data.taken_at ? localTime(data.taken_at) : '?'} · serve and funnel from Tailscale, ${routes}, listening sockets from the ports helper.` }),
      h('span', { class: 'spacer' }), h('button', { class: 'btn', type: 'button', 'data-act': 'refresh' }, 'Refresh'), columnsButton('net-entries')),
    errors.length ? h('p', { class: 'pad warn', text: errors.join('; ') }) : null,
    ...fresh1.map((e) => h('div', { class: 'banner bad slim' }, h('b', { text: 'New public entry:' }),
      h('span', { text: ` ${KIND[e.kind].label} ${e.entry} → ${e.target || '?'}${e.app ? ` (${e.app})` : ''} since ${localTime(e.first_seen, true)}. Check that this was intended.` }))),
    all.length ? h('div', { class: 'split' },
      h('div', {},
        dataTable('net-entries', { columns: ENTRY_COLUMNS, rows: list, rowKey: (e) => e.id, selected: selected.entries }),
        h('div', { class: 'cards-s' }, list.map((e) => h('div', { class: `mrow ${e.id === selected.entries ? 'sel' : ''}`, 'data-act': 'select', 'data-key': e.id },
          h('div', { class: 'l1' }, kindTag(e), h('span', { class: 'mono', text: e.entry }), e.new ? h('span', { class: 'pill p-bad', text: 'NEW' }) : null,
            h('span', { class: 'r dim', text: e.app || '' })),
          h('div', { class: 'l2', text: [e.target ? `→ ${e.target}` : null, e.kind === 'lan' ? (e.why || 'not checked') : (e.answer && e.answer.level ? `${e.answer.status ?? 'no answer'} · ${e.answer.ms ?? '?'} ms` : (e.answer || {}).note)].filter(Boolean).join(' · ') })))),
        list.length ? null : h('p', { class: 'note', text: 'Nothing matches.' }),
        h('div', { class: 'tfoot' }, h('span', { text: 'Localhost-only ports are not entry points; they are on Services, Ports. "Target answers" is the app\'s health check or one local GET /; public URLs are never called.' }))),
      entryDetail(all.find((e) => e.id === selected.entries)))
      : h('div', { class: 'pad' }, h('p', { class: 'note', text: 'No entry point found yet. The ports helper reads them about hourly.' })),
  ].filter(Boolean);
}

// ---- Connections tab -----------------------------------------------------------------------

function scopeBar(r) {
  const total = r.total || 1;
  return h('div', { class: 'sbar', title: Object.entries(r.scopes).filter(([, n]) => n).map(([k, n]) => `${SCOPE_LABEL[k]} ${n}`).join(' · ') },
    ...Object.entries(r.scopes).filter(([, n]) => n).map(([k, n]) => {
      const i = h('i', { class: `sc-${k}` });
      i.style.width = `${(n / total) * 100}%`;
      return i;
    }));
}

function peersText(r) {
  if (r.host_service || r.unit === 'other') return r.peer_count ? `${r.peer_count} peer${r.peer_count === 1 ? '' : 's'}` : 'none';
  if (!r.peers.length) return 'none';
  const shown = r.peers.slice(0, 2).map((p) => p.peer).join(', ');
  return r.peer_count > 2 ? `${shown} +${r.peer_count - 2}` : shown;
}

const CONN_COLUMNS = [
  { key: 'name', label: 'Service', width: 190, always: true,
    cell: (r) => h('span', {}, h('b', { text: r.name }), r.host_service ? h('span', { class: 'pill p-mute new', text: 'host' }) : null,
      r.app && r.app !== r.name ? h('span', { class: 'dim', text: ` ${r.app}` }) : null) },
  { key: 'in', label: 'In', width: 60, num: true, cell: (r) => String(r.in) },
  { key: 'out', label: 'Out', width: 60, num: true, cell: (r) => String(r.out) },
  { key: 'scope', label: 'By scope', width: 160, cell: scopeBar },
  { key: 'peers', label: 'Internet peers', width: 280, cls: 'mono', cell: (r) => (peersText(r) === 'none' ? h('span', { class: 'dim', text: 'none' }) : peersText(r)) },
];

function connDetail(r) {
  if (!r) return h('aside', { class: 'panel detail' }, h('p', { class: 'note', text: 'Select a service.' }));
  const line = (tagCls, tag, text, n) => h('tr', {}, h('td', {}, h('span', { class: `tag ${tagCls}`, text: tag }), text), h('td', { class: 'num', text: String(n) }));
  const rows = [];
  for (const [k, n] of Object.entries(r.via || {})) rows.push(line('t-pub', 'in', ` ${VIA[k] || k}`, n));
  for (const k of ['localhost', 'tailnet', 'lan', 'internet']) {
    const via = k === 'internet' ? (r.via.funnel || 0) + (r.via.tunnel || 0) : k === 'tailnet' ? (r.via.tailscale || 0) : 0;
    const n = r.scopes[k] - via;
    if (n > 0) rows.push(line(k === 'internet' ? 't-pub' : k === 'lan' ? 't-lan' : k === 'tailnet' ? 't-tail' : 't-loc', SCOPE_LABEL[k], '', n));
  }
  for (const p of r.peers || []) rows.push(line('t-pub', p.dir, ` ${p.peer}`, p.count));
  return h('aside', { class: 'panel detail' },
    h('div', { class: 'ph' }, h('h3', { text: r.name }), h('span', { class: 'r', text: `${r.total} connections · ${r.in} in · ${r.out} out` })),
    h('table', { class: 'mini' }, h('tbody', {}, rows)),
    h('p', { class: 'note', text: r.host_service ? 'Host services show counts only.' : 'Funnel and Cloudflare traffic reaches the app from the local tailscaled or cloudflared, so it counts as "in via funnel" or "in via tunnel", not as localhost. Addresses are kept for the current reading only; the count per service is kept for 30 days.' }));
}

function connectionsTab(snap) {
  const rows = snap.connections;
  if (!selected.connections || !rows.some((r) => r.unit === selected.connections)) selected.connections = (rows[0] || {}).unit;
  const total = rows.reduce((s, r) => s + r.total, 0);
  const other = rows.find((r) => r.unit === 'other');
  return [
    h('div', { class: 'tbar' }, h('span', { text: `Established TCP connections at ${data.taken_at ? localTime(data.taken_at) : '?'} · in = to a port this service listens on, out = started by it. No name lookups.` }),
      h('span', { class: 'spacer' }), columnsButton('net-conns')),
    h('div', { class: 'legend' }, ['localhost', 'tailnet', 'lan', 'internet'].map((k) => h('span', { class: `lg sc-${k}`, text: SCOPE_LABEL[k] }))),
    !snap.connections_ok ? h('p', { class: 'pad warn', text: 'Connections were not read (the ports helper reports an error).' }) : null,
    rows.length ? h('div', { class: 'split' },
      h('div', {},
        dataTable('net-conns', { columns: CONN_COLUMNS, rows, rowKey: (r) => r.unit, selected: selected.connections }),
        h('div', { class: 'cards-s' }, rows.map((r) => h('div', { class: `mrow ${r.unit === selected.connections ? 'sel' : ''}`, 'data-act': 'select', 'data-key': r.unit },
          h('div', { class: 'l1' }, r.name, h('span', { class: 'r dim', text: `${r.in} in · ${r.out} out` })),
          h('div', { class: 'l2', text: Object.entries(r.scopes).filter(([, n]) => n).map(([k, n]) => `${SCOPE_LABEL[k]} ${n}`).join(' · ') + (peersText(r) !== 'none' ? ` · ${peersText(r)}` : '') })))),
        h('div', { class: 'tfoot' }, h('span', { text: `${total} connections${other ? ` · ${other.total} without a known service ("other")` : ''}. Addresses are kept for the current reading only, not in history.` }))),
      connDetail(rows.find((r) => r.unit === selected.connections)))
      : h('div', { class: 'pad' }, h('p', { class: 'note', text: 'No established connection in the last reading.' })),
  ].filter(Boolean);
}

// ---- Outside services tab ------------------------------------------------------------------

function seenCell(o) {
  if (o.error) return h('span', { class: 'pill p-warn', text: o.error });
  if (o.state === 'connected') return h('span', { class: 'st' }, h('span', { class: 's ok' }), 'connected now');
  if (o.state === 'seen') return h('span', { class: 'st' }, h('span', { class: 's ok' }), `last ${localTime(o.last_seen)}`);
  if (o.state === 'not seen') return h('span', { class: 'pill p-warn', text: o.last_seen ? `not seen in 24 h (last ${localTime(o.last_seen, true)})` : 'not seen in 24 h' });
  return h('span', { class: 'dim', text: 'not seen yet' });
}

const hostText = (o) => `${o.host}${o.port ? `:${o.port}` : ''}`;
const OUT_COLUMNS = [
  { key: 'app', label: 'App', width: 120, always: true, cell: (o) => o.app },
  { key: 'name', label: 'Outside service', width: 170, cell: (o) => h('b', { text: o.name }) },
  { key: 'host', label: 'Host', width: 220, cls: 'mono', cell: hostText },
  { key: 'seen', label: 'Seen', width: 240, cell: seenCell },
];

function outsideDetail(o) {
  if (!o) return h('aside', { class: 'panel detail' }, h('p', { class: 'note', text: 'Select an outside service.' }));
  const kv = (k, v) => [h('dt', { text: k }), h('dd', {}, v === null || v === undefined || v === '' ? '—' : v)];
  const [hit, reads] = o.reads_24h || [0, 0];
  return h('aside', { class: 'panel detail' },
    h('div', { class: 'ph' }, h('h3', { text: o.name }), h('span', { class: 'r', text: o.app })),
    h('dl', { class: 'kv' },
      kv('Host', h('span', { class: 'mono', text: hostText(o) })),
      kv('Addresses', o.addresses.length ? h('span', { class: 'mono', text: o.addresses.join(', ') }) : o.error || null),
      kv('Seen', seenCell(o)),
      o.connections ? kv('From', h('span', { class: 'mono', text: o.from_units.join(', ') })) : null,
      kv('Last 24 h', reads ? `seen in ${hit} of ${reads} readings` : null),
      o.known_app ? null : kv('Note', `no app named ${o.app}`)),
    h('p', { class: 'note', text: 'Declared in apps.conf. The board never calls the service: it only looks for a connection to it. The declared name is looked up once an hour (D47).' }));
}

function outsideTab(snap) {
  const rows = snap.outside;
  const key = (o) => `${o.app}/${o.name}`;
  if (!selected.outside || !rows.some((o) => key(o) === selected.outside)) selected.outside = rows[0] ? key(rows[0]) : null;
  return [
    h('div', { class: 'tbar' }, h('span', { text: 'Declared in apps.conf: uses <app> <name> <host>[:<port>]. The board never calls them; it only looks for a connection.' }),
      h('span', { class: 'spacer' }), columnsButton('net-outside')),
    (snap.uses_errors || []).length ? h('p', { class: 'pad warn', text: snap.uses_errors.join('; ') }) : null,
    rows.length ? h('div', { class: 'split' },
      h('div', {},
        dataTable('net-outside', { columns: OUT_COLUMNS, rows, rowKey: key, selected: selected.outside }),
        h('div', { class: 'cards-s' }, rows.map((o) => h('div', { class: `mrow ${key(o) === selected.outside ? 'sel' : ''}`, 'data-act': 'select', 'data-key': key(o) },
          h('div', { class: 'l1' }, o.name, h('span', { class: 'r dim', text: o.app })),
          h('div', { class: 'l2' }, h('span', { class: 'mono', text: hostText(o) }), ' · ', seenCell(o))))),
        h('div', { class: 'tfoot' }, h('span', { text: `Undeclared internet peers of your apps: ${snap.undeclared_peers} (see Connections). "Not seen" is a warning, not a problem: a daily job may simply not have run yet.` }))),
      outsideDetail(rows.find((o) => key(o) === selected.outside)))
      : h('div', { class: 'pad' }, h('p', { class: 'note', text: 'No outside service declared. Add lines like "uses app-one Payment API api.pay.example.com:443" to /etc/smartdevops/apps.conf.' })),
  ].filter(Boolean);
}

// ---- page ----------------------------------------------------------------------------------

function draw() {
  if (!view) return;
  view.replaceChildren();
  if (!data || !data.snapshot) {
    view.append(h('div', { class: 'card empty' }, h('h2', { text: 'No data yet' }),
      h('p', { class: 'muted', text: 'The network is read about hourly by the ports helper. Press Refresh to read now.' })));
    return;
  }
  const snap = data.snapshot;
  const c = data.counts;
  const lanNames = [...new Set(snap.entries.filter((e) => e.reach === 'lan' && !e.gone).map((e) => e.app || e.entry))];
  const lanWarn = snap.entries.some((e) => e.reach === 'lan' && !e.gone && e.level);
  view.append(...[
    h('section', { class: 'kpis' },
      kpi('Public entries', c.public, `${c.funnel} funnel, ${c.cloudflare} Cloudflare${c.public_new ? ` · ${c.public_new} new` : ''}`, c.public_new ? 'bad' : ''),
      kpi('Tailnet entries', c.tailnet, 'serve, tailnet only'),
      kpi('Open on the LAN', c.lan, lanNames.join(', ') || 'none', lanWarn ? 'warn' : ''),
      kpi('Connections', c.connections, `${c.internet} to or from the internet`),
      kpi('Outside services', c.outside, c.outside ? `${c.outside_seen} seen${c.outside_warn ? `, ${c.outside_warn} not seen in 24 h` : ''}` : 'none declared', c.outside_warn ? 'warn' : '')),
    tab === 'entries' ? viewButtons([
      { key: 'all', label: 'All', count: c.entries },
      { key: 'public', label: 'Public', count: c.public },
      { key: 'lan', label: 'LAN', count: c.lan },
      { key: 'problem', label: 'Problems', count: c.problems + c.public_new },
    ], filter) : null,
    folderTabs([
      { key: 'entries', label: 'Entry points', count: c.entries, warn: c.public_new > 0 || c.problems > 0, href: '#/network' },
      { key: 'connections', label: 'Connections', count: c.connections, href: '#/network/connections' },
      { key: 'outside', label: 'Outside services', count: c.outside, warn: c.outside_warn > 0, href: '#/network/outside' },
    ], tab),
    h('div', { class: 'tabbody', role: 'tabpanel' },
      ...(tab === 'connections' ? connectionsTab(snap) : tab === 'outside' ? outsideTab(snap) : entriesTab(snap))),
  ].filter(Boolean));
}

async function load() {
  try { data = await api.get('/api/network'); fresh(data, 2 * 3600, 6 * 3600); draw(); } catch (e) {
    if (view) view.replaceChildren(h('div', { class: 'card empty' }, h('h2', { text: 'Could not load' }), h('p', { class: 'muted', text: e.message })));
  }
}

export const network = {
  title: 'Network',
  subtitle: 'every way into the Pi, who is connected, and which outside services the apps use',
  async render(v, sub) {
    view = v;
    tab = TABS.includes(sub) ? sub : 'entries';
    document.getElementById('refresh').hidden = false;
    await load();
  },
  route(sub) {
    tab = TABS.includes(sub) ? sub : 'entries';
    draw();
  },
  refresh() { return refreshAll(() => (view ? load() : null)); },
  actions: {
    view(el) { filter = el.dataset.view; draw(); },
    select(el) { selected[tab] = el.dataset.key; draw(); },
  },
  leave() {
    view = null;
    for (const id of ['host', 'fresh', 'refresh']) document.getElementById(id).hidden = true;
  },
};
