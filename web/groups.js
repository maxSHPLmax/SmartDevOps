// NAV-1 (D130, D131): the menu in groups. One fixed registry; every page belongs to exactly one group.
// The rail shows the visible groups, the tab row under the header shows the pages of the active group.
import { api } from './api.js';
import { h } from './dom.js';

export const GROUPS = [
  { id: 'infra', label: 'Infrastructure', icon: '▦', pages: ['overview', 'services', 'databases', 'apps', 'network', 'host', 'logs'] },
  // The Projects pages arrive in PROJ-1; a group with no existing page is not shown (D131).
  { id: 'projects', label: 'Projects', icon: '◫', pages: ['projects', 'continue', 'handovers'] },
  { id: 'alerts', label: 'Alerts', icon: '◔', pages: ['alerts'] },
  { id: 'docs', label: 'Documents', icon: '▤', pages: ['handbook'] },
];

// "Needs a look" area (overview attention items) -> page that shows it
const AREA_PAGE = { Services: 'services', Backup: 'services', Databases: 'databases', Apps: 'apps', Network: 'network', Pi: 'host', Disk: 'host' };

const pageBadges = {};       // page name -> count (warn style)
let problems = 0;            // open problems from /api/alerts (red)
let last = { name: 'overview', pages: {} };
let stamp = 0;

export function groupOf(name) { return GROUPS.find((g) => g.pages.includes(name)) || null; }
export function visiblePages(g, pages) { return g.pages.filter((p) => pages[p]); }
export function visibleGroups(pages) { return GROUPS.filter((g) => visiblePages(g, pages).length); }

// PROJ-1: the Projects group count (projects that look soon). Null until the first answer or while the page does not exist.
let projectsN = null;
export function projectsCount() { return projectsN; }
export const hrefOf = (name, pages) => (name === 'overview' ? '#/' : `#/${(pages[name] && pages[name].path) || name}`);

function groupCount(g) {
  if (g.id === 'alerts') return { n: problems, bad: true };
  if (g.id === 'projects') return { n: projectsCount() || 0, bad: false };
  return { n: g.pages.reduce((s, p) => s + (pageBadges[p] || 0), 0), bad: false };
}

function badge(n, bad, cls) {
  return n ? h('b', { class: `${cls}${bad ? ' bad' : ''}`, text: String(n) }) : null;
}

// Redraws the rail and the tab row for the open page. `pages` is the registry (titles).
export function renderNav(name, pages) {
  last = { name, pages };
  const active = groupOf(name);
  const rail = document.getElementById('nav');
  const tabs = document.getElementById('tabs');
  rail.replaceChildren(...visibleGroups(pages).map((g) => {
    const first = visiblePages(g, pages)[0];
    const on = active && active.id === g.id;
    const c = groupCount(g);
    return h('a', { href: hrefOf(first, pages), class: on ? 'on' : null, 'aria-current': on ? 'page' : null },
      h('span', { class: 'ic', text: g.icon }), g.label, badge(c.n, c.bad, 'nb'));
  }), h('div', { class: 'rail-foot' }, 'Read-only', h('br'), h('span', { id: 'version', text: rail.dataset.version || '' })));
  tabs.replaceChildren(...(active ? visiblePages(active, pages) : []).map((p) => {
    const on = p === name;
    return h('a', { href: hrefOf(p, pages), class: on ? 'on' : null, 'aria-current': on ? 'page' : null },
      pages[p].title, badge(pageBadges[p], false, 'tb'));
  }));
  const open = tabs.querySelector('a.on');
  if (open && open.scrollIntoView) open.scrollIntoView({ block: 'nearest', inline: 'center' });
}

export function setBadge(page, n) {
  const v = n || 0;
  if (pageBadges[page] === v || (!pageBadges[page] && !v)) return;
  pageBadges[page] = v;
  renderNav(last.name, last.pages);
}

// Reads the counts the board already has: the overview's "Needs a look" items and the open problems of the alerts page.
export async function refreshBadges(force = false) {
  if (!force && Date.now() - stamp < 30000) return;
  stamp = Date.now();
  const wantProjects = Boolean(last.pages.projects);
  const [ov, al, pj] = await Promise.all([api.get('/api/overview').catch(() => null), api.get('/api/alerts').catch(() => null),
    wantProjects ? api.get('/api/projects').catch(() => null) : null]);
  if (pj && pj.counts) { projectsN = pj.off ? null : pj.counts.look_soon || 0; pageBadges.projects = projectsN || 0; }
  if (ov && Array.isArray(ov.attention)) {
    const counts = {};
    for (const i of ov.attention) {
      const p = AREA_PAGE[i.area];
      if (p && i.level !== 'info') counts[p] = (counts[p] || 0) + 1;
    }
    for (const p of new Set(Object.values(AREA_PAGE))) pageBadges[p] = counts[p] || 0;
    if (ov.logs && ov.logs.counts) pageBadges.logs = ov.logs.counts.error_groups || 0;
  }
  if (al && al.counts) problems = al.counts.problems || 0;
  renderNav(last.name, last.pages);
}
