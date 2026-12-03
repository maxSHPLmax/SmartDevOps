// Page registry. Each unit replaces its placeholder with a real page module.
import { h } from './dom.js';
import { databases } from './databases.js';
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
      ['databases', 'logs'].map((p) => h('a', { class: 'row', href: `#/${p}` },
        h('span', { class: 'nm', text: pages[p].title }), h('span', { class: 'r muted', text: '›' }))))));
  },
};

export const pages = {
  overview,
  services,
  databases,
  apps: placeholder('Apps', 'S4'),
  network: placeholder('Network', 'S5'),
  logs: placeholder('Logs', 'S6'),
  more,
};
