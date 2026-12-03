// Page registry. Each unit replaces its placeholder with a real page module.
import { apps } from './apps.js';
import { h } from './dom.js';
import { databases } from './databases.js';
import { host } from './host.js';
import { network } from './network.js';
import { overview } from './overview.js';
import { services } from './services.js';

function placeholder(title, unit) {
  return {
    title,
    render(view) {
      view.append(h('div', { class: 'card empty' },
        h('h2', { text: title }),
        h('p', { class: 'muted', text: `Coming in ${unit}.` })));
    },
  };
}

const more = {
  title: 'More',
  render(view) {
    view.append(h('div', { class: 'card' }, h('div', { class: 'rows' },
      ['databases', 'host', 'logs'].map((p) => h('a', { class: 'row', href: `#/${p}` },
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
  logs: placeholder('Logs', 'S6'),
  more,
};
