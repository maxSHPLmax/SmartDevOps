// Databases page (S3 mock 04, S3b mock 05): databases found automatically; view buttons, folder tabs Databases,
// Structure, Backups and Copies and leftovers.
// Everything comes from the root databases helper: sizes, settings, the schema and checks, never rows.
import { api } from './api.js';
import { h } from './dom.js';
import { columnsButton, dataTable } from './table.js';
import { folderTabs, viewButtons } from './tabs.js';
import { ago, bytes, fresh, localTime } from './util.js';

let view = null;
let data = null;
let tab = 'list';
let filter = 'all';
let query = '';
let selected = null;     // database name on the Databases tab and the Structure tab
let table = null;        // table or view name on the Structure tab

const TABS = ['list', 'structure', 'backups', 'copies'];

const total = (d) => (d.size || 0) + (d.wal_size || 0);
const dotClass = (d) => (d.gone ? 'mute' : !d.exists || d.error || (d.integrity && !['ok', 'too slow'].includes(d.integrity)) ? 'bad'
  : d.problems.length ? 'warn' : 'ok');
const signed = (n) => (n === null || n === undefined ? null : `${n >= 0 ? '+' : ''}${bytes(n)}`);
const count = (n) => (n === null || n === undefined ? '?' : n >= 1e6 ? `${(n / 1e6).toFixed(1)} M` : n >= 1e4 ? `${Math.round(n / 1e3)} k` : String(n));
const full = (n) => (n === null || n === undefined ? '?' : n.toLocaleString());
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;
const isBackupProblem = (p) => p.startsWith('last backup') || p.startsWith('no backup copy') || p.startsWith('backup folder');

const inUse = (d) => !!d.in_use_by || d.app_from === 'folder' || d.app_from === 'list';

function matches(d) {
  if (query && !d.name.toLowerCase().includes(query) && !d.app.toLowerCase().includes(query)) return false;
  if (filter === 'problem') return d.problems.length > 0;
  if (filter === 'new') return d.new;
  if (filter === 'inuse') return inUse(d) && !d.gone;
  if (filter === 'notinuse') return !inUse(d) && !d.gone;
  return true;
}

function kpi(label, value, note, level = '') {
  return h('div', { class: 'card' }, h('div', { class: 'k', text: label }),
    h('div', { class: `v ${level}`, text: String(value) }), h('div', { class: 'note', text: note, title: note }));
}

function integrityCell(d) {
  if (d.gone) return h('span', { class: 'dim', text: '—' });
  if (d.exists && d.error && d.error.startsWith('changed while reading')) return h('span', { class: 'pill p-mute', text: 'next hour', title: d.error });
  if (d.exists && d.error && d.error.startsWith('not opened')) return h('span', { class: 'pill p-mute', text: 'not opened', title: d.error });
  if (!d.exists || d.error) return h('span', { class: 'pill p-bad', text: d.exists ? 'cannot read' : 'missing' });
  if (d.integrity === 'ok') return h('span', { class: 'st' }, h('span', { class: 's ok' }), 'ok');
  if (d.integrity === 'too slow') return h('span', { class: 'pill p-mute', text: 'too slow to check' });
  return h('span', { class: 'pill p-bad', text: 'problem', title: d.integrity || '' });
}

function backupCell(d) {
  if (!d.backup || (d.backup.by_name && !d.backup.latest)) return h('span', { class: 'dim', text: '— no copy found' });
  const bad = d.problems.find(isBackupProblem);
  const latest = d.backup.latest;
  if (bad) return h('span', { class: 'pill p-warn', text: latest ? ago((Date.now() - Date.parse(latest.mtime)) / 1000) : bad });
  return latest ? localTime(latest.mtime, true) : null;
}

// Held open by a service; else the app whose folder it is in (apps that open the file per request); else not in use.
function inUseCell(d) {
  if (d.gone) return null;
  if (d.in_use_by) return d.in_use_by;
  if (d.app_from === 'folder' || d.app_from === 'list') return h('span', { title: d.app_from === 'list' ? 'from databases.conf' : 'a service with this folder name exists; it does not keep the file open' }, d.app, h('span', { class: 'dim', text: d.app_from === 'list' ? ' · list' : ' · by folder' }));
  return h('span', { class: 'dim', text: 'not in use' });
}

function schemaText(d) {
  if (d.schema_version && d.schema_version.value !== null) return d.schema_version.value;
  return d.user_version ? `user ${d.user_version}` : null;
}

// ---- Databases tab -------------------------------------------------------------------------

const DB_COLUMNS = [
  { key: 'name', label: 'Database', width: 200, always: true,
    cell: (d) => h('span', {}, h('b', { text: d.name }), d.new ? h('span', { class: 'pill p-info', text: 'new' }) : null,
      d.gone ? h('span', { class: 'pill p-mute', text: 'gone' }) : null) },
  { key: 'inuse', label: 'In use by', width: 160, cls: 'mono', cell: inUseCell },
  { key: 'app', label: 'App', width: 130, hidden: true, cell: (d) => d.app },
  { key: 'size', label: 'Size', width: 90, num: true, cls: 'mono', cell: (d) => (d.exists ? bytes(total(d)) : null) },
  { key: 'growth', label: 'Growth 7 d', width: 100, num: true, cls: 'mono', cell: (d) => signed(d.growth_7d) },
  { key: 'tables', label: 'Tables', width: 70, num: true, cell: (d) => (d.exists && !d.error ? String(d.tables.filter((t) => t.type === 'table').length) : null) },
  { key: 'schema', label: 'Schema', width: 90, cls: 'mono', cell: schemaText },
  { key: 'integrity', label: 'Integrity', width: 110, cell: integrityCell },
  { key: 'backup', label: 'Last backup', width: 160, cell: backupCell },
  { key: 'path', label: 'File', width: 260, hidden: true, cls: 'mono dim', cell: (d) => d.path },
  { key: 'mode', label: 'Journal', width: 80, hidden: true, cls: 'mono', cell: (d) => d.journal_mode },
];

function cards(list) {
  return h('div', { class: 'cards-s' }, list.map((d) => h('div', { class: `mrow ${d.name === selected ? 'sel' : ''}`, 'data-act': 'select', 'data-key': d.name },
    h('div', { class: 'l1' }, h('span', { class: `s ${dotClass(d)}` }), d.name, d.new ? h('span', { class: 'pill p-info', text: 'new' }) : null,
      d.gone ? h('span', { class: 'pill p-mute', text: 'gone' }) : null,
      h('span', { class: 'r' }, d.problems.length ? h('span', { class: `pill ${dotClass(d) === 'bad' ? 'p-bad' : 'p-warn'}`, text: d.problems[0] })
        : h('span', { class: 'muted', text: d.exists ? bytes(total(d)) : '' }))),
    h('div', { class: 'l2', text: [d.app, d.growth_7d ? `${signed(d.growth_7d)} in 7 d` : null, schemaText(d) ? `schema ${schemaText(d)}` : null,
      d.integrity ? `integrity ${d.integrity}` : null].filter(Boolean).join(' · ') }))));
}

function copiesOf(d) {
  return ((data.snapshot || {}).copies || []).filter((r) => r.belongs_to === d.name);
}

function detail(d) {
  if (!d) return h('aside', { class: 'panel detail' }, h('p', { class: 'note', text: 'Select a database.' }));
  const kv = (k, v) => [h('dt', { text: k }), h('dd', {}, v === null || v === undefined || v === '' ? '—' : v)];
  const tables = d.tables.filter((t) => t.type === 'table').sort((a, b) => (b.rows || 0) - (a.rows || 0));
  const b = d.backup;
  return h('aside', { class: 'panel detail' },
    h('div', { class: 'ph' }, h('span', { class: `s ${dotClass(d)}` }), h('h3', { text: d.name }),
      h('span', { class: 'r' }, h('span', { class: 'pill p-info', text: d.app }))),
    h('dl', { class: 'kv' },
      kv('File', h('span', { class: 'mono wrap', text: d.path })),
      kv('Found', `${d.found === 'listed' ? 'from the list file' : 'automatically'}${d.first_seen ? `, ${localTime(d.first_seen, true)}` : ''} · ${d.in_use_by ? `held open by ${d.in_use_by}` : d.app_from === 'folder' ? `app ${d.app} by its folder (the file is not kept open)` : 'not in use'}`),
      d.gone ? kv('Gone', `not found since ${localTime(d.gone_since, true)}; leaves this page after 7 days`) : null,
      d.error && d.error.startsWith('changed while reading') ? kv('Last read', 'the app wrote while it was read; the result was thrown away and is read again within the hour') : null,
      d.read_mode === 'immutable' && !d.error ? kv('Read as', 'a snapshot of the file (immutable mode; the app does not keep it open), checked unchanged afterwards') : null,
      d.problems.length ? kv('Needs a look', h('span', { class: dotClass(d) === 'bad' ? 'bad' : 'warn', text: d.problems.join('; ') })) : null,
      kv('Size', d.exists ? `${bytes(d.size)}${d.wal_size ? ` (WAL ${bytes(d.wal_size)})` : ''}${d.growth_7d !== null && d.growth_7d !== undefined ? ` · ${signed(d.growth_7d)} in 7 days` : ''}` : null),
      kv('Changed', d.mtime ? localTime(d.mtime, true) : null),
      kv('Mode', d.journal_mode ? `${d.journal_mode.toUpperCase()} · page ${bytes(d.page_size)} · ${d.encoding || ''}` : null),
      kv('Schema', d.schema_version ? h('span', {}, h('span', { class: 'mono', text: d.schema_version.value ?? '—' }), ` (from table ${d.schema_version.table})`)
        : d.user_version ? `user_version ${d.user_version}` : null),
      kv('Integrity', d.integrity ? `${d.integrity} · quick check ${data.taken_at ? ago(data.age_s) : ''}` : null),
      kv('Last backup', b ? (b.latest ? `${localTime(b.latest.mtime, true)} · ${bytes(b.latest.size)} · ${b.count} copies${b.by_name ? ' (found by name)' : ''}` : b.error || 'no copy found') : 'no copy found'),
      b && b.folder ? kv('Backup folder', h('span', { class: 'mono wrap', text: b.folder })) : null,
      copiesOf(d).length ? kv('Copies', h('span', {}, `${copiesOf(d).length} next to it · `, h('a', { href: '#/databases/copies', text: 'Copies and leftovers ›' }))) : null),
    tables.length ? h('div', { class: 'ph' }, 'Tables', h('span', { class: 'r', text: `${tables.length} · row counts` })) : null,
    tables.length ? h('dl', { class: 'kv' }, tables.slice(0, 6).flatMap((t) => [
      h('dt', { class: 'mono', text: t.name }), h('dd', { class: 'mono', text: t.rows_note || full(t.rows) })]),
    tables.length > 6 ? [h('dt', { class: 'dim', text: `… ${tables.length - 6} more` }), h('dd', {}, h('a', { href: '#/databases/structure', text: 'Structure ›' }))] : []) : null,
    h('p', { class: 'note', text: 'Opened read-only; only names, counts and settings are read, never rows.' }));
}

function readLine() {
  const helper = data.snapshot.helper || {};
  return h('span', { text: helper.ok ? `Read ${helper.written_at ? localTime(helper.written_at) : '?'} · read-only (mode=ro), metadata only.`
    : 'The databases helper has not written its file yet.' });
}

function listTab(snap) {
  const list = snap.databases.filter(matches)
    .sort((a, b) => (!!a.gone - !!b.gone) || (b.problems.length > 0) - (a.problems.length > 0) || (!!b.new - !!a.new) || a.name.localeCompare(b.name));
  if (!selected || !snap.databases.some((d) => d.name === selected)) selected = (list[0] || {}).name;
  const errors = (snap.helper || {}).errors || [];
  return [
    h('div', { class: 'tbar' }, readLine(), h('span', { class: 'spacer' }),
      h('input', { class: 'search', id: 'db-q', placeholder: 'Filter by name or app', 'aria-label': 'Filter by name or app', value: query }),
      h('button', { class: 'btn', type: 'button', 'data-act': 'refresh' }, 'Refresh'), columnsButton('databases')),
    errors.length ? h('p', { class: 'pad warn', text: `List file: ${errors.join('; ')}` }) : null,
    snap.databases.length ? h('div', { class: 'split' },
      h('div', {},
        dataTable('databases', { columns: DB_COLUMNS, rows: list, rowKey: (d) => d.name, selected }),
        cards(list),
        list.length ? null : h('p', { class: 'note', text: 'No database matches.' }),
        h('div', { class: 'tfoot' }, h('span', { text: `Showing ${list.length} of ${snap.databases.length} · sizes include the WAL file · a database that disappears stays here as "gone" for 7 days` }))),
      detail(snap.databases.find((d) => d.name === selected)))
      : h('div', { class: 'pad' }, h('p', { class: 'note', text: 'No database found yet. The helper looks in /var/lib, /srv, /opt and the home folders about hourly; press Refresh to look now.' })),
  ].filter(Boolean);
}

// ---- Structure tab -------------------------------------------------------------------------

const COL_COLUMNS = [
  { key: 'name', label: 'Column', width: 170, always: true, cls: 'mono',
    cell: (c) => h('span', {}, h('b', { text: c.name }), c.changed ? h('span', { class: 'pill p-warn', text: 'changed' }) : null) },
  { key: 'type', label: 'Type', width: 110, cls: 'mono', cell: (c) => c.type },
  { key: 'key', label: 'Key', width: 70,
    cell: (c) => h('span', {}, c.pk ? h('span', { class: 'pill p-info', text: 'PK' }) : null, c.fk ? h('span', { class: 'pill p-mute', text: 'FK' }) : null) },
  { key: 'notnull', label: 'Not null', width: 80, cell: (c) => (c.notnull ? 'yes' : 'no') },
  { key: 'default', label: 'Default', width: 130, cls: 'mono', cell: (c) => c.default },
  { key: 'ref', label: 'References', width: 180, cls: 'mono', cell: (c) => c.fk },
];

const INDEX_COLUMNS = [
  { key: 'name', label: 'Index', width: 240, always: true, cls: 'mono', cell: (i) => (i.auto ? h('span', { class: 'dim', text: `${i.name} (automatic)` }) : i.name) },
  { key: 'unique', label: 'Unique', width: 80, cell: (i) => (i.unique ? 'yes' : 'no') },
  { key: 'columns', label: 'Columns', width: 280, cls: 'mono', cell: (i) => i.columns.join(', ') },
];

function structureTab(snap) {
  const readable = snap.databases.filter((d) => d.exists && !d.error && !d.gone);
  if (!readable.length) return [h('div', { class: 'pad' }, h('p', { class: 'note', text: 'No readable database yet.' }))];
  const db = readable.find((d) => d.name === selected) || readable[0];
  selected = db.name;
  const tables = db.tables.filter((t) => t.type === 'table');
  const views = db.tables.filter((t) => t.type === 'view');
  const t = db.tables.find((x) => x.name === table) || tables[0] || views[0];
  table = t ? t.name : null;
  const link = (x) => h('a', { class: `tl ${x.name === table ? 'on' : ''}`, href: '#/databases/structure', 'data-act': 'table', 'data-key': x.name },
    h('span', {}, x.name, x.changed_at ? h('span', { class: 'chg', title: `changed ${localTime(x.changed_at, true)}`, text: ' •' }) : null),
    x.type === 'table' ? h('span', { class: 'dim', text: x.rows_note ? '?' : count(x.rows) }) : null);
  const fks = new Map(((t && t.fks) || []).map((f) => [f.from, `${f.table}.${f.to || '?'}`]));
  const cols = t ? t.columns.map((c) => ({ ...c, fk: fks.get(c.name) || null })) : [];
  const parts = t ? [t.type === 'view' ? 'view' : `${t.rows_note || full(t.rows)} rows`, plural(cols.length, 'column'),
    t.type === 'table' ? (t.indexes.length === 1 ? '1 index' : `${t.indexes.length} indexes`) : null, t.fks.length ? plural(t.fks.length, 'foreign key') : null,
    t.changed_at ? `structure changed ${localTime(t.changed_at, true)}` : null].filter(Boolean) : [];
  return [
    h('div', { class: 'tbar' }, h('label', { for: 'db-pick', text: 'Database' }),
      h('select', { class: 'search pick', id: 'db-pick', 'aria-label': 'Database' },
        readable.map((d) => h('option', { value: d.name, selected: d.name === db.name, text: d.name }))),
      h('span', { class: 'hide-s', text: '· from the schema only (table and column definitions), never rows' }),
      h('span', { class: 'spacer' }), columnsButton('dbcols')),
    h('div', { class: 'layout2' },
      h('nav', { class: 'tablist', 'aria-label': 'Tables' },
        h('div', { class: 'tl-h' }, 'Tables ', h('span', { class: 'dim', text: String(tables.length) })), tables.map(link),
        views.length ? h('div', { class: 'tl-h' }, 'Views ', h('span', { class: 'dim', text: String(views.length) })) : null, views.map(link)),
      t ? h('div', {},
        h('div', { class: 'ph2' }, h('b', { class: 'mono', text: t.name }), h('span', { class: 'dim', text: ` · ${parts.join(' · ')}` })),
        dataTable('dbcols', { columns: COL_COLUMNS, rows: cols }),
        t.indexes.length ? h('div', { class: 'ph2 gap' }, h('b', { text: 'Indexes' })) : null,
        t.indexes.length ? dataTable('dbidx', { columns: INDEX_COLUMNS, rows: t.indexes }) : null,
        t.sql ? h('details', { class: 'sql' }, h('summary', { text: t.type === 'view' ? 'CREATE VIEW statement' : 'CREATE statement' }), h('pre', { text: t.sql })) : null,
        h('div', { class: 'tfoot' }, h('span', { text: 'Schema text is masked like everything else. A table or column that changed since an earlier read is marked for 30 days.' })))
        : h('p', { class: 'note', text: 'This database has no tables.' })),
  ];
}

// ---- Backups and Copies and leftovers tabs -----------------------------------------------------------

const BACKUP_COLUMNS = [
  { key: 'name', label: 'Database', width: 180, always: true, cell: (d) => h('b', { text: d.name }) },
  { key: 'folder', label: 'Folder', width: 260, cls: 'mono dim', cell: (d) => d.backup.folder },
  { key: 'latest', label: 'Latest copy', width: 150, cls: 'mono', cell: (d) => (d.backup.latest ? localTime(d.backup.latest.mtime, true) : null) },
  { key: 'file', label: 'File', width: 200, hidden: true, cls: 'mono', cell: (d) => (d.backup.latest ? d.backup.latest.name : null) },
  { key: 'size', label: 'Size', width: 90, num: true, cls: 'mono', cell: (d) => (d.backup.latest ? bytes(d.backup.latest.size) : null) },
  { key: 'count', label: 'Copies', width: 70, num: true, cell: (d) => String(d.backup.count) },
  { key: 'state', label: 'State', width: 170,
    cell: (d) => { const p = d.problems.find(isBackupProblem); return p ? h('span', { class: 'pill p-warn', text: p }) : h('span', { class: 'st' }, h('span', { class: 's ok' }), 'ok'); } },
];

function backupsTab(snap) {
  const live = snap.databases.filter((d) => !d.gone);
  const rows = live.filter((d) => d.backup && (!d.backup.by_name || d.backup.latest));
  const none = live.filter((d) => !rows.includes(d)).map((d) => d.name);
  return [
    h('div', { class: 'tbar' }, h('span', { text: `Backup copies found on the backup stick by the database's name, or in the folder set in the list file (names, sizes and times only). A copy older than 26 hours is marked.` }),
      h('span', { class: 'spacer' }), columnsButton('dbbackups')),
    h('div', { class: 'pad' }, dataTable('dbbackups', { columns: BACKUP_COLUMNS, rows }),
      h('div', { class: 'cards-s' }, rows.map((d) => h('div', { class: 'mrow' },
        h('div', { class: 'l1' }, d.name, h('span', { class: 'r' }, d.problems.some(isBackupProblem)
          ? h('span', { class: 'pill p-warn', text: d.problems.find(isBackupProblem) }) : h('span', { class: 'muted', text: 'ok' }))),
        h('div', { class: 'l2', text: d.backup.latest ? `${localTime(d.backup.latest.mtime, true)} · ${bytes(d.backup.latest.size)} · ${d.backup.count} copies` : 'no copy found' })))),
      none.length ? h('div', { class: 'tfoot' }, h('span', { text: `No copy found: ${none.join(', ')}` })) : null),
  ];
}

const COPY_COLUMNS = [
  { key: 'path', label: 'File', width: 360, always: true, cls: 'mono', cell: (f) => f.path },
  { key: 'size', label: 'Size', width: 90, num: true, cls: 'mono', cell: (f) => bytes(f.size) },
  { key: 'mtime', label: 'Changed', width: 140, cls: 'mono', cell: (f) => localTime(f.mtime, true) },
  { key: 'belongs', label: 'Belongs to', width: 170, cell: (f) => f.belongs_to },
  { key: 'kind', label: 'Kind', width: 190,
    cell: (f) => h('span', { class: `pill ${f.kind.startsWith('leftover') ? 'p-warn' : 'p-mute'}`, text: f.kind }) },
];

function copiesTab(snap) {
  const rows = snap.copies || [];
  const search = (snap.helper || {}).search;
  return [
    h('div', { class: 'tbar' }, h('span', { text: 'SQLite files that are copies, empty, or left by a removed app. Shown so you can tidy up; nothing here is opened or changed.' }),
      h('span', { class: 'spacer' }), columnsButton('dbcopies')),
    h('div', { class: 'pad' }, rows.length ? dataTable('dbcopies', { columns: COPY_COLUMNS, rows }) : h('p', { class: 'note', text: 'Nothing found.' }),
      h('div', { class: 'cards-s' }, rows.map((f) => h('div', { class: 'mrow' },
        h('div', { class: 'l1' }, h('span', { class: 'mono wrap', text: f.path })),
        h('div', { class: 'l2', text: [f.kind, f.belongs_to ? `of ${f.belongs_to}` : null, bytes(f.size), localTime(f.mtime, true)].filter(Boolean).join(' · ') })))),
      h('div', { class: 'tfoot' }, h('span', { text: `Searched ${search ? search.roots.join(', ') : '/var/lib, /srv, /opt, /home'}${search && search.stopped ? ` (stopped early: ${search.stopped})` : ''}. Not looked at: hidden folders, caches and system data. Hide a file with an "ignore /path" line in databases.conf.` }))),
  ];
}

// ---- page ----------------------------------------------------------------------------------

function draw() {
  if (!view) return;
  view.replaceChildren();
  if (!data || !data.snapshot) {
    view.append(h('div', { class: 'card empty' }, h('h2', { text: 'No data yet' }),
      h('p', { class: 'muted', text: 'Databases are read about hourly by a helper on the Pi. Press Refresh; the result shows within a minute.' })));
    return;
  }
  const snap = data.snapshot;
  const c = data.counts;
  const dbs = snap.databases.filter((d) => !d.gone);
  const problems = dbs.filter((d) => d.problems.length);
  const oldBackup = dbs.filter((d) => d.problems.some(isBackupProblem));
  const tableCount = dbs.reduce((n, d) => n + d.tables.filter((t) => t.type === 'table').length, 0);
  const badIntegrity = dbs.filter((d) => d.exists && !d.error && d.integrity && !['ok', 'too slow'].includes(d.integrity)).length;

  view.append(...[
    h('section', { class: 'kpis' },
      kpi('Databases', c.databases, `found automatically · ${c.apps} ${c.apps === 1 ? 'app' : 'apps'}`),
      kpi('Total size', bytes(c.size), `${signed(c.growth_7d) || '+0 B'} in 7 days`),
      kpi('Integrity', `${c.integrity_ok} ok`, badIntegrity ? `${badIntegrity} with a problem` : `quick check, ${ago(data.age_s)}`, badIntegrity ? 'bad' : ''),
      kpi('Backups', oldBackup.length ? `${oldBackup.length} old` : `${c.with_backup} ok`,
        oldBackup.length ? oldBackup.slice(0, 2).map((d) => d.name).join(', ') : `${dbs.length - c.with_backup} without a copy found`, oldBackup.length ? 'warn' : ''),
      kpi('New this week', c.new, c.new ? dbs.filter((d) => d.new).slice(0, 2).map((d) => d.name).join(', ') : `${c.copies} copies and leftovers`)),
    tab === 'list' ? viewButtons([
      { key: 'all', label: 'All', count: snap.databases.length },
      { key: 'problem', label: 'Problems', count: problems.length },
      { key: 'new', label: 'New', count: c.new },
      { key: 'inuse', label: 'In use', count: dbs.filter(inUse).length },
      { key: 'notinuse', label: 'Not in use', count: dbs.length - dbs.filter(inUse).length },
    ], filter) : null,
    folderTabs([
      { key: 'list', label: 'Databases', count: problems.length || dbs.length, warn: problems.length > 0, href: '#/databases' },
      { key: 'structure', label: 'Structure', count: `${tableCount} tables`, href: '#/databases/structure' },
      { key: 'backups', label: 'Backups', count: c.with_backup, warn: oldBackup.length > 0, href: '#/databases/backups' },
      { key: 'copies', label: 'Copies and leftovers', count: c.copies, href: '#/databases/copies' },
    ], tab),
    h('div', { class: 'tabbody', role: 'tabpanel' }, ...(tab === 'structure' ? structureTab(snap) : tab === 'backups' ? backupsTab(snap)
      : tab === 'copies' ? copiesTab(snap) : listTab(snap))),
  ].filter(Boolean));
  const q = document.getElementById('db-q');
  if (q) {
    q.addEventListener('input', (e) => {
      query = e.target.value.toLowerCase();
      const pos = e.target.selectionStart;
      draw();
      const n = document.getElementById('db-q');
      n.focus();
      n.setSelectionRange(pos, pos);
    });
  }
  const pick = document.getElementById('db-pick');
  if (pick) pick.addEventListener('change', (e) => { selected = e.target.value; table = null; draw(); });
}

async function load() {
  try { data = await api.get('/api/databases'); fresh(data, 2 * 3600, 6 * 3600); draw(); } catch (e) {
    if (view) view.replaceChildren(h('div', { class: 'card empty' }, h('h2', { text: 'Could not load' }), h('p', { class: 'muted', text: e.message })));
  }
}

export const databases = {
  title: 'Databases',
  subtitle: 'SQLite files of the apps, opened read-only; rows are never read',
  async render(v, sub) {
    view = v;
    tab = TABS.includes(sub) ? sub : 'list';
    document.getElementById('refresh').hidden = false;
    await load();
  },
  route(sub) {
    tab = TABS.includes(sub) ? sub : 'list';
    draw();
  },
  async refresh() {
    const b = document.getElementById('refresh');
    b.disabled = true;
    try { await api.post('/api/refresh', {}); } catch { /* shown by load */ }
    await load();
    b.disabled = false;
    // The helper runs on request in the background; read again once it has had time to finish.
    setTimeout(() => { if (view) load(); }, 70000);
  },
  actions: {
    view(el) { filter = el.dataset.view; draw(); },
    select(el) { selected = el.dataset.key; table = null; draw(); },
    table(el) { table = el.dataset.key; draw(); },
  },
  leave() {
    view = null;
    for (const id of ['host', 'fresh', 'refresh']) document.getElementById(id).hidden = true;
  },
};
