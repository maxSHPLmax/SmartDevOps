// Handbook page (AG-1, mock 10, D76 to D84): what runs on this Pi and how a new app joins it, written by the
// server from the latest readings. The server sends structured blocks; this page never parses Markdown or HTML.
import { api } from './api.js';
import { h } from './dom.js';
import { folderTabs } from './tabs.js';
import { localTime } from './util.js';

let view = null;
let doc = null;
let agents = null;
let tab = 'handbook';

// `code` and **bold** inside a text, as elements (no HTML parsing).
function inline(text) {
  const out = [];
  const re = /`([^`]+)`|\*\*([^*]+)\*\*/g;
  let last = 0;
  let m;
  const s = String(text ?? '');
  while ((m = re.exec(s)) !== null) {
    if (m.index > last) out.push(s.slice(last, m.index));
    out.push(m[1] !== undefined ? h('code', { text: m[1] }) : h('b', { text: m[2] }));
    last = re.lastIndex;
  }
  if (last < s.length) out.push(s.slice(last));
  return out;
}

function block(b) {
  if (b.h3 !== undefined) return h('h3', {}, inline(b.h3));
  if (b.p !== undefined) return h('p', {}, inline(b.p));
  if (b.note !== undefined) return h('p', { class: 'muted' }, inline(b.note));
  if (b.warn !== undefined) return h('p', { class: 'warnline' }, inline(b.warn));
  if (b.quote !== undefined) return h('div', { class: 'own' }, h('p', {}, inline(b.quote)));
  if (b.ul) return h('ul', {}, b.ul.map((x) => h('li', {}, inline(x))));
  if (b.ol) return h('ol', {}, b.ol.map((x) => h('li', {}, inline(x))));
  if (b.table) {
    const noHead = b.table.head.every((x) => !x);
    return h('div', { class: 'hbt' }, h('table', {},
      noHead ? null : h('thead', {}, h('tr', {}, b.table.head.map((x) => h('th', {}, inline(x))))),
      h('tbody', {}, b.table.rows.map((r) => h('tr', {}, r.map((c, i) => (noHead && i === 0 ? h('th', {}, inline(c)) : h('td', {}, inline(c)))))))));
  }
  return null;
}

function section(s, n) {
  return h('section', { id: `hb-${s.id}`, class: 'hbsec' },
    h('h2', { text: `${n}. ${s.title}` }),
    s.as_of ? h('p', { class: 'asof', text: `As of the reading of ${localTime(s.as_of, true)}.` }) : null,
    s.blocks.map(block));
}

function tabsBar() {
  return folderTabs([
    { key: 'handbook', label: 'Handbook', count: doc ? doc.sections.length : undefined, href: '#/handbook' },
    { key: 'agents', label: 'Agent access', count: agents ? agents.tokens.length : undefined, href: '#/handbook/agents' },
  ], tab);
}

function copyRow(text) {
  return h('div', { class: 'cmd' }, h('code', { text }), h('button', { class: 'btn', type: 'button', 'data-act': 'copytext', 'data-text': text }, 'Copy'));
}

// AG-2 (mock 11, D91, D92): how to connect an agent, the tools, the tokens and the recent calls.
function drawAgents() {
  const a = agents;
  const calls24 = a.tokens.reduce((s, t) => s + t.calls_24h, 0);
  const box = (title, right, ...body) => h('div', { class: 'agbox' }, h('div', { class: 'ph' }, h('span', { text: title }), right ? h('span', { class: 'r', text: right }) : null), ...body);
  const result = (r) => (r === 'ok' ? 'ok' : h('span', { class: 'pill p-bad', text: r }));
  view.append(tabsBar(), h('div', { class: 'tabbody' },
    h('div', { class: 'tbar' }, h('span', { text: `Read-only MCP endpoint · tailnet only · ${a.tokens.length} token${a.tokens.length === 1 ? '' : 's'} · ${calls24} calls in 24 h` })),
    h('div', { class: 'agcols' },
      h('div', {},
        box('Connect an agent', null,
          h('ol', { class: 'agsteps' },
            h('li', {}, 'On the Pi, make a token for the agent (shown once, stored only as a hash):', copyRow('sudo smartdevops-agent-token add laptop-claude')),
            h('li', {}, "On the computer where the agent runs (your user settings, never a project's .mcp.json):",
              copyRow(`claude mcp add --scope user --transport http smartdevops ${a.endpoint} --header "Authorization: Bearer <token>"`)),
            h('li', {}, 'In the new app\'s chat, ask: "Ask smartdevops which ports are free and how apps are set up on the Pi."')),
          h('p', { class: 'agwarn', text: 'The answers hold real names, ports and paths of this Pi. The endpoint is reached only over your tailnet; a token gives read access to what the Handbook shows, nothing more. Keep the token in your user settings, never in a repository.' })),
        box('Tools the agent sees', 'all read-only',
          h('table', { class: 'agt' }, h('tbody', {}, a.tools.map((t) => h('tr', {}, h('td', { class: 'mono', text: t.name }), h('td', { text: t.description }))))),
          h('p', { class: 'note pad', text: `MCP protocol versions: ${a.versions.join(', ')}.` }))),
      h('div', {},
        box('Tokens', 'add and remove on the Pi',
          a.tokens.length ? h('table', { class: 'agt' },
            h('thead', {}, h('tr', {}, h('th', { text: 'Name' }), h('th', { class: 'hide-s', text: 'Made' }), h('th', { text: 'Last used' }), h('th', { class: 'num', text: 'Calls 24 h' }))),
            h('tbody', {}, a.tokens.map((t) => h('tr', {}, h('td', {}, h('b', { text: t.name })), h('td', { class: 'hide-s', text: localTime(t.created_at, true) }),
              h('td', { text: t.last_used_at ? localTime(t.last_used_at, true) : 'never' }), h('td', { class: 'num', text: String(t.calls_24h) })))))
            : h('p', { class: 'note pad', text: 'No token yet. Make one on the Pi with the command on the left.' }),
          h('p', { class: 'note pad', text: 'Remove one: sudo smartdevops-agent-token remove <name>' })),
        box('Recent calls', null,
          a.calls.length ? h('table', { class: 'agt' },
            h('thead', {}, h('tr', {}, h('th', { text: 'When' }), h('th', { text: 'Token' }), h('th', { text: 'Tool' }), h('th', { text: 'Answer' }))),
            h('tbody', {}, a.calls.map((c) => h('tr', {}, h('td', { class: 'mono', text: localTime(c.at, true) }), h('td', { text: c.agent }),
              h('td', { class: 'mono', text: c.tool ? `${c.tool}${c.args ? ` (${c.args})` : ''}` : (c.method || '—') }), h('td', {}, result(c.result))))))
            : h('p', { class: 'note pad', text: 'No call yet.' }),
          h('p', { class: 'note pad', text: 'Kept 7 days: time, token name, tool and its argument names, never the answer.' }))))));
}

function draw() {
  if (!view) return;
  view.replaceChildren();
  if (tab === 'agents') { if (agents) drawAgents(); return; }
  if (!doc) return;
  const secs = doc.sections;
  const reads = secs.map((s) => s.as_of).filter(Boolean).sort();
  const span = reads.length ? `${localTime(reads[0])} to ${localTime(reads[reads.length - 1])}` : 'no reading yet';
  const toc = h('nav', { class: 'toc', 'aria-label': 'Contents' }, h('div', { class: 'th', text: 'Contents' }),
    secs.map((s, i) => h('a', { href: `#/handbook`, 'data-act': 'go', 'data-sec': s.id },
      h('span', { text: `${i + 1}. ${s.title}` }), s.count !== null && s.count !== undefined ? h('em', { text: String(s.count) }) : null)));
  const pick = h('select', { class: 'tocsel', 'aria-label': 'Go to section' }, secs.map((s, i) => h('option', { value: s.id, text: `${i + 1}. ${s.title}` })));
  pick.addEventListener('change', () => go(pick.value));
  view.append(tabsBar(), h('div', { class: 'tabbody' },
    h('div', { class: 'tbar' },
      h('span', { text: `Written ${localTime(doc.written_at)} from readings of ${span} · ${secs.length} sections · ${doc.lines} lines` }),
      h('span', { class: 'spacer' }),
      h('button', { class: 'btn hide-s', type: 'button', 'data-act': 'copy' }, 'Copy Markdown'),
      h('a', { class: 'btn pri', href: '/api/handbook.md', download: '' }, '⇩ Download .md')),
    h('div', { class: 'privacy' }, `⚠ ${doc.privacy}`),
    h('div', { class: 'hb' }, toc, h('div', {}, pick, h('article', { class: 'doc' }, secs.map((s, i) => section(s, i + 1)))))));
}

function go(id) {
  const el = document.getElementById(`hb-${id}`);
  if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  for (const a of document.querySelectorAll('.toc a')) a.classList.toggle('on', a.dataset.sec === id);
}

async function load() {
  try {
    if (tab === 'agents') agents = await api.get('/api/agents'); else doc = await api.get('/api/handbook');
    draw();
  } catch (e) {
    if (view) view.replaceChildren(h('div', { class: 'card empty' }, h('h2', { text: 'Could not load' }), h('p', { class: 'muted', text: e.message })));
  }
}

export const handbook = {
  title: 'Handbook',
  subtitle: 'what runs on this Pi and how a new app joins it, written from the latest readings',
  async render(v, sub) {
    view = v;
    tab = sub === 'agents' ? 'agents' : 'handbook';
    document.getElementById('refresh').hidden = false;
    await load();
  },
  route(sub) {
    tab = sub === 'agents' ? 'agents' : 'handbook';
    load();
  },
  refresh() { return load(); },
  actions: {
    go(el) { go(el.dataset.sec); },
    copytext(el) {
      if (navigator.clipboard) navigator.clipboard.writeText(el.dataset.text || '').then(() => { el.textContent = 'Copied'; }).catch(() => {});
    },
    async copy(el) {
      try {
        const r = await fetch('/api/handbook.md');
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        await navigator.clipboard.writeText(await r.text());
        el.textContent = 'Copied';
      } catch { el.textContent = 'Copy failed'; }
    },
  },
  leave() {
    view = null;
    for (const id of ['host', 'fresh', 'refresh']) document.getElementById(id).hidden = true;
  },
};
