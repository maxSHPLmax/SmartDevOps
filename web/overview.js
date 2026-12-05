// Overview page (S1, mock 01): health of the Pi, "Needs a look" and one tile per area.
import { api } from './api.js';
import { h } from './dom.js';
import { guideActions, guideItem } from './guide.js';
import { ago, bytes, localTime, setLogsBadge, since } from './util.js';

const SVG = 'http://www.w3.org/2000/svg';
let pollTimer = null;
let view = null;

const els = {
  host: () => document.getElementById('host'),
  fresh: () => document.getElementById('fresh'),
  dot: () => document.getElementById('fresh-dot'),
  text: () => document.getElementById('fresh-text'),
  refresh: () => document.getElementById('refresh'),
};

function lvl(metric, value, thresholds) {
  if (value === null || value === undefined || !thresholds) return 'ok';
  const [warn, bad] = thresholds[metric];
  return value >= bad ? 'bad' : value >= warn ? 'warn' : 'ok';
}

function spark(points) {
  const svg = document.createElementNS(SVG, 'svg');
  svg.setAttribute('class', 'spark');
  svg.setAttribute('viewBox', '0 0 100 28');
  svg.setAttribute('preserveAspectRatio', 'none');
  svg.setAttribute('aria-hidden', 'true');
  if (!points || points.length < 2) return svg;
  const vals = points.map((p) => p[1]);
  const t0 = Date.parse(points[0][0]);
  const t1 = Date.parse(points[points.length - 1][0]);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const span = hi - lo || 1;
  const xy = points.map((p) => [
    t1 > t0 ? ((Date.parse(p[0]) - t0) / (t1 - t0)) * 100 : 0,
    26 - ((p[1] - lo) / span) * 22,
  ]);
  const line = xy.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`).join(' ');
  const area = document.createElementNS(SVG, 'path');
  area.setAttribute('class', 'area');
  area.setAttribute('d', `${line} L100 28 L0 28Z`);
  const path = document.createElementNS(SVG, 'path');
  path.setAttribute('d', line);
  svg.append(area, path);
  return svg;
}

function bar(percent, level) {
  const i = h('i', { class: level === 'ok' ? '' : level });
  i.style.width = `${Math.max(0, Math.min(100, percent || 0))}%`;
  return h('div', { class: 'bar' }, i);
}

function value(main, unit, level = 'ok') {
  return h('div', { class: `v ${level === 'ok' ? '' : level}` }, main, unit ? h('small', { text: unit }) : null);
}

function card(label, ...body) {
  return h('div', { class: 'card' }, h('div', { class: 'k', text: label }), ...body);
}

function healthCards(d) {
  const s = d.snapshot;
  const th = d.thresholds;
  const up = s.uptime_s || 0;
  const days = Math.floor(up / 86400), hours = Math.floor((up % 86400) / 3600);
  const mem = s.memory || {};
  const root = (s.disks || {}).root || {};
  const backups = s.backups || [];
  const okBackups = backups.filter((b) => b.ok).length;
  const lastBackup = backups.filter((b) => b.ok).map((b) => b.ended_at).filter(Boolean).sort().pop();
  const stick = (s.disks || {}).backup;
  const growth = d.disk_root_growth_7d;
  const thr = s.throttled || {};
  const tempLevel = lvl('temp', s.temp_c, th);

  return h('section', { class: 'grid health' },
    card('Uptime', value(String(days), ' d ', 'ok'), h('div', { class: 'note', text: `${hours} h · since ${localTime(s.boot_at, true)}` })),
    card('CPU', value(s.cpu_percent === null ? '?' : String(Math.round(s.cpu_percent)), ' %'),
      spark(d.series.cpu), h('div', { class: 'note', text: s.load ? `Load ${s.load.map((x) => x.toFixed(2)).join(' · ')}` : '' })),
    card('Memory', value(mem.used ? bytes(mem.used).split(' ')[0] : '?', ` / ${bytes(mem.total)}`, lvl('mem', mem.percent, th)),
      bar(mem.percent, lvl('mem', mem.percent, th)),
      h('div', { class: 'note', text: mem.swap_total ? `Swap ${mem.swap_percent ?? 0} %` : 'No swap' })),
    card('SD card', value(root.percent === undefined || root.percent === null ? '?' : String(Math.round(root.percent)), ' %', lvl('disk', root.percent, th)),
      bar(root.percent, lvl('disk', root.percent, th)),
      h('div', { class: 'note', text: `${bytes(root.free)} free${growth !== null && growth !== undefined ? ` · ${growth >= 0 ? '+' : ''}${bytes(growth)} in 7 d` : ''}` })),
    card('Temperature', value(s.temp_c === null ? '?' : String(Math.round(s.temp_c)), ' °C', tempLevel),
      spark(d.series.temp),
      h('div', { class: 'note', text: !thr.known ? 'Throttling: unknown' : thr.now.length ? `Throttling: ${thr.now.join(', ')}` : 'No throttling' })),
    card('Last backup', value(lastBackup ? localTime(lastBackup) : '—', ''),
      h('div', { class: 'note', text: `${okBackups} of ${backups.length} jobs OK${stick && stick.percent !== undefined && stick.percent !== null ? ` · stick ${Math.round(stick.percent)} % used` : ''}` })),
  );
}

function banner(d) {
  const n = d.attention.length;
  const cls = d.status === 'bad' ? 'bad' : d.status === 'warn' ? 'warn' : 'ok';
  const head = cls === 'ok' ? 'Healthy, nothing needs a look'
    : cls === 'bad' ? `${n} ${n === 1 ? 'thing needs' : 'things need'} attention`
      : `Healthy, ${n} ${n === 1 ? 'thing needs' : 'things need'} a look`;
  const counts = {};
  for (const i of d.attention) counts[i.area] = (counts[i.area] || 0) + 1;
  const sub = Object.entries(counts).map(([a, c]) => `${a} ${c}`).join(" · ");
  return h('div', { class: `banner ${cls}` },
    h('div', { class: 'big', text: cls === 'ok' ? '✓' : '!' }),
    h('div', {}, h('b', { text: head }), sub ? h('div', { class: 'sub', text: sub }) : null));
}

function attentionCard(items) {
  const pill = { Services: 'p-bad', Backup: 'p-warn', Disk: 'p-warn', Pi: 'p-warn', Databases: 'p-warn' };
  return h('div', { class: 'card attn span2' },
    h('div', { class: 'area-h' }, h('h2', { text: 'Needs a look' }), h('span', { class: `pill ${items.length ? 'p-warn' : 'p-ok'}`, text: String(items.length) }),
      items.length ? h('span', { class: 'more muted', text: 'click an item for what to do' }) : null),
    items.length
      ? h('div', { class: 'rows' }, items.map((i) => guideItem(i, [
        h('span', { class: `s ${i.level}` }),
        h('div', {}, h('div', { class: 'nm', text: i.title }), i.why ? h('div', { class: 'why', text: i.why }) : null),
        h('span', { class: 'r' }, h('span', { class: `pill ${i.level === 'bad' ? 'p-bad' : i.level === 'info' ? 'p-info' : pill[i.area] || 'p-warn'}`, text: i.area }))])))
      : h('p', { class: 'muted', text: 'Nothing right now.' }));
}

function tile(title, unit, page) {
  return h('div', { class: 'card' },
    h('div', { class: 'area-h' }, h('h2', { text: title }), h('a', { class: 'more', href: `#/${page}`, text: 'Open ›' })),
    h('p', { class: 'later', text: unit.startsWith('S') ? `Arrives with ${unit}.` : `Waiting for ${unit}.` }));
}

function servicesTile(sv) {
  if (!sv) return tile('Services', 'the first services collection', 'services');
  const c = sv.counts;
  const dot = (u) => (u.active === 'failed' ? 'bad' : u.restarts_24h ? 'warn' : 'ok');
  return h('div', { class: 'card' },
    h('div', { class: 'area-h' }, h('h2', { text: 'Services' }), h('a', { class: 'more', href: '#/services', text: 'All ›' })),
    h('div', { class: 'counts' },
      h('span', {}, h('b', { text: String(c.running) }), 'running'),
      h('span', {}, h('b', { text: String(c.failed) }), 'failed'),
      h('span', {}, h('b', { text: String(c.restarts_24h) }), 'restarts 24 h')),
    h('div', { class: 'rows' }, sv.top.map((u) => h('div', { class: 'row' },
      h('span', { class: `s ${dot(u)}` }), h('span', { class: 'nm', text: u.name }),
      h('span', { class: 'r' }, u.active === 'failed' ? h('span', { class: 'pill p-bad', text: 'failed' })
        : u.restarts_24h ? h('span', { class: 'pill p-warn', text: `${u.restarts_24h} restarts` })
          : h('span', { class: 'meta hide-s', text: since(u.since) }))))));
}

const dbLevel = (d) => (!d.problems.length ? 'ok'
  : d.problems.some((p) => /^(file missing|integrity|cannot read)/.test(p)) ? 'bad' : 'warn');

function databasesTile(db) {
  if (!db) return tile('Databases', 'the first databases reading', 'databases');
  const c = db.counts;
  return h('div', { class: 'card' },
    h('div', { class: 'area-h' }, h('h2', { text: 'Databases' }), h('a', { class: 'more', href: '#/databases', text: 'All ›' })),
    h('div', { class: 'counts' },
      h('span', {}, h('b', { text: String(c.databases) }), 'listed'),
      h('span', {}, h('b', { text: bytes(c.size) }), 'in total'),
      h('span', {}, h('b', { text: String(c.problems) }), 'need a look')),
    h('div', { class: 'rows' }, db.top.map((d) => h('div', { class: 'row' },
      h('span', { class: `s ${dbLevel(d)}` }), h('span', { class: 'nm', text: d.name }), d.new ? h('span', { class: 'pill p-info', text: 'new' }) : null,
      h('span', { class: 'r' }, d.problems.length ? h('span', { class: `pill p-${dbLevel(d)}`, text: d.problems[0] })
        : h('span', { class: 'meta hide-s', text: bytes(d.size) }))))));
}

const appLevel = (a) => (a.problems.some((p) => p.level === 'bad') ? 'bad' : a.problems.length ? 'warn' : 'ok');

function appsTile(ap) {
  if (!ap) return tile('Apps', 'the first apps reading', 'apps');
  const c = ap.counts;
  return h('div', { class: 'card' },
    h('div', { class: 'area-h' }, h('h2', { text: 'Apps' }), h('a', { class: 'more', href: '#/apps', text: 'All ›' })),
    h('div', { class: 'counts' },
      h('span', {}, h('b', { text: String(c.running) }), `of ${c.apps} running`),
      h('span', {}, h('b', { text: String(c.deploys_7d) }), 'deploys 7 d'),
      h('span', {}, h('b', { text: String(c.problems) }), 'need a look')),
    h('div', { class: 'rows' }, ap.top.map((a) => h('div', { class: 'row' },
      h('span', { class: `s ${appLevel(a)}` }), h('span', { class: 'nm', text: a.name }),
      h('span', { class: 'r' }, a.problems.length ? h('span', { class: `pill p-${appLevel(a)}`, text: a.problems[0].text })
        : h('span', { class: 'meta hide-s mono', text: a.version || '' }))))));
}

const KIND_TAG = { funnel: ['t-pub', 'funnel'], cloudflare: ['t-pub', 'cloudflare'], quick: ['t-pub', 'quick tunnel'], tailnet: ['t-tail', 'tailnet'], lan: ['t-lan', 'LAN'] };

function exposureTile(nw) {
  if (!nw) return tile('Exposure', 'the first network reading', 'network');
  const c = nw.counts;
  const lvl = (e) => (e.new || e.level === 'bad' ? 'bad' : e.level === 'warn' || e.answer === 'warn' || e.answer === 'bad' ? 'warn' : 'ok');
  return h('div', { class: `card ${c.public_new ? 'alarm' : ''}` },
    h('div', { class: 'area-h' }, h('h2', { text: 'Exposure' }), h('a', { class: 'more', href: '#/network', text: 'All ›' })),
    h('div', { class: 'counts' },
      h('span', { class: c.public_new ? 'bad' : '' }, h('b', { text: String(c.public) }), c.public_new ? `public · ${c.public_new} new` : 'public'),
      h('span', {}, h('b', { text: String(c.lan) }), 'on the LAN'),
      h('span', {}, h('b', { text: String(c.tailnet) }), 'tailnet')),
    h('div', { class: 'rows' }, nw.top.map((e) => {
      const [cls, label] = KIND_TAG[e.kind] || KIND_TAG.lan;
      return h('div', { class: 'row' },
        h('span', { class: `s ${lvl(e)}` }), h('span', { class: `tag ${cls}`, text: label }), h('span', { class: 'nm mono', text: e.entry }),
        e.new ? h('span', { class: 'pill p-bad', text: 'new' }) : null,
        h('span', { class: 'r' }, h('span', { class: 'meta hide-s', text: e.app || '' })));
    })));
}

function logsTile(lg) {
  if (!lg) return tile('Latest errors', 'the first logs reading', 'logs');
  const c = lg.counts;
  return h('div', { class: 'card' },
    h('div', { class: 'area-h' }, h('h2', { text: 'Latest errors' }), h('a', { class: 'more', href: '#/logs', text: 'Logs ›' })),
    h('div', { class: 'counts' },
      h('span', { class: c.errors ? 'bad' : '' }, h('b', { text: String(c.errors) }), (c.limit || []).length ? 'errors 24 h · lower bound' : 'errors 24 h'),
      h('span', {}, h('b', { text: String(c.warnings) }), 'warnings'),
      h('span', {}, h('b', { text: String(c.own_apps_with_errors.length) }), 'apps with errors')),
    lg.top.length ? h('div', { class: 'rows' }, lg.top.map((g) => h('div', { class: 'row' },
      h('span', { class: `s ${g.level === 'err' ? 'bad' : 'warn'}` }),
      h('div', { class: 'grow' }, h('div', { class: 'nm', text: [g.unit, g.user_unit].filter(Boolean).map((u) => u.replace(/\.service$/, '')).join(' · ') }),
        h('div', { class: 'meta mono', text: `${g.last_seen ? localTime(g.last_seen) : '?'} · ${g.message}${g.n24 > 1 ? ` (×${g.n24})` : ''}`, title: g.message })),
      g.new ? h('span', { class: 'r' }, h('span', { class: 'pill p-info', text: 'new' })) : null)))
      : h('p', { class: 'muted', text: 'No error or warning in the last 24 hours.' }));
}

function fresh(d) {
  const age = d.age_s ?? Infinity;
  els.fresh().hidden = false;
  els.dot().className = `dot ${age > 3600 ? 'bad' : age > 900 ? 'warn' : ''}`;
  els.text().textContent = d.taken_at ? `Snapshot ${ago(age)}` : 'No snapshot yet';
  const host = d.snapshot && d.snapshot.host;
  els.host().hidden = !host;
  if (host) els.host().textContent = [host.name, host.os, host.machine].filter(Boolean).join(' · ');
}

let last = null;

function draw(d) {
  last = d;
  if (!view) return;
  view.replaceChildren();
  fresh(d);
  if (d.logs) setLogsBadge(d.logs.counts.error_groups);
  if (!d.snapshot) {
    view.append(h('div', { class: 'card empty' }, h('h2', { text: 'No data yet' }),
      h('p', { class: 'muted', text: 'The first collection runs a few seconds after start. Press Refresh.' })));
    return;
  }
  view.append(
    banner(d),
    healthCards(d),
    h('section', { class: 'grid areas' },
      attentionCard(d.attention),
      exposureTile(d.network),
      servicesTile(d.services),
      appsTile(d.apps),
      databasesTile(d.databases),
      logsTile(d.logs)),
  );
}

async function load() {
  try { draw(await api.get('/api/overview')); } catch (e) { if (view) view.replaceChildren(h('div', { class: 'card empty' }, h('h2', { text: 'Could not load' }), h('p', { class: 'muted', text: e.message }))); }
}

export const overview = {
  title: 'Overview',
  subtitle: 'health of the Pi and what needs a look',
  async render(v) {
    view = v;
    els.refresh().hidden = false;
    await load();
    clearInterval(pollTimer);
    pollTimer = setInterval(load, 60000);
  },
  async refresh() {
    const b = els.refresh();
    b.disabled = true;
    try { draw(await api.post('/api/refresh', {})); } catch { await load(); }
    b.disabled = false;
  },
  actions: {
    guide(el) { if (guideActions.guide(el) && last) draw(last); },
    copycmd(el) { guideActions.copycmd(el); },
  },
  leave() {
    clearInterval(pollTimer);
    view = null;
    for (const k of ['host', 'fresh', 'refresh']) els[k]().hidden = true;
  },
};
