// View buttons and folder tabs (UI-1, mock 03, as on the DMCockpit RAID page).
import { h } from './dom.js';

// items: [{ key, label, count }]; a click arrives as data-act="view" with data-view=<key>.
export function viewButtons(items, active) {
  return h('div', { class: 'views', role: 'group' }, items.map((i) => h('button', {
    class: `vbtn ${i.key === active ? 'on' : ''}`, type: 'button', 'data-act': 'view', 'data-view': i.key,
    'aria-pressed': i.key === active ? 'true' : 'false',
  }, i.label, i.count !== undefined ? h('b', { text: String(i.count) }) : null)));
}

// items: [{ key, label, count, warn, href }]; the tab is a link, so the URL keeps it.
export function folderTabs(items, active) {
  return h('nav', { class: 'ftabs', role: 'tablist' }, items.map((t) => h('a', {
    class: `ftab ${t.key === active ? 'on' : ''}`, href: t.href, role: 'tab', 'aria-selected': t.key === active ? 'true' : 'false',
  }, t.warn ? h('span', { class: 'ex', text: '!' }) : null, t.label,
  t.count !== undefined ? h('em', { class: t.warn ? 'w' : '', text: String(t.count) }) : null)));
}
