// Handbook page (AG-1, mock 10, D76 to D84): what runs on this Pi and how a new app joins it, written by the
// server from the latest readings. The server sends structured blocks; this page never parses Markdown or HTML.
import { api } from './api.js';
import { h } from './dom.js';
import { localTime } from './util.js';

let view = null;
let doc = null;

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

function draw() {
  if (!view) return;
  view.replaceChildren();
  if (!doc) return;
  const secs = doc.sections;
  const reads = secs.map((s) => s.as_of).filter(Boolean).sort();
  const span = reads.length ? `${localTime(reads[0])} to ${localTime(reads[reads.length - 1])}` : 'no reading yet';
  const toc = h('nav', { class: 'toc', 'aria-label': 'Contents' }, h('div', { class: 'th', text: 'Contents' }),
    secs.map((s, i) => h('a', { href: `#/handbook`, 'data-act': 'go', 'data-sec': s.id },
      h('span', { text: `${i + 1}. ${s.title}` }), s.count !== null && s.count !== undefined ? h('em', { text: String(s.count) }) : null)));
  const pick = h('select', { class: 'tocsel', 'aria-label': 'Go to section' }, secs.map((s, i) => h('option', { value: s.id, text: `${i + 1}. ${s.title}` })));
  pick.addEventListener('change', () => go(pick.value));
  view.append(h('div', { class: 'tabbody hbbox' },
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
  try { doc = await api.get('/api/handbook'); draw(); } catch (e) {
    if (view) view.replaceChildren(h('div', { class: 'card empty' }, h('h2', { text: 'Could not load' }), h('p', { class: 'muted', text: e.message })));
  }
}

export const handbook = {
  title: 'Handbook',
  subtitle: 'what runs on this Pi and how a new app joins it, written from the latest readings',
  async render(v) {
    view = v;
    document.getElementById('refresh').hidden = false;
    await load();
  },
  refresh() { return load(); },
  actions: {
    go(el) { go(el.dataset.sec); },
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
