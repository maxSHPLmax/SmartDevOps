// Alerts page (ALERT-1, mock 12, D99 to D107): what the board sends to Telegram (counts and area names only),
// what is open, mutes and the exact text sent in the last 7 days. Setup and the test message happen on the Pi.
import { api } from './api.js';
import { h } from './dom.js';
import { localTime } from './util.js';
import { guideActions, guideId, guidePanel, seriousPill } from './guide.js';

let view = null;
let data = null;
const openIds = new Set();

const LEVEL = { bad: ['bad', 'problem'], warn: ['warn', 'warning'] };
const lvl = (l) => h('span', { class: `lv ${l === 'bad' ? 'err' : 'warn'}`, text: (LEVEL[l] || LEVEL.warn)[1] });

function kpi(label, value, note, cls = '') {
  return h('div', { class: 'card' }, h('div', { class: 'k', text: label }), h('div', { class: `v ${cls}` }, value), h('div', { class: 'note', text: note, title: note }));
}

function alertState(o) {
  if (o.muted_until) return h('span', { class: 'dim', text: `muted until ${localTime(o.muted_until, true)}` });
  if (o.level === 'warn') return h('span', { class: 'dim', text: `in the ${data.settings.summary} summary` });
  return o.last_sent ? `sent ${localTime(o.last_sent, true)}` : h('span', { class: 'dim', text: 'not sent yet' });
}

function draw() {
  if (!view || !data) return;
  view.replaceChildren();
  const c = data.counts;
  const s = data.settings;
  const channel = data.configured ? 'Telegram ✓' : 'Off';
  const channelNote = !data.configured ? 'no Telegram settings on the Pi'
    : data.last_error && (!data.last_sent || data.last_error.at > data.last_sent) ? `last try failed: ${data.last_error.reason}`
      : data.last_sent ? `last sent ${localTime(data.last_sent, true)}` : 'nothing sent yet';
  const sentMsgs = data.sent.filter((x) => x.result === 'sent').slice(0, 2);
  view.append(...[
    h('section', { class: 'kpis' },
      kpi('Channel', channel, channelNote, data.configured ? '' : 'warn'),
      kpi('Open now', h('span', {}, String(c.problems), h('span', { class: 'of', text: c.problems === 1 ? ' problem' : ' problems' })),
        `and ${c.warnings} warning${c.warnings === 1 ? '' : 's'}`, c.problems ? 'bad' : ''),
      kpi('Messages 7 d', String(c.sent_7d), `at most ${s.max_per_day} a day`),
      kpi('Muted', String(c.muted), c.muted ? 'see the table' : 'nothing muted'),
      kpi('Quiet hours', s.quiet ? s.quiet.replace('-', '–') : 'none', 'summary and reminders wait; new problems still go out')),
    !data.configured ? h('div', { class: 'banner warn' }, h('b', { text: 'Alerts off: no Telegram settings. ' }),
      h('span', { text: 'Put SDO_TELEGRAM_TOKEN and SDO_TELEGRAM_CHAT in /etc/smartdevops/smartdevops.env on the Pi, run install.sh again, then test with sudo smartdevops-alert-test.' })) : null,
    h('div', { class: 'tabbody' },
      h('div', { class: 'tbar' }, h('span', { text: `Checked every minute after each reading · problems at once, warnings in the ${s.summary} summary` })),
      h('div', { class: 'agcols' },
        h('div', {},
          h('div', { class: 'agbox' }, h('div', { class: 'ph' }, h('span', { text: 'Needs a look now' }), h('span', { class: 'r', text: 'what the board alerts on' })),
            data.open.length ? h('table', { class: 'agt' },
              h('thead', {}, h('tr', {}, ['Level', 'Area', 'Item', 'Since', 'Alert', ''].map((x, i) => h('th', { class: i === 3 ? 'hide-s' : null, text: x })))),
              h('tbody', {}, data.open.flatMap((o) => [h('tr', { class: 'grow-row', 'data-act': 'guide', 'data-gid': guideId(o) },
                h('td', {}, h('span', { class: 'chev', text: openIds.has(guideId(o)) ? '▾ ' : '▸ ' }), lvl(o.level)), h('td', { class: 'nw', text: o.area }), h('td', {}, o.title, o.guide ? ' ' : null, seriousPill(o.guide)),
                h('td', { class: 'hide-s', text: localTime(o.since, true) }), h('td', {}, alertState(o)),
                h('td', {}, h('button', { class: 'btn sm', type: 'button', 'data-act': o.muted_until ? 'unmute' : 'mute', 'data-id': o.id }, o.muted_until ? 'Unmute' : 'Mute 7 d'))),
              openIds.has(guideId(o)) ? h('tr', { class: 'gtr' }, h('td', { colspan: '6' }, guidePanel(o))) : null].filter(Boolean))))
              : h('p', { class: 'note pad', text: 'Nothing needs a look right now.' })),
          h('div', { class: 'agbox' }, h('div', { class: 'ph' }, h('span', { text: 'Sent' }), h('span', { class: 'r', text: 'last 7 days, exact text' })),
            data.sent.length ? h('table', { class: 'agt' },
              h('thead', {}, h('tr', {}, ['When', 'Kind', 'Text', 'Result'].map((x) => h('th', { text: x })))),
              h('tbody', {}, data.sent.map((m) => h('tr', {}, h('td', { class: 'mono', text: localTime(m.at, true) }), h('td', { text: m.kind }),
                h('td', { text: m.text }), h('td', {}, m.result === 'sent' ? 'sent' : h('span', { class: 'pill p-warn', text: m.result }))))))
              : h('p', { class: 'note pad', text: 'No message in the last 7 days.' }))),
        h('div', {},
          h('div', { class: 'agbox' }, h('div', { class: 'ph' }, h('span', { text: 'On your phone' })),
            sentMsgs.length ? sentMsgs.map((m) => h('div', { class: 'tg' }, h('b', { text: 'SmartDevOps' }), h('br'), m.text.replace(/^SmartDevOps:? ?/, ''),
              h('div', { class: 't', text: localTime(m.at) }))) : h('p', { class: 'note pad', text: 'Nothing sent yet.' }),
            h('p', { class: 'note pad', text: 'No names, ports, paths or messages leave the Pi: only counts and area names. Open the board for the details.' })),
          h('div', { class: 'agbox' }, h('div', { class: 'ph' }, h('span', { text: 'Rules' })),
            h('ul', { class: 'agsteps' },
              h('li', {}, h('b', { text: 'A new problem' }), ': a message within about 5 minutes (the Pi\'s health) or after the next reading (other areas).'),
              h('li', {}, h('b', { text: 'Warnings' }), `: once a day in the ${s.summary} summary, only when any are open.`),
              h('li', { text: 'A problem that stays open: a reminder once a day; when it clears, one "cleared" message.' }),
              h('li', { text: `At most ${s.max_per_day} messages a day; more are counted into the next one.` }),
              h('li', { text: 'Set up on the Pi: bot token and chat id in /etc/smartdevops/smartdevops.env; test with sudo smartdevops-alert-test.' })))))),
  ].filter(Boolean));
}

async function load() {
  try { data = await api.get('/api/alerts'); draw(); } catch (e) {
    if (view) view.replaceChildren(h('div', { class: 'card empty' }, h('h2', { text: 'Could not load' }), h('p', { class: 'muted', text: e.message })));
  }
}

export const alerts = {
  title: 'Alerts',
  subtitle: 'a Telegram message when something needs a look; counts and areas only',
  async render(v) {
    view = v;
    document.getElementById('refresh').hidden = false;
    await load();
  },
  refresh() { return load(); },
  actions: {
    guide(el) {
      const id = el.dataset.gid;
      if (openIds.has(id)) openIds.delete(id); else openIds.add(id);
      draw();
    },
    copycmd(el) { guideActions.copycmd(el); },
    async mute(el) { await api.post('/api/alerts/mute', { id: el.dataset.id, days: 7 }).catch(() => {}); await load(); },
    async unmute(el) { await api.post('/api/alerts/unmute', { id: el.dataset.id }).catch(() => {}); await load(); },
  },
  leave() {
    view = null;
    for (const id of ['host', 'fresh', 'refresh']) document.getElementById(id).hidden = true;
  },
};
