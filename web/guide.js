// GUIDE-1 (mock 13, D110 to D117): "What to do" for a "Needs a look" item, opened by a click. The board runs
// nothing: each command has a Copy button, and fixes that change the Pi say so.
import { h } from './dom.js';

const open = new Set();          // items opened by the owner, kept across redraws (the overview polls every minute)

export const guideId = (i) => `${i.area}|${i.title}`;

function cmdRow(c, fixRow) {
  return [
    h('div', { class: 'gcmd' },
      h('span', { class: 'where', text: 'Pi' }),
      h('code', { text: c.cmd }),
      h('button', { class: 'btn sm', type: 'button', 'data-act': 'copycmd', 'data-text': c.cmd }, 'Copy')),
    fixRow && c.changes ? h('div', { class: 'gchg', text: 'changes the Pi' }) : null,
    c.note ? h('p', { class: 'gnote', text: c.note }) : null,
  ];
}

export function guidePanel(item) {
  const g = item.guide;
  if (!g) {
    const page = { Services: 'services', Databases: 'databases', Apps: 'apps', Network: 'network', Logs: 'logs' }[item.area];
    return h('div', { class: 'guide' }, h('p', { class: 'gnote', text: 'No guidance yet for this item.' }),
      page ? h('a', { href: `#/${page}`, text: `Open ${item.area} ›` }) : null);
  }
  const part = (title, list, fixRows) => (list && list.length ? [h('h4', { text: title }),
    ...list.map((c) => (c.cmd ? cmdRow(c, fixRows) : h('p', { class: 'gnote', text: c.note })))] : []);
  return h('div', { class: 'guide' },
    h('h4', { text: 'What it means' }), h('p', { text: g.means }),
    g.caution ? h('div', { class: 'gcaution', text: g.caution }) : null,
    ...part('Check', g.check, false),
    ...part('Fix', g.fix, true),
    h('p', { class: 'gnote dim', text: 'The board runs nothing on the Pi. Copy a command and run it in an SSH window.' }),
    g.page ? h('a', { href: `#/${g.page}`, text: 'Open the page ›' }) : null);
}

// A "Needs a look" row that opens to its guidance. `head` is the row's own content.
export function guideItem(item, head) {
  const id = guideId(item);
  const isOpen = open.has(id);
  return h('div', { class: `gitem ${isOpen ? 'open' : ''}` },
    h('div', { class: 'row grow-row', 'data-act': 'guide', 'data-gid': id, role: 'button', tabindex: '0', 'aria-expanded': isOpen ? 'true' : 'false' },
      h('span', { class: 'chev', text: isOpen ? '▾' : '▸' }), ...head),
    isOpen ? guidePanel(item) : null);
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
};
