// Small formatting helpers shared by the pages.
export function bytes(n) {
  if (n === null || n === undefined) return '?';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  let neg = n < 0;
  n = Math.abs(n);
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i += 1; }
  return `${neg ? '-' : ''}${n.toFixed(i >= 3 ? 1 : 0)} ${u[i]}`;
}

export function ago(seconds) {
  if (seconds === null || seconds === undefined) return 'unknown';
  if (seconds < 60) return 'just now';
  if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)} h ago`;
  return `${Math.round(seconds / 86400)} d ago`;
}

export function until(isoText) {
  if (!isoText) return '';
  const s = Math.round((Date.parse(isoText) - Date.now()) / 1000);
  if (s <= 60) return 'now';
  if (s < 3600) return `in ${Math.round(s / 60)} min`;
  if (s < 86400) return `in ${Math.round(s / 3600)} h`;
  return `in ${Math.round(s / 86400)} d`;
}

export function since(isoText) {
  if (!isoText) return '—';
  const s = Math.max(0, Math.round((Date.now() - Date.parse(isoText)) / 1000));
  const d = Math.floor(s / 86400), hr = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  if (d) return `${d} d ${hr} h`;
  if (hr) return `${hr} h ${m} min`;
  return `${m} min`;
}

export function localTime(isoText, withDay = false) {
  if (!isoText) return '?';
  const opt = withDay ? { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' } : { hour: '2-digit', minute: '2-digit' };
  return new Date(isoText).toLocaleString(undefined, opt);
}

// Top bar: snapshot age dot and text (amber after 15 min, red after 1 h for host; pages may pass other limits).
export function fresh(d, warnAfter = 900, badAfter = 3600) {
  const age = d && d.age_s !== undefined && d.age_s !== null ? d.age_s : Infinity;
  document.getElementById('fresh').hidden = false;
  document.getElementById('fresh-dot').className = `dot ${age > badAfter ? 'bad' : age > warnAfter ? 'warn' : ''}`;
  document.getElementById('fresh-text').textContent = d && d.taken_at ? `Snapshot ${ago(age)}` : 'No snapshot yet';
}

// Menu badge on Logs (S6): error groups of the last 24 hours; hidden at 0.
export function setLogsBadge(n) {
  const b = document.getElementById('logs-badge');
  if (!b) return;
  b.hidden = !n;
  b.textContent = n ? String(n) : '';
}
