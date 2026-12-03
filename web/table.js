// Data table (UI-1, mock 03): header with separators, a Columns menu (show or hide), widths changed by
// dragging a header edge, order changed by dragging a header. The choice is kept per table in localStorage
// (key sdo.cols.<id>). Rows with a key get data-act="select" and data-key for the page's delegated clicks.
import { h } from './dom.js';

const tables = new Map();   // id -> { cfg, el }
const MIN_W = 50;

function key(id) { return `sdo.cols.${id}`; }

function loadState(id) {
  try { return JSON.parse(localStorage.getItem(key(id))) || {}; } catch { return {}; }
}

function saveState(id, st) {
  try { localStorage.setItem(key(id), JSON.stringify(st)); } catch { /* private mode: keep it for this page only */ }
}

// Columns in the saved order, with the saved hidden set and widths applied.
export function layout(columns, st) {
  const byKey = new Map(columns.map((c) => [c.key, c]));
  const order = (st.order || []).filter((k) => byKey.has(k));
  for (const c of columns) if (!order.includes(c.key)) order.push(c.key);
  const hidden = new Set(st.hidden || columns.filter((c) => c.hidden).map((c) => c.key));
  return order.map((k) => byKey.get(k)).map((c) => ({
    ...c,
    show: c.always || !hidden.has(c.key),
    w: (st.widths || {})[c.key] || c.width || 120,
  }));
}

function cellNode(v) {
  if (v === null || v === undefined || v === '') return h('span', { class: 'dim', text: '—' });
  return v;
}

function build(id) {
  const { cfg } = tables.get(id);
  const cols = layout(cfg.columns, loadState(id)).filter((c) => c.show);
  const colgroup = h('colgroup', {}, cols.map((c) => {
    const col = h('col', { 'data-c': c.key });
    col.style.width = `${c.w}px`;
    return col;
  }));
  const head = h('thead', {}, h('tr', {}, cols.map((c) => h('th', {
    'data-c': c.key, draggable: 'true', class: c.num ? 'num' : null, title: c.label,
  }, c.label, h('span', { class: 'grip', 'data-grip': c.key, 'aria-hidden': 'true' })))));
  const body = h('tbody', {}, cfg.rows.map((r) => {
    const k = cfg.rowKey ? cfg.rowKey(r) : null;
    return h('tr', {
      'data-act': k !== null ? cfg.selectAct || 'select' : null,
      'data-key': k,
      class: k !== null && k === cfg.selected ? 'sel' : null,
    }, cols.map((c) => h('td', { class: [c.num ? 'num' : '', c.cls || ''].join(' ').trim() || null }, cellNode(c.cell(r)))));
  }));
  return h('div', { class: 'tablebox' }, h('table', { class: 'dt', id: `dt-${id}` }, colgroup, head, body));
}

// The table element. Call again on each draw; the last config is kept for the Columns menu and re-renders.
export function dataTable(id, cfg) {
  tables.set(id, { cfg });
  const el = build(id);
  tables.get(id).el = el;
  return el;
}

function rerender(id) {
  const t = tables.get(id);
  if (!t || !t.el || !t.el.isConnected) return;
  const el = build(id);
  t.el.replaceWith(el);
  t.el = el;
}

// The Columns ▾ button; its menu is built when opened.
export function columnsButton(id) {
  return h('span', { class: 'colsel', 'data-colsel': id },
    h('button', { class: 'btn', type: 'button', 'data-tbl': 'menu', 'data-id': id, 'aria-haspopup': 'true', 'aria-expanded': 'false' }, 'Columns ▾'));
}

function closeMenus() {
  for (const m of document.querySelectorAll('.colmenu')) {
    const btn = m.parentElement.querySelector('[data-tbl="menu"]');
    if (btn) btn.setAttribute('aria-expanded', 'false');
    m.remove();
  }
}

function openMenu(btn) {
  const id = btn.dataset.id;
  const t = tables.get(id);
  if (!t) return;
  const cols = layout(t.cfg.columns, loadState(id));
  const menu = h('div', { class: 'colmenu', role: 'menu' },
    cols.map((c) => h('label', {},
      h('input', { type: 'checkbox', 'data-colcheck': c.key, 'data-id': id, checked: c.show, disabled: c.always }), c.label)),
    h('div', { class: 'sep' }),
    h('button', { class: 'reset', type: 'button', 'data-tbl': 'reset', 'data-id': id }, 'Reset columns and widths'));
  btn.after(menu);
  btn.setAttribute('aria-expanded', 'true');
  const first = menu.querySelector('input:not([disabled])');
  if (first) first.focus();
}

document.addEventListener('click', (e) => {
  const el = e.target.closest('[data-tbl]');
  if (el && el.dataset.tbl === 'menu') {
    const open = el.parentElement.querySelector('.colmenu');
    closeMenus();
    if (!open) openMenu(el);
    return;
  }
  if (el && el.dataset.tbl === 'reset') {
    const id = el.dataset.id;
    try { localStorage.removeItem(key(id)); } catch { /* ignore */ }
    closeMenus();
    rerender(id);
    return;
  }
  if (!e.target.closest('.colmenu')) closeMenus();
});

document.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape') return;
  const menu = document.querySelector('.colmenu');
  if (!menu) return;
  const btn = menu.parentElement.querySelector('[data-tbl="menu"]');
  closeMenus();
  if (btn) btn.focus();
});

document.addEventListener('change', (e) => {
  const box = e.target.closest('[data-colcheck]');
  if (!box) return;
  const id = box.dataset.id;
  const t = tables.get(id);
  const st = loadState(id);
  const hidden = new Set(st.hidden || t.cfg.columns.filter((c) => c.hidden).map((c) => c.key));
  if (box.checked) hidden.delete(box.dataset.colcheck); else hidden.add(box.dataset.colcheck);
  st.hidden = [...hidden];
  saveState(id, st);
  rerender(id);
});

// Resize: drag the right edge of a header.
document.addEventListener('mousedown', (e) => {
  const grip = e.target.closest('[data-grip]');
  if (!grip) return;
  e.preventDefault();
  e.stopPropagation();
  const table = grip.closest('table');
  const id = table.id.replace(/^dt-/, '');
  const c = grip.dataset.grip;
  const col = table.querySelector(`col[data-c="${CSS.escape(c)}"]`);
  const th = grip.parentElement;
  const x0 = e.clientX, w0 = th.getBoundingClientRect().width;
  th.draggable = false;
  grip.classList.add('drag');
  const move = (ev) => { col.style.width = `${Math.max(MIN_W, Math.round(w0 + ev.clientX - x0))}px`; };
  const up = (ev) => {
    removeEventListener('mousemove', move);
    removeEventListener('mouseup', up);
    grip.classList.remove('drag');
    th.draggable = true;
    const st = loadState(id);
    st.widths = { ...(st.widths || {}), [c]: Math.max(MIN_W, Math.round(w0 + ev.clientX - x0)) };
    saveState(id, st);
  };
  addEventListener('mousemove', move);
  addEventListener('mouseup', up);
});

// Move: drag a header onto another.
document.addEventListener('dragstart', (e) => {
  const th = e.target.closest && e.target.closest('.dt th[data-c]');
  if (!th) return;
  e.dataTransfer.setData('text/plain', th.dataset.c);
  e.dataTransfer.effectAllowed = 'move';
});
document.addEventListener('dragover', (e) => {
  const th = e.target.closest && e.target.closest('.dt th[data-c]');
  if (!th) return;
  e.preventDefault();
  for (const x of th.parentElement.children) x.classList.toggle('over', x === th);
});
document.addEventListener('dragleave', (e) => {
  const th = e.target.closest && e.target.closest('.dt th[data-c]');
  if (th) th.classList.remove('over');
});
document.addEventListener('drop', (e) => {
  const th = e.target.closest && e.target.closest('.dt th[data-c]');
  if (!th) return;
  e.preventDefault();
  th.classList.remove('over');
  const from = e.dataTransfer.getData('text/plain');
  const to = th.dataset.c;
  const id = th.closest('table').id.replace(/^dt-/, '');
  const t = tables.get(id);
  if (!t || !from || from === to) return;
  const st = loadState(id);
  const order = layout(t.cfg.columns, st).map((c) => c.key).filter((k) => k !== from);
  order.splice(order.indexOf(to), 0, from);
  st.order = order;
  saveState(id, st);
  rerender(id);
});
