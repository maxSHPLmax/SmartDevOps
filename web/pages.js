// Page registry: one module per page.
import { alerts } from './alerts.js';
import { apps } from './apps.js';
import { h } from './dom.js';
import { databases } from './databases.js';
import { handbook } from './handbook.js';
import { host } from './host.js';
import { logs } from './logs.js';
import { network } from './network.js';
import { overview } from './overview.js';
import { services } from './services.js';

const more = {
  title: 'More',
  render(view) {
    view.append(h('div', { class: 'card' }, h('div', { class: 'rows' },
      ['databases', 'host', 'logs', 'handbook', 'alerts'].map((p) => h('a', { class: 'row', href: `#/${p}` },
        h('span', { class: 'nm', text: pages[p].title }), h('span', { class: 'r muted', text: '›' }))))));
  },
};

export const pages = {
  overview,
  services,
  databases,
  apps,
  network,
  host,
  logs,
  handbook,
  alerts,
  more,
};
