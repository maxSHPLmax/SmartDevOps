// PROJ-1 (D132 to D138, mocks 15 and 17): Projects, Where to continue and Handovers, read from GitHub by the board.
// Three pages in the group Projects (NAV-1). The board only shows what is pushed; nothing here changes anything.
import { api } from './api.js';
import { h } from './dom.js';
import { guideItem, pageMarks } from './guide.js';
import { dataTable } from './table.js';
import { viewButtons } from './tabs.js';
import { ago, fresh, localTime } from './util.js';

let view = null;
let data = null;            // /api/projects
let hdata = null;           // /api/handovers
let selected = null;        // project key, `owner/name`
let query = '';
let hfilter = 'all';
let hquery = '';
let hsel = null;            // 'repo|file'
let reading = false;        // phone: reading view instead of the list
let timer = null;
const bodies = new Map();   // full texts fetched on request

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const PILL = { now: 'p-bad', soon: 'p-warn', fine: 'p-ok', info: 'p-mute' };
const VERDICT = { now: 'v-now', soon: 'v-soon', fine: 'v-fine', info: 'v-info' };

function day(text, withYear = false) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(text || '');
  return m ? `${Number(m[3])} ${MONTHS[Number(m[2]) - 1]}${withYear ? ` ${m[1]}` : ''}` : '–';
}

// With more than one owner the pages show it in small text before the name (`DMCockpit / dmcp`); with one they look as before.
function who(x, multi) {
  return multi ? [h('span', { class: 'own', text: `${x.owner} / ` }), x.name] : [x.name];
}

function ext(href, text) {
  return h('a', { href, target: '_blank', rel: 'noopener noreferrer', text });
}

function kpi(label, value, note, level = '') {
  return h('div', { class: 'card' }, h('div', { class: 'k', text: label }),
    h('div', { class: `v ${level}`, text: String(value) }), h('div', { class: 'note', text: note, title: note }));
}

function stamp(d) {
  const f = document.getElementById('fresh');
  document.getElementById('refresh').hidden = !d || d.off;
  if (!d || d.off || !d.taken_at) { f.hidden = true; return; }
  fresh({ age_s: d.age_s, taken_at: d.taken_at }, 3600, 7200);
  document.getElementById('fresh-text').textContent = `GitHub read ${ago(d.age_s)}`;
}

function offCard(d) {
  return h('div', { class: 'card empty' }, h('h2', { text: d.notice ? d.notice.text : 'Projects off' }),
    h('p', { class: 'muted', text: 'Put SDO_GITHUB_OWNER (your GitHub account name; several accounts or organizations separated by commas) in /etc/smartdevops/smartdevops.env on the Pi, add a read-only token for private repositories (SDO_GITHUB_TOKEN for the first owner, SDO_GITHUB_TOKEN_<LOGIN> for any owner), and restart the board. The README has the steps.' }));
}

// One banner per owner with a problem (D141), then a quiet one for a token that expires soon.
function notice(d) {
  const list = d.notices && d.notices.length ? d.notices : (d.notice && !d.off ? [{ ...d.notice, level: 'warn' }] : []);
  if (!list.length) return null;
  const stored = d.projects && d.projects.length ? ' The list below is what the board read before.' : '';
  return h('div', { class: 'notices' }, list.map((n) => (n.level === 'quiet'
    ? h('div', { class: 'banner quiet' }, h('span', { text: n.text }))
    : h('div', { class: 'banner warn' }, h('b', { text: n.text }), h('span', { text: stored })))));
}

function copyText(text, done) {
  const fallback = () => {
    const t = h('textarea', { 'aria-hidden': 'true', class: 'offscreen' });
    t.value = text;
    document.body.append(t);
    t.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch { ok = false; }
    t.remove();
    done(ok);
  };
  if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(() => done(true)).catch(fallback);
  else fallback();
}

const actionsShared = {
  copyprompt(el) {
    const note = el.parentNode.querySelector('.copied');
    copyText(el.dataset.text || '', (ok) => { if (note) note.textContent = ok ? 'Copied ✓' : 'Could not copy: select the text and copy it'; });
  },
};

function listOf(items, empty = 'not in this handover') {
  return items && items.length ? h('ul', {}, items.map((x) => h('li', { text: x }))) : h('p', { class: 'dim', text: empty });
}

function promptBox(prompt, file, text) {
  if (!prompt) return h('p', { class: 'note pad', text: 'This handover has no prompt block.' });
  return h('div', { class: 'prompt' }, h('pre', { text: prompt }),
    h('div', { class: 'pbar' }, h('button', { class: 'btn primary sm', type: 'button', 'data-act': 'copyprompt', 'data-text': prompt }, text || 'Copy prompt'),
      h('span', { class: 'copied' }), h('span', { class: 'spacer' }), h('span', { class: 'dim', text: `from docs/handover/${file}` })));
}

// ---- Projects -------------------------------------------------------------------------------

const verdictOf = (p) => (p.marks[0] && p.marks[0].guide && p.marks[0].guide.serious) || null;

function tag(p) { return h('span', { class: `tag ${p.private ? 't-priv' : 't-pub'}`, text: p.private ? 'private' : 'public' }); }
const statePill = (p) => h('span', { class: `pill ${PILL[p.pill.level] || 'p-mute'}`, text: p.pill.label });
const openWork = (p) => (p.unmerged.length ? `${p.unmerged.length} unit ${p.unmerged.length === 1 ? 'branch' : 'branches'}` : '0 branches');

const COLUMNS = [
  { key: 'name', label: 'Project', width: 180, always: true, cell: (p) => h('b', {}, who(p, data && data.multi)) },
  { key: 'vis', label: 'Repo', width: 82, cell: tag },
  { key: 'push', label: 'Last push', width: 85, cell: (p) => day(p.pushed_at) },
  { key: 'handover', label: 'Handover', width: 100, cell: (p) => (p.latest ? day(p.latest.date) : h('span', { class: 'dim', text: 'no handover' })) },
  { key: 'open', label: 'Open work', width: 115, cell: (p) => `${openWork(p)}${p.open_prs ? ` · ${p.open_prs} PR` : ''}` },
  { key: 'state', label: 'State', width: 125, cell: statePill },
];

function matchesProject(p) {
  return !query || p.repo.toLowerCase().includes(query) || (p.description || '').toLowerCase().includes(query);   // the key holds the owner
}

function cards(list) {
  return h('div', { class: 'cards-s' }, list.map((p) => h('div', { class: `mrow ${p.repo === selected ? 'sel' : ''}`, 'data-act': 'select', 'data-key': p.repo },
    h('div', { class: 'l1' }, who(p, data.multi), h('span', { class: 'r' }, statePill(p))),
    h('div', { class: 'l2', text: `${p.private ? 'private' : 'public'} · pushed ${day(p.pushed_at)}${p.latest ? ` · handover ${day(p.latest.date)}` : ''}` }))));
}

function detail(p) {
  if (!p) return h('aside', { class: 'panel detail' }, h('p', { class: 'note', text: 'Select a project.' }));
  const kv = (k, v) => [h('dt', { text: k }), h('dd', {}, v === null || v === undefined || v === '' ? '—' : v)];
  const v = verdictOf(p);
  const latest = p.latest;
  const s = latest ? latest.sections : {};
  const open = p.unmerged.length ? `${openWork(p)} built, not merged: ${p.unmerged.join(', ')}` : 'no unit branches';
  return h('aside', { class: 'panel detail pdetail' },
    h('div', { class: 'ph' }, h('h3', {}, who(p, data.multi)), h('span', { class: 'r' }, statePill(p))),
    h('dl', { class: 'kv' },
      kv('What it is', p.what || p.description),
      kv('Branch', h('span', { class: 'mono', text: `${p.default_branch} · pushed ${day(p.pushed_at)}` })),
      kv('Open work', `${open}${p.open_prs ? `, ${p.open_prs} open pull request${p.open_prs === 1 ? '' : 's'}` : ', no open pull requests'}`),
      kv('Units', p.units === null || p.units === undefined ? 'no queue file found' : `${p.units} in the queue`),
      kv('On GitHub', ext(p.github, 'Open the repository ↗'))),
    v ? h('div', { class: `verdict ${VERDICT[v.level] || 'v-info'}` }, h('b', { text: `Is it serious? ${v.label}.` }), h('span', { text: v.text })) : null,
    latest ? [
      h('div', { class: 'psec' }, h('h4', { text: `State (from the latest handover, ${day(latest.date, true)})` }), listOf(s.state)),
      h('div', { class: 'psec' }, h('h4', { text: 'Open items' }), listOf(s.items)),
      h('div', { class: 'psec' }, h('h4', { text: 'Next step' }), listOf(s.next)),
      h('div', { class: 'psec' }, h('h4', { text: 'Continue from scratch' }),
        h('p', { class: 'dim', text: 'Paste this into a new chat in the project folder. It is the prompt written at the end of the last chat.' })),
      promptBox(latest.prompt, latest.file),
      h('div', { class: 'foot' }, ext(latest.url, 'Open the handover on GitHub ↗')),
    ] : h('div', { class: 'psec' }, h('p', { class: 'dim', text: p.state === 'unread' ? 'The board has not read this project yet.' : 'No handover found in docs/handover/, so there is no prompt to copy.' })),
    h('div', { class: 'psec' }, h('h4', { text: 'What the board saw and what to do' }),
      p.marks.map((m) => guideItem(m, [h('span', { class: `s ${m.level === 'now' ? 'bad' : m.level === 'soon' ? 'warn' : 'mute'}` }),
        h('div', {}, h('div', { class: 'nm', text: m.label }))], 'gmark'))));
}

function drawProjects() {
  if (!view) return;
  view.replaceChildren();
  if (!data) return;
  if (data.off) { view.append(offCard(data)); return; }
  const c = data.counts;
  const list = data.projects.filter(matchesProject);
  if (!selected || !data.projects.some((p) => p.repo === selected)) {
    selected = (data.projects.find((p) => p.state.startsWith('proj-') && p.pill.level === 'soon') || data.projects[0] || {}).repo || null;
  }
  const cur = data.projects.find((p) => p.repo === selected);
  view.append(...[
    h('section', { class: 'kpis' },
      kpi('Projects', c.projects, c.hidden ? `${c.projects} shown, ${c.hidden} hidden by you` : (data.multi ? `${data.owners.length} owners on GitHub` : 'your GitHub repositories')),
      kpi('Handover is current', c.current, 'newer than its last push'),
      kpi('Need a look', c.look_soon, 'old handover or unmerged work', c.look_soon ? 'warn' : ''),
      kpi('Open unit branches', c.branches, 'built, not yet merged'),
      kpi('Access', 'read-only ✓', data.multi ? `${data.tokens.set} of ${data.tokens.of} tokens set · never shown`
        : data.has_access ? 'token: set · never shown' : 'no token: public repositories only')),
    notice(data),
    h('div', { class: 'tabbody' },
      h('div', { class: 'tbar' }, h('span', { text: 'Read from GitHub every 15 min · shows what is pushed, not what is only on a PC' }), h('span', { class: 'spacer' }),
        h('input', { class: 'search', id: 'proj-q', placeholder: 'Search projects', 'aria-label': 'Search projects', value: query })),
      pageMarks(data),
      data.projects.length ? h('div', { class: 'split psplit' },
        h('div', {},
          dataTable('projects', { columns: COLUMNS, rows: list, rowKey: (p) => p.repo, selected }),
          cards(list),
          list.length ? null : h('p', { class: 'note', text: 'No project matches.' }),
          h('div', { class: 'tfoot' }, h('span', { text: c.hidden ? `Hidden by you: ${c.hidden} ${c.hidden === 1 ? 'repository' : 'repositories'} (deny-list in the env file). Forks and archived repositories are skipped.`
            : 'Forks and archived repositories are skipped.' }))),
        detail(cur))
        : h('p', { class: 'note pad', text: data.notice ? 'Nothing read yet.' : 'No project found yet. The first reading happens a minute after the board starts; Refresh asks for one now.' })),
  ].filter(Boolean));
  const q = document.getElementById('proj-q');
  if (q) {
    q.addEventListener('input', (e) => {
      query = e.target.value.toLowerCase();
      const pos = e.target.selectionStart;
      drawProjects();
      const n = document.getElementById('proj-q');
      n.focus();
      n.setSelectionRange(pos, pos);
    });
  }
}

// ---- Where to continue ----------------------------------------------------------------------

function drawContinue() {
  if (!view) return;
  view.replaceChildren();
  if (!data) return;
  if (data.off) { view.append(offCard(data)); return; }
  view.append(...[
    notice(data),
    h('div', { class: 'tabbody' },
      h('div', { class: 'tbar' }, h('span', { text: "Each project's “Next step”, newest activity first. Close the chats, open this, pick one." })),
      pageMarks(data),
      h('div', { class: 'resume' }, data.projects.length ? data.projects.map((p) => {
        const next = p.latest && p.latest.sections.next && p.latest.sections.next.length ? p.latest.sections.next.join(' ') : null;
        return h('div', { class: 'it' },
          h('a', { class: 'nm', href: '#/projects', 'data-act': 'open', 'data-key': p.repo }, h('b', {}, who(p, data.multi))),
          next ? h('span', { text: next }) : h('span', { class: 'dim', text: p.latest ? 'The latest handover has no next step.' : 'no handover found. Write one at the end of the next chat.' }),
          h('span', { class: 'r', text: p.latest ? `handover ${day(p.latest.date)}` : '–' }));
      }) : h('p', { class: 'note', text: 'No project read yet.' }))),
  ].filter(Boolean));
}

// ---- Handovers ------------------------------------------------------------------------------

const hkey = (x) => `${x.repo}|${x.file}`;

// A project's name in the filter: `owner/name` only when two owners have a project of that name.
function filterLabel(pr) {
  const clash = hdata.projects.filter((q) => q.name === pr.name).length > 1;
  return clash ? `${pr.owner}/${pr.name}` : pr.name;
}

function handoverList() {
  const all = hdata.handovers;
  return all.filter((x) => hfilter === 'all' || x.repo === hfilter);
}

function readPane(x) {
  if (!x) return h('div', { class: 'panel hread' }, h('p', { class: 'note pad', text: 'Select a handover.' }));
  const s = x.sections || {};
  const full = bodies.get(hkey(x));
  return h('div', { class: 'panel hread' },
    h('button', { class: 'btn sm back', type: 'button', 'data-act': 'hback' }, '← List'),
    h('div', { class: 'ph' }, h('span', {}, who(x, hdata.multi), ` · ${day(x.date, true)}`),
      h('span', { class: 'r' }, h('span', { class: `pill ${x.latest ? 'p-info' : 'p-mute'}`, text: x.latest ? 'latest' : 'older' }))),
    h('div', { class: 'meta' }, h('span', {}, 'File ', h('span', { class: 'mono', text: `docs/handover/${x.file}` })), x.title ? h('span', { text: x.title }) : null),
    x.note ? h('div', { class: 'hnote' }, h('b', { text: 'Is it serious? Look soon. ' }), x.note) : null,
    h('div', { class: 'psec' }, h('h4', { text: 'State' }), listOf(s.state)),
    h('div', { class: 'psec' }, h('h4', { text: 'Decisions since the last handover' }), listOf(s.decisions)),
    h('div', { class: 'psec' }, h('h4', { text: 'Open items' }), listOf(s.items)),
    h('div', { class: 'psec' }, h('h4', { text: 'Next step' }), listOf(s.next)),
    h('div', { class: 'psec' }, h('h4', { text: 'Continue from scratch' }), h('p', { class: 'dim', text: 'Paste into a new chat in the project folder.' })),
    promptBox(x.prompt, x.file),
    h('div', { class: 'psec' },
      h('div', { class: 'hfoot' },
        h('button', { class: 'linkbtn', type: 'button', 'data-act': 'fulltext' }, full === undefined ? 'Show full text' : 'Hide full text'),
        h('span', { class: 'spacer' }), ext(x.url, 'Open on GitHub ↗')),
      full ? h('pre', { class: 'fulltext', text: full }) : null));
}

function drawHandovers() {
  if (!view) return;
  view.replaceChildren();
  if (!hdata) return;
  if (hdata.off) { view.append(offCard(hdata)); return; }
  const list = handoverList();
  if (!hsel || !hdata.handovers.some((x) => hkey(x) === hsel)) hsel = list[0] ? hkey(list[0]) : null;
  const cur = hdata.handovers.find((x) => hkey(x) === hsel);
  const names = hdata.projects;
  const count = (k) => hdata.handovers.filter((x) => x.repo === k).length;
  view.append(...[
    notice(hdata),
    h('div', { class: 'hfilters' },
      viewButtons([{ key: 'all', label: 'All', count: hdata.handovers.length }, ...names.map((n) => ({ key: n.repo, label: filterLabel(n), count: count(n.repo) }))], hfilter),
      h('input', { class: 'search', id: 'hv-q', placeholder: 'Search handovers', 'aria-label': 'Search handovers', value: hquery })),
    pageMarks(hdata),
    h('div', { class: `hsplit ${reading ? 'reading' : ''}` },
      h('div', { class: 'panel hlist' }, h('div', { class: 'ph' }, h('span', { text: `${list.length} handover${list.length === 1 ? '' : 's'}` }), h('span', { class: 'r', text: 'newest first' })),
        list.length ? list.map((x) => h('div', { class: `hrow ${hkey(x) === hsel ? 'sel' : ''}`, 'data-act': 'hselect', 'data-key': hkey(x), role: 'button', tabindex: '0' },
          h('div', { class: 'l1' }, who(x, hdata.multi), x.latest ? h('span', { class: 'pill p-info', text: 'latest' }) : null, h('span', { class: 'r', text: day(x.date, true) })),
          h('div', { class: 'l2', text: x.title || x.file })))
          : h('p', { class: 'note pad', text: hquery ? 'No handover matches the search.' : 'No handover read yet.' })),
      readPane(cur)),
  ].filter(Boolean));
  const q = document.getElementById('hv-q');
  if (q) {
    q.addEventListener('input', (e) => {
      hquery = e.target.value;
      clearTimeout(q._t);
      q._t = setTimeout(async () => {
        await loadHandovers();
        const n = document.getElementById('hv-q');
        if (n) { n.focus(); n.setSelectionRange(n.value.length, n.value.length); }
      }, 250);
    });
  }
}

// ---- loading and the three pages ------------------------------------------------------------

async function loadProjects(draw) {
  try { data = await api.get('/api/projects'); stamp(data); draw(); } catch (e) { fail(e); }
}

async function loadHandovers() {
  try {
    hdata = await api.get(`/api/handovers${hquery ? `?q=${encodeURIComponent(hquery)}` : ''}`);
    stamp(hdata);
    drawHandovers();
  } catch (e) { fail(e); }
}

function fail(e) {
  if (view) view.replaceChildren(h('div', { class: 'card empty' }, h('h2', { text: 'Could not load' }), h('p', { class: 'muted', text: e.message })));
}

function pageOf(config) {
  return {
    title: config.title,
    subtitle: config.subtitle,
    path: config.path,
    redraw() { config.draw(); },
    async render(v) {
      view = v;
      document.getElementById('refresh').hidden = false;
      await config.load();
      clearInterval(timer);
      timer = setInterval(config.load, 60000);
    },
    async refresh() {
      const b = document.getElementById('refresh');
      b.disabled = true;
      try { await api.post('/api/refresh', {}); } catch { /* shown by load */ }
      await config.load();
      b.disabled = false;
      setTimeout(() => { if (view) config.load(); }, 6000);       // the GitHub reading runs in the background
    },
    actions: { ...actionsShared, ...config.actions },
    leave() {
      view = null;
      clearInterval(timer);
      for (const id of ['host', 'fresh', 'refresh']) document.getElementById(id).hidden = true;
    },
  };
}

export const projects = pageOf({
  title: 'Projects', subtitle: 'your GitHub repositories, their latest handover and where to continue', path: '',
  draw: drawProjects, load: () => loadProjects(drawProjects),
  actions: {
    select(el) {
      selected = el.dataset.key;
      drawProjects();
      if (window.matchMedia('(max-width:760px)').matches) document.querySelector('.pdetail').scrollIntoView({ block: 'start' });
    },
  },
});

export const continuePage = pageOf({
  title: 'Where to continue', subtitle: "each project's next step", path: 'projects/continue',
  draw: drawContinue, load: () => loadProjects(drawContinue),
  actions: { open(el) { selected = el.dataset.key; location.hash = '#/projects'; } },
});

export const handovers = pageOf({
  title: 'Handovers', subtitle: "what each project's last chats left, newest first", path: 'projects/handovers',
  draw: drawHandovers, load: loadHandovers,
  actions: {
    view(el) { hfilter = el.dataset.view; drawHandovers(); },
    hselect(el) { hsel = el.dataset.key; reading = true; drawHandovers(); window.scrollTo({ top: 0 }); },
    hback() { reading = false; drawHandovers(); },
    async fulltext() {
      const x = hdata.handovers.find((y) => hkey(y) === hsel);
      if (!x) return;
      if (bodies.has(hkey(x))) { bodies.delete(hkey(x)); drawHandovers(); return; }
      try {
        const d = await api.get(`/api/handovers?repo=${encodeURIComponent(x.repo)}&file=${encodeURIComponent(x.file)}`);
        const one = d.handovers.find((y) => hkey(y) === hkey(x));
        bodies.set(hkey(x), one && one.body ? one.body : 'No text.');
      } catch (e) { bodies.set(hkey(x), `Could not load: ${e.message}`); }
      drawHandovers();
    },
  },
});
