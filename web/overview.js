// Overview page. S0 ships the empty frame; S1 fills it with the health of the Pi.
import { h } from './dom.js';

export const overview = {
  title: 'Overview',
  render(view) {
    view.append(h('div', { class: 'card empty' },
      h('h2', { text: 'Overview' }),
      h('p', { class: 'muted', text: 'The health of the Pi arrives with S1.' })));
  },
};
