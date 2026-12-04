// Apps page (S4, mock 06): apps put together from your services; folder tabs Apps and Deploys.
// Version and deploys come from the root apps helper (git metadata only); health is one local GET (D42).
import { api } from './api.js';
import { h } from './dom.js';
import { columnsButton, dataTable } from './table.js';
import { folderTabs, viewButtons } from './tabs.js';
import { ago, bytes, fresh, localTime, since, until } from './util.js';

let view = null;
let data = null;
let tab = 'list';
let filter = 'all';
let query = '';
let selected = null;

const TABS = ['list', 'deploys'];
const SCOPE = {
  localhost: { cls: 't-loc', label: (p) => `${p.address || '127.0.0.1'}:${p.port}` },
  tailnet: { cls: 't-tail', label: (p) => (p.proto === 'https' ? `tailnet :${p.port}` : `${p.address}:${p.port}`) },
  public: { cls: 't-pub', label: (p) => (p.via === 'cloudflare' ? `cloudflare ${p.address}` : p.via === 'quick' ? `quick tunnel ${p.address}` : `funnel :${p.port}`) },
  all: { cls: 't-lan', label: (p) => `*:${p.port}${p.proto === 'udp' ? '/udp' : ''}` },
  lan: { cls: 't-lan', label: (p) => `${p.address}:${p.port}` },
};
const FOUND_BY = {
  'apps.conf': 'folder line in apps.conf; the repo, not checked against the running copy',
  'start folder': 'above the start folder',
  'database folder': 'found by the folder of its database',
};
const RANK = { public: 0, tailnet: 1, all: 2, lan: 3, localhost: 4 };

const level = (a) => (a.problems.some((p) => p.level === 'bad') ? 'bad' : a.problems.length ? 'warn' : a.state === 'running' ? 'ok' : 'mute');

function portTags(list) {
  if (!list || !list.length) return null;
  const sorted = [...list].sort((x, y) => (RANK[x.scope] ?? 5) - (RANK[y.scope] ?? 5));
  return h('span', {}, sorted.map((p) => {
    const s = SCOPE[p.scope] || SCOPE.lan;
    return h('span', { class: `tag ${s.cls}`, text: s.label(p) });
  }));
}

function stateText(a) {
  const run = a.services.filter((s) => s.active === 'active');
  if (a.state === 'running') return run.length > 1 ? `${run.length} running` : `running ${since(run[0].since)}`;
  if (a.state === 'partial') return `${run.length} of ${a.services.length} running`;
  if (a.state === 'timers') return 'timers only';
  return a.state;
}

function stateCell(a) {
  return h('span', { class: 'st' }, h('span', { class: `s ${a.state === 'running' ? 'ok' : a.state === 'timers' ? 'mute' : 'bad'}` }), stateText(a));
}

function healthCell(a) {
  const x = a.health;
  if (a.health_off) return h('span', { class: 'dim', text: 'off' });
  if (!x) return h('span', { class: 'dim', text: a.state === 'running' ? '—' : '— not running' });
  if (!x.level) return h('span', { class: 'dim', text: x.note || '—' });
  const text = x.status === null || x.status === undefined ? 'no answer' : `${x.status} · ${x.ms} ms`;
  if (x.level === 'ok') return h('span', { class: 'st' }, h('span', { class: 's ok' }), text);
  return h('span', { class: `pill p-${x.level}`, text });
}

function lastDeploy(a) {
  return (data.snapshot.deploys || []).find((d) => d.app === a.name) || null;
}

function deployCell(a) {
  const at = a.version.deployed_at;
  return at ? localTime(at, true) : null;
}

function matches(a) {
  if (query && !a.name.toLowerCase().includes(query)) return false;
  if (filter === 'problem') return a.problems.length > 0;
  if (filter === 'public') return a.public;
  return true;
}

function kpi(label, value, note, lvl = '') {
  return h('div', { class: 'card' }, h('div', { class: 'k', text: label }),
    h('div', { class: `v ${lvl}`, text: String(value) }), h('div', { class: 'note', text: note, title: note }));
}

// ---- Apps tab ------------------------------------------------------------------------------

const APP_COLUMNS = [
  { key: 'name', label: 'App', width: 160, always: true, cell: (a) => h('b', { text: a.name }) },
  { key: 'state', label: 'State', width: 130, cell: stateCell },
  { key: 'restarts', label: 'Restarts 24 h', width: 90, num: true,
    cell: (a) => { const n = a.services.reduce((s, x) => s + (x.restarts_24h || 0), 0); return n ? h('span', { class: 'pill p-warn', text: String(n) }) : '0'; } },
  { key: 'version', label: 'Version', width: 150, cls: 'mono',
    cell: (a) => (a.version.text && a.version.found_by === 'apps.conf'
      ? h('span', { title: 'from the repo folder set in apps.conf, not checked against the running copy' }, a.version.text, h('span', { class: 'dim', text: ' · repo' }))
      : a.version.text) },
  { key: 'deploy', label: 'Last deploy', width: 130, cls: 'mono', cell: deployCell },
  { key: 'health', label: 'Health', width: 130, cell: healthCell },
  { key: 'reached', label: 'Reached at', width: 220, cell: (a) => portTags(a.reached) },
  { key: 'dbs', label: 'Databases', width: 90, num: true, cell: (a) => String(a.databases.length) },
  { key: 'folder', label: 'Folder', width: 200, hidden: true, cls: 'mono dim', cell: (a) => a.workdir },
];

function cards(list) {
  return h('div', { class: 'cards-s' }, list.map((a) => h('div', { class: `mrow ${a.name === selected ? 'sel' : ''}`, 'data-act': 'select', 'data-key': a.name },
    h('div', { class: 'l1' }, h('span', { class: `s ${level(a)}` }), a.name,
      h('span', { class: 'r' }, a.problems.length ? h('span', { class: `pill p-${a.problems[0].level}`, text: a.problems[0].text })
        : h('span', { class: 'muted', text: a.health && a.health.ms !== undefined && a.health.ms !== null ? `${a.health.ms} ms` : '' }))),
    h('div', { class: 'l2', text: [a.version.text, a.version.deployed_at ? `deployed ${localTime(a.version.deployed_at, true)}` : null].filter(Boolean).join(' · ') }),
    portTags(a.reached))));
}

function detail(a) {
  if (!a) return h('aside', { class: 'panel detail' }, h('p', { class: 'note', text: 'Select an app.' }));
  const kv = (k, v) => [h('dt', { text: k }), h('dd', {}, v === null || v === undefined || v === '' ? '—' : v)];
  const v = a.version;
  const d = lastDeploy(a);
  const hx = a.health;
  return h('aside', { class: 'panel detail' },
    h('div', { class: 'ph' }, h('span', { class: `s ${level(a)}` }), h('h3', { text: a.name }),
      h('span', { class: 'r' }, h('span', { class: 'pill p-info', text: 'yours' }))),
    h('dl', { class: 'kv' },
      a.problems.length ? kv('Needs a look', h('span', { class: level(a), text: a.problems.map((p) => p.text).join('; ') })) : null,
      kv('Version', v.text ? h('span', {}, v.tag ? h('span', { class: 'mono', text: v.tag }) : null, v.tag ? ' · ' : null,
        v.commit ? h('span', {}, 'commit ', h('span', { class: 'mono', text: v.commit.slice(0, 7) })) : h('span', { class: 'mono', text: v.text }),
        v.branch ? h('span', {}, ' on ', h('span', { class: 'mono', text: v.branch })) : null,
        v.source === 'VERSION file' ? ' (VERSION file)' : null) : 'unknown: no git data found; a folder line in apps.conf can name the repo'),
      kv('Last deploy', d ? `${localTime(d.at, true)}${d.restarted === true ? `, service started ${localTime(d.restarted_at, true)}` : d.restarted === false ? ', service not restarted since' : ''}` : v.deployed_at ? localTime(v.deployed_at, true) : null),
      kv('Folder', a.workdir ? h('span', { class: 'mono wrap', text: a.workdir }) : null),
      v.repo && v.repo !== a.workdir ? kv('Read from', h('span', {}, h('span', { class: 'mono wrap', text: v.repo }),
        ` (${FOUND_BY[v.found_by] || 'git folder'})`)) : null,
      kv('Health', a.health_off ? 'off (apps.conf)' : hx && hx.level ? h('span', {},
        h('span', { class: 'st' }, h('span', { class: `s ${hx.level}` }), hx.status === null || hx.status === undefined ? 'no answer' : String(hx.status)),
        hx.ms !== null && hx.ms !== undefined ? ` in ${hx.ms} ms` : '', ' · ', h('span', { class: 'mono', text: `GET ${hx.path}` }), ` · ${localTime(hx.at)}`)
        : hx && hx.note ? hx.note : null),
      kv('Reached at', portTags(a.reached)),
      kv('Databases', a.databases.length ? h('span', {}, a.databases.flatMap((x, i) => [i ? ' · ' : null,
        h('a', { href: '#/databases', text: x.name }), ` ${bytes(x.size)}`])) : null)),
    h('div', { class: 'ph' }, 'Services and timers', h('span', { class: 'r', text: String(a.services.length + a.timers.length) })),
    h('dl', { class: 'kv' },
      a.services.flatMap((s) => [h('dt', { class: 'mono', text: s.unit }),
        h('dd', {}, h('span', { class: 'st' }, h('span', { class: `s ${s.active === 'active' ? 'ok' : s.active === 'failed' ? 'bad' : 'mute'}` }),
          s.active === 'active' ? `running ${since(s.since)}` : (s.active || 'unknown')), ` · ${s.restarts_24h || 0} restarts in 24 h`)]),
      a.timers.flatMap((t) => [h('dt', { class: 'mono', text: t.timer }),
        h('dd', {}, h('span', { class: 'st' }, h('span', { class: `s ${t.ok ? 'ok' : 'bad'}` }), t.next_at ? `next ${until(t.next_at)}` : 'not scheduled'),
          t.last_at ? ` · last ${localTime(t.last_at, true)}` : '')])),
    h('p', { class: 'note', text: 'Version and deploy come from the folder\'s git data (commit, branch, tag, time of the last change) or a VERSION file; commit messages, authors and settings are never read.' }));
}

function listTab(snap) {
  const list = snap.apps.filter(matches)
    .sort((a, b) => (b.problems.length > 0) - (a.problems.length > 0) || a.name.localeCompare(b.name));
  if (!selected || !snap.apps.some((a) => a.name === selected)) selected = (list[0] || {}).name;
  const errors = [...((snap.helper || {}).errors || []), ...(snap.conf_errors || [])];
  return [
    h('div', { class: 'tbar' }, h('span', { text: `Read ${data.taken_at ? localTime(data.taken_at) : '?'} · health checked on each reading · read-only.` }),
      h('span', { class: 'spacer' }),
      h('input', { class: 'search', id: 'app-q', placeholder: 'Filter by name', 'aria-label': 'Filter by name', value: query }),
      h('button', { class: 'btn', type: 'button', 'data-act': 'refresh' }, 'Refresh'), columnsButton('apps')),
    errors.length ? h('p', { class: 'pad warn', text: errors.join('; ') }) : null,
    snap.apps.length ? h('div', { class: 'split' },
      h('div', {},
        dataTable('apps', { columns: APP_COLUMNS, rows: list, rowKey: (a) => a.name, selected }),
        cards(list),
        list.length ? null : h('p', { class: 'note', text: 'No app matches.' }),
        h('div', { class: 'tfoot' }, h('span', { text: `Showing ${list.length} of ${snap.apps.length} · an app is your services and timers that share a name (app-four = app-four-api, app-four-collector); apps.conf can change that` }))),
      detail(snap.apps.find((a) => a.name === selected)))
      : h('div', { class: 'pad' }, h('p', { class: 'note', text: 'No app yet. Apps are built from the services listed in SDO_OWN_UNITS.' })),
  ].filter(Boolean);
}

// ---- Deploys tab ---------------------------------------------------------------------------

const DEPLOY_COLUMNS = [
  { key: 'at', label: 'When', width: 140, always: true, cls: 'mono', cell: (d) => localTime(d.at, true) },
  { key: 'app', label: 'App', width: 150, cell: (d) => h('b', { text: d.app }) },
  { key: 'change', label: 'Change', width: 220, cls: 'mono', cell: (d) => (d.from ? `${d.from} → ${d.tag ? `${d.tag} · ` : ''}${d.to}` : `${d.tag ? `${d.tag} · ` : ''}${d.to}`) },
  { key: 'restart', label: 'Service', width: 200,
    cell: (d) => (d.restarted === true ? `restarted ${localTime(d.restarted_at, true)}` : d.restarted === false ? h('span', { class: 'pill p-warn', text: 'not restarted since' }) : null) },
  { key: 'source', label: 'From', width: 110, hidden: true, cls: 'dim', cell: (d) => d.source },
];

function deploysTab(snap) {
  const rows = snap.deploys || [];
  return [
    h('div', { class: 'tbar' }, h('span', { text: 'Deploys of the last 30 days: a new commit in an app folder, or a new VERSION file.' }),
      h('span', { class: 'spacer' }), columnsButton('deploys')),
    h('div', { class: 'pad' }, rows.length ? dataTable('deploys', { columns: DEPLOY_COLUMNS, rows }) : h('p', { class: 'note', text: 'No deploy in the last 30 days.' }),
      h('div', { class: 'cards-s' }, rows.map((d) => h('div', { class: 'mrow' },
        h('div', { class: 'l1' }, h('span', { class: `s ${d.restarted === false ? 'warn' : 'ok'}` }), d.app,
          h('span', { class: 'r muted', text: localTime(d.at, true) })),
        h('div', { class: 'l2', text: `${d.from ? `${d.from} → ` : ''}${d.to}${d.restarted === false ? ' · not restarted since' : ''}` }))))),
  ];
}

// ---- page ----------------------------------------------------------------------------------

function draw() {
  if (!view) return;
  view.replaceChildren();
  if (!data || !data.snapshot) {
    view.append(h('div', { class: 'card empty' }, h('h2', { text: 'No data yet' }),
      h('p', { class: 'muted', text: 'Apps are read about hourly. Press Refresh to read now.' })));
    return;
  }
  const snap = data.snapshot;
  const c = data.counts;
  const stopped = snap.apps.filter((a) => a.state !== 'running' && a.state !== 'timers').map((a) => a.name);
  const slow = snap.apps.filter((a) => a.health && a.health.level && a.health.level !== 'ok')
    .map((a) => `${a.name}: ${a.health.status === null || a.health.status === undefined ? 'no answer' : `${a.health.ms} ms`}`);
  const last = (snap.deploys || [])[0];
  const pub = snap.apps.filter((a) => a.public).map((a) => a.name);
  const healthLevel = c.health_bad ? 'bad' : c.health_slow ? 'warn' : '';
  view.append(...[
    h('section', { class: 'kpis' },
      kpi('Apps', c.apps, `yours · host services are on Host`),
      kpi('Running', c.running, stopped.length ? `not running: ${stopped.join(', ')}` : 'all running', stopped.length ? 'bad' : ''),
      kpi('Health', c.health_bad ? `${c.health_bad} bad` : c.health_slow ? `${c.health_slow} slow` : 'ok', slow.join(', ') || 'every check answered', healthLevel),
      kpi('Deploys 7 d', c.deploys_7d, last ? `last: ${last.app} ${ago((Date.now() - Date.parse(last.at)) / 1000)}` : 'none in 30 days'),
      kpi('Public', c.public, pub.join(', ') || 'none on funnel or Cloudflare')),
    tab === 'list' ? viewButtons([
      { key: 'all', label: 'Yours', count: snap.apps.length },
      { key: 'problem', label: 'Problems', count: c.problems },
      { key: 'public', label: 'Public', count: c.public },
    ], filter) : null,
    folderTabs([
      { key: 'list', label: 'Apps', count: c.problems || snap.apps.length, warn: c.problems > 0, href: '#/apps' },
      { key: 'deploys', label: 'Deploys', count: `${c.deploys_7d} in 7 d`, href: '#/apps/deploys' },
    ], tab),
    h('div', { class: 'tabbody', role: 'tabpanel' }, ...(tab === 'deploys' ? deploysTab(snap) : listTab(snap))),
  ].filter(Boolean));
  const q = document.getElementById('app-q');
  if (q) {
    q.addEventListener('input', (e) => {
      query = e.target.value.toLowerCase();
      const pos = e.target.selectionStart;
      draw();
      const n = document.getElementById('app-q');
      n.focus();
      n.setSelectionRange(pos, pos);
    });
  }
}

async function load() {
  try { data = await api.get('/api/apps'); fresh(data, 2 * 3600, 6 * 3600); draw(); } catch (e) {
    if (view) view.replaceChildren(h('div', { class: 'card empty' }, h('h2', { text: 'Could not load' }), h('p', { class: 'muted', text: e.message })));
  }
}

export async function refreshAll(reload) {
  const b = document.getElementById('refresh');
  b.disabled = true;
  try { await api.post('/api/refresh', {}); } catch { /* shown by load */ }
  await reload();
  b.disabled = false;
  // The root helpers run on request in the background; read again once they have had time to finish.
  setTimeout(() => { reload(); }, 70000);
}

export const apps = {
  title: 'Apps',
  subtitle: 'your apps: version, deploys, where they are reached, health',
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
