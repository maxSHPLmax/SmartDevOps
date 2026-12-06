// Shell: navigation, theme, sign-out and the page modules. Delegated clicks via data-act only.
import { api } from './api.js';
import { guideActions } from './guide.js';
import { refreshBadges, renderNav } from './groups.js';
import { pages } from './pages.js';

const view = document.getElementById('view');
const title = document.getElementById('title');
const crumb = document.getElementById('crumb');
const subtitle = document.getElementById('subtitle');
let current = null;

// '#/services/timers' -> ['services', 'timers']
function route() {
  const parts = location.hash.replace(/^#\/?/, '').split('/');
  const own = Object.keys(pages).find((n) => pages[n].path && pages[n].path === parts.slice(0, 2).join('/'));
  if (own) return [own, ''];
  // '#/more' (the removed More page) and unknown names open the overview
  const name = pages[parts[0]] ? parts[0] : 'overview';
  return [name, parts[1] || ''];
}

async function show() {
  const [name, sub] = route();
  const page = pages[name];
  renderNav(name, pages);
  refreshBadges();
  title.textContent = page.title;
  subtitle.textContent = page.subtitle || '';
  crumb.textContent = `SmartDevOps · ${page.title}`;
  document.title = `${page.title} · SmartDevOps`;
  if (current === page && page.route) { page.route(sub); return; }   // same page, other tab: no reload
  if (current && current.leave) current.leave();
  current = page;
  view.replaceChildren();
  await page.render(view, sub);
}

const actions = {
  theme() {
    const r = document.documentElement;
    const light = r.dataset.theme !== 'light';
    if (light) r.dataset.theme = 'light'; else delete r.dataset.theme;
    localStorage.setItem('sdo-theme', light ? 'light' : 'dark');
  },
  async signout() {
    await api.post('/api/signout', {}).catch(() => {});
    location.replace('/signin');
  },
  refresh() { refreshBadges(true); if (current && current.refresh) current.refresh(); },
  // GUIDE-1b: shared by every page with marks (D125)
  copycmd(el) { guideActions.copycmd(el); },
  word(el) { guideActions.word(el); },
  gmark(el) { if (guideActions.guide(el) && current && current.redraw) current.redraw(); },
};

document.addEventListener('click', (e) => {
  const el = e.target.closest('[data-act]');
  if (!el) return;
  const fn = actions[el.dataset.act] || (current && current.actions && current.actions[el.dataset.act]);
  if (fn) { e.preventDefault(); fn(el); }
});

window.addEventListener('hashchange', show);
api.get('/api/me').then((me) => {
  const v = me.version ? `Version ${me.version}` : '';
  document.getElementById('nav').dataset.version = v;
  const el = document.getElementById('version');
  if (el) el.textContent = v;
}).catch(() => {});
show();
