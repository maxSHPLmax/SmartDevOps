// Shell: navigation, theme, sign-out and the page modules. Delegated clicks via data-act only.
import { api } from './api.js';
import { pages } from './pages.js';

const view = document.getElementById('view');
const title = document.getElementById('title');
let current = null;

function pageFromHash() {
  const name = (location.hash.replace(/^#\/?/, '') || 'overview').split('/')[0];
  return pages[name] ? name : 'overview';
}

async function show() {
  const name = pageFromHash();
  const page = pages[name];
  for (const a of document.querySelectorAll('[data-page]')) a.classList.toggle('on', a.dataset.page === name);
  title.textContent = page.title;
  if (current && current.leave) current.leave();
  current = page;
  view.replaceChildren();
  await page.render(view);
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
  refresh() { if (current && current.refresh) current.refresh(); },
};

document.addEventListener('click', (e) => {
  const el = e.target.closest('[data-act]');
  if (!el) return;
  const fn = actions[el.dataset.act] || (current && current.actions && current.actions[el.dataset.act]);
  if (fn) { e.preventDefault(); fn(el); }
});

window.addEventListener('hashchange', show);
api.get('/api/me').then((me) => {
  document.getElementById('version').textContent = me.version ? `Version ${me.version}` : '';
}).catch(() => {});
show();
