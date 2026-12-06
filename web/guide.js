// GUIDE-1 (mock 13, D110 to D117) and GUIDE-1b (mock 14, D121 to D128): plain guidance for a "Needs a look" item
// or for a mark on any page. It opens with "Is it serious?", then what the board saw, what it means, and commands
// to check and fix with a Copy button. The board runs nothing; fixes that change the Pi say so. Technical words are
// dotted: a click (or tap) shows their explanation in place.
import { h } from './dom.js';

const open = new Set();          // items and marks opened by the owner, kept across redraws (pages poll)

export const guideId = (i) => (i.kind && i.subject ? `${i.kind}|${JSON.stringify(i.subject)}` : `${i.area}|${i.title}`);

const VERDICT = { now: 'v-now', soon: 'v-soon', fine: 'v-fine', info: 'v-info' };
const PILL = { now: 'p-bad', soon: 'p-warn', fine: 'p-ok', info: 'p-mute' };

export function seriousPill(g) {
  if (!g || !g.serious) return null;
  return h('span', { class: `pill ${PILL[g.serious.level] || 'p-mute'}`, text: g.serious.pill || g.serious.label, title: g.serious.label });
}

// Text with the guide's technical words dotted; each word is explained once per panel.
function rich(text, words, used) {
  if (!text) return [];
  const todo = (words || []).filter((w) => !used.has(w.term));
  if (!todo.length) return [text];
  const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  // whole words only, and never inside an address such as http://127.0.0.1:8000/ (same rule as guide.py)
  const rx = new RegExp(`(?<![\\w/:.-])(${todo.map((w) => esc(w.term)).join('|')})(?![\\w-]|:\\d|\\.\\w)`, 'i');
  const out = [];
  let rest = text;
  for (;;) {
    const m = rx.exec(rest);
    if (!m) break;
    const w = todo.find((x) => x.term.toLowerCase() === m[1].toLowerCase() && !used.has(x.term));
    if (!w) { out.push(rest.slice(0, m.index + m[1].length)); rest = rest.slice(m.index + m[1].length); continue; }
    used.add(w.term);
    out.push(rest.slice(0, m.index),
      h('span', { class: 'word', 'data-act': 'word', role: 'button', tabindex: '0', title: w.text, text: m[1] }),
      h('span', { class: 'wexp', hidden: true, text: ` (${w.text.replace(/\.$/, '')})` }));
    rest = rest.slice(m.index + m[1].length);
  }
  out.push(rest);
  return out;
}

function cmdRow(c, fixRow, words, used) {
  return [
    h('div', { class: 'gcmd' },
      h('span', { class: 'where', text: c.where === 'pc' ? 'PC' : 'Pi', title: c.where === 'pc' ? 'Run on your PC (PowerShell), in the project folder' : 'Run on the Pi' }),
      h('code', { text: c.cmd }),
      h('button', { class: 'btn sm', type: 'button', 'data-act': 'copycmd', 'data-text': c.cmd }, 'Copy')),
    fixRow && c.changes ? h('div', { class: 'gchg', text: c.cmd.includes('/etc/smartdevops/') ? "changes the Pi (only the board's own settings)" : 'changes the Pi' }) : null,
    c.note ? h('p', { class: 'gnote' }, ...rich(c.note, words, used)) : null,
  ];
}

// The guidance itself. `item` is an attention item or a mark: both carry `guide`.
export function guidePanel(item, { pageLink = true } = {}) {
  const g = item.guide;
  if (!g) {
    const page = { Services: 'services', Databases: 'databases', Apps: 'apps', Network: 'network', Logs: 'logs' }[item.area];
    return h('div', { class: 'guide' }, h('p', { class: 'gnote', text: 'No guidance yet for this item.' }),
      page ? h('a', { href: `#/${page}`, text: `Open ${item.area} ›` }) : null);
  }
  const used = new Set();
  const w = g.words || [];
  const part = (title, list, fixRows) => (list && list.length ? [h('h4', { text: title }),
    ...list.map((c) => (c.cmd ? cmdRow(c, fixRows, w, used) : h('p', {}, ...rich(c.note, w, used))))] : []);
  const s = g.serious || {};
  return h('div', { class: 'guide' },
    s.level ? h('div', { class: `verdict ${VERDICT[s.level] || 'v-info'}` },
      h('b', { text: `Is it serious? ${s.label}.` }), h('span', {}, ...rich(s.text, w, used))) : null,
    g.seen ? [h('h4', { text: 'What the board saw' }), h('p', {}, ...rich(g.seen, w, used))] : null,
    h('h4', { text: 'What it means' }), h('p', {}, ...rich(g.means, w, used)),
    g.caution ? h('div', { class: 'gcaution' }, ...rich(g.caution, w, used)) : null,
    ...part('Check', g.check, false),
    ...part(g.fix && g.fix.some((f) => f.cmd) ? 'Fix' : 'What to do', g.fix, true),
    (g.check || []).concat(g.fix || []).some((c) => c.cmd)
      ? h('p', { class: 'gnote dim', text: (g.check || []).concat(g.fix || []).filter((c) => c.cmd).every((c) => c.where === 'pc')
        ? 'The board runs nothing. Copy a command and run it in PowerShell on your PC, in the project folder. It only reads.'
        : 'The board runs nothing on the Pi. Copy a command and run it in an SSH window.' }) : null,
    pageLink && g.page && !location.hash.startsWith(`#/${g.page}`) ? h('a', { href: `#/${g.page}`, text: 'Open the page ›' }) : null);
}

// A "Needs a look" row that opens to its guidance. `head` is the row's own content; the verdict pill is added.
export function guideItem(item, head, act = 'guide') {
  const id = guideId(item);
  const isOpen = open.has(id);
  const pill = seriousPill(item.guide);
  return h('div', { class: `gitem ${isOpen ? 'open' : ''}` },
    h('div', { class: 'row grow-row', 'data-act': act, 'data-gid': id, role: 'button', tabindex: '0', 'aria-expanded': isOpen ? 'true' : 'false' },
      h('span', { class: 'chev', text: isOpen ? '▾' : '▸' }), ...head, pill ? h('span', { class: 'vpill' }, pill) : null),
    isOpen ? guidePanel(item) : null);
}

// D125: the marks of one row, for the row's detail pane; each opens straight away (mock 14).
export function markBlock(marks) {
  if (!marks || !marks.length) return null;
  return h('div', { class: 'marks' }, marks.flatMap((m) => [
    h('div', { class: 'mark' }, h('span', { class: `pill ${PILL[m.level] || 'p-mute'}`, text: m.label }),
      h('span', { class: 'muted', text: 'what this mark means' })),
    guidePanel(m, { pageLink: false })]));
}

// Marks of rows that have no detail pane (timers, copies, deploys, outside services) and the page's own marks:
// a card of rows that open like "Needs a look". `name` gives the row's name for the head.
export function marksCard(title, rows, name = () => '') {
  const list = [];
  for (const r of rows || []) for (const m of r.marks || []) list.push({ ...m, _name: name(r) });
  if (!list.length) return null;
  const sorted = list.sort((a, b) => ['now', 'soon', 'fine', 'info'].indexOf(a.level) - ['now', 'soon', 'fine', 'info'].indexOf(b.level));
  return h('div', { class: 'card markcard' },
    h('div', { class: 'area-h' }, h('h2', { text: title }), h('span', { class: 'more muted', text: 'click a mark for what it means' })),
    h('div', { class: 'rows' }, sorted.map((m) => guideItem(m, [
      h('span', { class: `s ${m.level === 'now' ? 'bad' : m.level === 'soon' ? 'warn' : 'mute'}` }),
      h('div', {}, h('div', { class: 'nm', text: m._name ? `${m._name}: ${m.label}` : m.label })),
    ], 'gmark'))));
}

// The page's own marks (a failed reading, the line limit, a tunnel that is down).
export function pageMarks(data, title = 'About this page') {
  return marksCard(title, [{ marks: (data && data.page_marks) || [] }]);
}

export const guideActions = {
  guide(el) {
    const id = el.dataset.gid;
    if (open.has(id)) open.delete(id); else open.add(id);
    return true;           // the page redraws
  },
  copycmd(el) {
    const text = el.dataset.text || '';
    if (navigator.clipboard) navigator.clipboard.writeText(text).then(() => { el.textContent = 'Copied'; }).catch(() => {});
    return false;
  },
  word(el) {
    const exp = el.nextElementSibling;
    if (exp && exp.classList.contains('wexp')) exp.hidden = !exp.hidden;
    return false;
  },
};
