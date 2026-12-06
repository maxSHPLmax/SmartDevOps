"""PROJ-1 (D132 to D138): projects, "Where to continue" and handovers, read from GitHub (read-only) and cached in the store.

One reader thread asks GitHub (see github.py: GET only, api.github.com only) about the owner's repositories every
SDO_GITHUB_INTERVAL seconds. Per repository it reads only what D136 lists: CLAUDE.md, the files in docs/handover/,
docs/inception/queue.md, the `unit/*` branches and the open pull requests. Every text is masked before it is stored
and masked again on its way to a page. Project states are NOT added to "Needs a look", the alerts or the agent tools
(D137): this module is not imported by handbook.py, alerts.py or mcp.py.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, quote

from . import github, guide
from .mask import MASK, mask_log, mask_obj
from .store import Store, iso, utcnow

log = logging.getLogger(__name__)

DETAIL_HOURS = 6
MAX_PAGES = 5
MAX_HANDOVERS = 30
MAX_BRANCHES = 10
FILE_LIMIT = 64 * 1024
QUIET_DAYS = 30
FIRST_READ_DELAY = 60
REFRESH_GAP = 60
NAME = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
HANDOVER_NAME = re.compile(r"^handover-(\d{4}-\d{2}-\d{2})(?:-?[A-Za-z0-9]+)?\.md$")
GH_TOKEN = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")
STATES = ("proj-unmerged", "proj-handover-old", "proj-no-handover", "proj-quiet", "proj-current")
LOOK_SOON = ("proj-unmerged", "proj-handover-old", "proj-no-handover")
PILLS = {"proj-unmerged": ("unmerged work", "soon"), "proj-handover-old": ("old handover", "soon"),
         "proj-no-handover": ("no handover", "soon"), "proj-quiet": ("quiet", "info"), "proj-current": ("current", "fine"),
         "unread": ("not read yet", "info")}
SECTIONS = (("state", ("state",)), ("decisions", ("decisions", "what was decided")), ("items", ("open items", "open")),
            ("next", ("next step", "next")))


def clean(text) -> str:
    """Masking for every text from GitHub: the board's masks plus GitHub token shapes."""
    return mask_log(GH_TOKEN.sub(MASK, text or ""))


def _parse(ts):
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _day(text):
    try:
        return datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


# ---- parsing --------------------------------------------------------------------------------------

def what_it_is(text: str) -> str:
    """CLAUDE.md -> a short line: the first paragraph after the first heading (the heading if there is none), 300 characters at most."""
    heading, para, in_fence = "", [], False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if line.startswith("#"):
            if not heading:
                heading = line.lstrip("# ").strip()
            elif para:
                break
            continue
        if line.strip():
            if heading or para:
                para.append(line.strip())
        elif para:
            break
    out = " ".join(para) or heading
    return clean(out)[:300]


def count_units(text: str) -> int:
    return sum(1 for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith(("#", ">")))


def _items(lines: list[str]) -> list[str]:
    """A section's lines -> a list: bullets (continuation lines joined) or, with none, paragraphs."""
    bullets, paras, cur, para = [], [], None, []
    for ln in lines:
        m = re.match(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$", ln)
        if m:
            if cur is not None:
                bullets.append(cur)
            cur = m.group(1).strip()
        elif ln.strip():
            if cur is not None and ln.startswith((" ", "\t")):
                cur += " " + ln.strip()
            else:
                para.append(ln.strip())
        else:
            if para:
                paras.append(" ".join(para))
                para = []
    if cur is not None:
        bullets.append(cur)
    if para:
        paras.append(" ".join(para))
    return [clean(x)[:400] for x in (bullets or paras)][:20]


def parse_handover(file: str, text: str, commit_date: str | None = None) -> dict:
    """date, title, sections (state, decisions, items, next: lists of text), prompt and the masked body of one handover file."""
    m = HANDOVER_NAME.match(file)
    date = m.group(1) if m and _day(m.group(1)) else None
    named = bool(date)
    if not named:
        date = commit_date
    title, in_fence, cur, prompt_done = None, False, None, False
    buckets: dict[str, list[str]] = {k: [] for k, _ in SECTIONS}
    prompt, prompt_open, prompt_lines = "", False, []
    for line in text.splitlines():
        fence = line.strip().startswith("```")
        if fence and cur == "prompt" and not prompt_done:
            if prompt_open:
                prompt, prompt_done, prompt_open = "\n".join(prompt_lines).strip(), True, False
            else:
                prompt_open = True
            continue
        if fence:
            in_fence = not in_fence
        if not in_fence and not fence and line.startswith("## "):
            head = line[3:].strip().lower()
            cur = None
            if head.startswith("prompt"):
                cur = "prompt" if not prompt_done else None
            else:
                for key, starts in SECTIONS:
                    if head.startswith(starts):
                        cur = key
                        break
            continue
        if not in_fence and not fence and named and title is None and line.startswith("# "):
            title = clean(line[2:].strip())[:200]
            continue
        if cur == "prompt":
            if prompt_open:
                prompt_lines.append(line)
        elif cur in buckets and not fence:
            buckets[cur].append(line)
    if prompt_open and not prompt_done:          # a block that never closed: take what was read
        prompt = "\n".join(prompt_lines).strip()
    return {"date": date, "title": title, "sections": {k: _items(v) for k, v in buckets.items()},
            "prompt": clean(prompt)[:8000], "body": clean(text)[:FILE_LIMIT]}


# ---- state ----------------------------------------------------------------------------------------

def newest(handovers: list[dict]) -> dict | None:
    dated = [h for h in handovers if h.get("date")]
    return max(dated, key=lambda h: (h["date"], h["file"])) if dated else None


def state_of(p: dict, handovers: list[dict], now: datetime) -> str:
    """First match wins (D137): unmerged work, old handover, no handover, quiet, current."""
    if p.get("unmerged"):
        return "proj-unmerged"
    pushed = _parse(p.get("pushed_at"))
    last = newest(handovers)
    if last and pushed:
        end = _day(last["date"])
        if end is not None and pushed - (end + timedelta(days=1)) > timedelta(days=1):
            return "proj-handover-old"
    if not handovers:
        return "proj-no-handover"
    if pushed and now - pushed >= timedelta(days=QUIET_DAYS):
        return "proj-quiet"
    return "proj-current"


def _short_date(text: str | None) -> str | None:
    d = _day((text or "")[:10])
    return "%d %s" % (d.day, d.strftime("%b")) if d else None


# ---- the reader -----------------------------------------------------------------------------------

class _Stop(Exception):
    """The whole cycle stops: bad token, rate limit, no network."""


class _RepoError(Exception):
    """One repository could not be read; the others go on."""


class Reader:
    def __init__(self, store: Store, owner: str = "", token: str = "", deny=(), interval: int = 900,
                 opener=None, now=utcnow, tz=None):
        self.store = store
        self.owner, self.token = owner, token
        self.deny = {d.lower() for d in deny}
        self.interval = max(300, int(interval))
        self.opener = opener
        self.now = now
        self.tz = tz
        self.lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self.owner)

    # settings kept as JSON in the settings table
    def _get(self, key, default):
        raw = self.store.get_setting(key)
        try:
            return json.loads(raw) if raw else default
        except ValueError:
            return default

    def _put(self, key, value) -> None:
        self.store.set_setting(key, json.dumps(value))

    def _call(self, path: str, etag: str | None = None, allow_missing: bool = False) -> github.Reply:
        r = github.get(path, self.token, etag, self.opener, self.tz)
        if r.ok or r.not_modified or (r.missing and allow_missing):
            return r
        if r.status == 401 or r.rate_limited or r.error in ("timeout", "no network"):
            raise _Stop(r)
        raise _RepoError(r.error or "HTTP %d" % r.status)

    # ---- one cycle ----
    def read(self, force: bool = False) -> bool:
        """One reading. Returns False when it did nothing (off, or waiting for the rate limit to reset)."""
        if not self.configured:
            return False
        with self.lock:
            now = self.now()
            old = self._get("github_status", {})
            if old.get("reset") and now.timestamp() < old["reset"]:
                return False
            status = {"at": iso(now), "error": "", "reset": None, "token_rejected": False, "errors": {}}
            try:
                repos = self._list(status)
                self._sync(repos, force, now, status)
            except _Stop as stop:
                r = stop.args[0]
                status["error"] = "token not accepted" if r.status == 401 else r.error
                status["token_rejected"] = r.status == 401
                status["reset"] = r.reset
            except Exception:          # a bug must not kill the thread; the reason is generic, never the URL
                log.exception("projects reading failed")
                status["error"] = "internal error"
            self._put("github_status", status)
            return True

    def _list(self, status: dict) -> list[dict]:
        path = ("/user/repos?affiliation=owner&per_page=100" if self.token
                else "/users/%s/repos?per_page=100&type=owner" % quote(self.owner, safe=""))
        cache = self._get("github_list", {})
        pages, out, seen = {}, [], 0
        while path and seen < MAX_PAGES:
            seen += 1
            old = cache.get(path) or {}
            try:
                r = self._call(path, old.get("etag"))
            except _RepoError as exc:
                raise _Stop(github.Reply(error=str(exc))) from exc
            if r.not_modified and old:
                page = old
            else:
                rows = [{k: g.get(k) for k in ("name", "private", "description", "default_branch", "pushed_at", "fork", "archived")}
                        for g in (r.data if isinstance(r.data, list) else []) if isinstance(g, dict) and NAME.match(str(g.get("name") or ""))]
                page = {"etag": r.etag, "next": r.next_page, "repos": rows}
            pages[path] = page
            out += page["repos"]
            path = page.get("next")
        self._put("github_list", pages)
        return out

    def _wanted(self, g: dict) -> bool:
        return not g.get("fork") and not g.get("archived") and str(g["name"]).lower() not in self.deny

    def _sync(self, repos: list[dict], force: bool, now: datetime, status: dict) -> None:
        wanted = [g for g in repos if self._wanted(g)]
        names = {g["name"] for g in wanted}
        with self.store.lock:
            conn = self.store.open()
            try:
                have = {r["repo"]: dict(r) for r in conn.execute("SELECT * FROM project")}
                for gone in set(have) - names:                       # left the account, forks, archived, deny-listed
                    conn.execute("DELETE FROM project WHERE repo = ?", (gone,))
                    conn.execute("DELETE FROM handover WHERE repo = ?", (gone,))
                conn.commit()
            finally:
                conn.close()
        for g in wanted:
            row = have.get(g["name"])
            due = (force or row is None or row["pushed_at"] != g.get("pushed_at") or not row["details_at"] or row["error"]
                   or (_parse(row["details_at"]) or now) <= now - timedelta(hours=DETAIL_HOURS))
            if not due:
                continue
            try:
                self._read_repo(g, row, now)
            except _RepoError as exc:
                status["errors"][g["name"]] = str(exc)
                self._save_project(g, row, error=str(exc))

    def _save_project(self, g, row, error="", **kw) -> None:
        vals = {"private": int(bool(g.get("private"))), "description": clean(g.get("description") or "")[:300],
                "default_branch": g.get("default_branch") or "main", "pushed_at": g.get("pushed_at"), "error": error or None}
        old = row or {}
        for k in ("what", "units", "open_prs", "unmerged", "etag", "details_at"):
            vals[k] = kw.get(k, old.get(k))
        with self.store.lock:
            conn = self.store.open()
            try:
                conn.execute("INSERT INTO project (repo, private, description, default_branch, pushed_at, what, units, open_prs, unmerged, etag, details_at, error) "
                             "VALUES (:repo, :private, :description, :default_branch, :pushed_at, :what, :units, :open_prs, :unmerged, :etag, :details_at, :error) "
                             "ON CONFLICT(repo) DO UPDATE SET private = excluded.private, description = excluded.description, "
                             "default_branch = excluded.default_branch, pushed_at = excluded.pushed_at, what = excluded.what, units = excluded.units, "
                             "open_prs = excluded.open_prs, unmerged = excluded.unmerged, etag = excluded.etag, details_at = excluded.details_at, "
                             "error = excluded.error", {"repo": g["name"], **vals})
                conn.commit()
            finally:
                conn.close()

    def _read_repo(self, g: dict, row: dict | None, now: datetime) -> None:
        base = "/repos/%s/%s" % (quote(self.owner, safe=""), quote(g["name"], safe=""))
        default = g.get("default_branch") or "main"
        text = github.file_text(self._call(base + "/contents/CLAUDE.md", allow_missing=True))
        what = what_it_is(text[0]) if text else None
        # handovers: the folder listing is conditional on its ETag; a file is read only when its sha is new
        listing = self._call(base + "/contents/docs/handover", (row or {}).get("etag"), allow_missing=True)
        etag = (row or {}).get("etag")
        files = None
        if listing.missing:
            files, etag = [], None
        elif listing.ok:
            etag = listing.etag
            files = [f for f in (listing.data if isinstance(listing.data, list) else [])
                     if isinstance(f, dict) and f.get("type") == "file" and str(f.get("name", "")).endswith(".md") and NAME.match(str(f.get("name")))]
        if files is not None:
            self._read_handovers(base, g["name"], files)
        queue = github.file_text(self._call(base + "/contents/docs/inception/queue.md", allow_missing=True))
        branches = self._call(base + "/branches?per_page=100")
        unit = [b["name"] for b in (branches.data if isinstance(branches.data, list) else [])
                if isinstance(b, dict) and str(b.get("name", "")).startswith("unit/")][:MAX_BRANCHES]
        ahead = []
        for b in unit:
            if not re.fullmatch(r"[A-Za-z0-9._/-]{1,100}", b):
                continue
            r = github.get("%s/compare/%s...%s?per_page=1" % (base, quote(default, safe=""), quote(b, safe="/")), self.token, None, self.opener, self.tz)
            if r.rate_limited or r.status == 401 or r.error in ("timeout", "no network"):
                raise _Stop(r)
            # an answer too large for the read limit means a big difference: the branch is ahead
            if (r.ok and isinstance(r.data, dict) and (r.data.get("ahead_by") or 0) > 0) or r.error == "answer too large":
                ahead.append(b)
            elif not r.ok:
                raise _RepoError(r.error or "HTTP %d" % r.status)
        pulls = self._call(base + "/pulls?state=open&per_page=100")
        self._save_project(g, row, what=what, units=count_units(queue[0]) if queue else None,
                           open_prs=len(pulls.data) if isinstance(pulls.data, list) else 0,
                           unmerged=json.dumps(ahead), etag=etag, details_at=iso(now))

    def _read_handovers(self, base: str, repo: str, files: list[dict]) -> None:
        def key(f):
            m = HANDOVER_NAME.match(f["name"])
            return (1, m.group(1), f["name"]) if m else (0, "", f["name"])
        chosen = sorted(files, key=key, reverse=True)[:MAX_HANDOVERS]
        with self.store.lock:
            conn = self.store.open()
            try:
                have = {r["file"]: r["sha"] for r in conn.execute("SELECT file, sha FROM handover WHERE repo = ?", (repo,))}
            finally:
                conn.close()
        rows = []
        for f in chosen:
            if have.get(f["name"]) == f.get("sha") and f.get("sha"):
                continue
            text = github.file_text(self._call(base + "/contents/docs/handover/" + quote(f["name"], safe=""), allow_missing=True))
            if text is None:
                continue
            commit_date = None
            if not HANDOVER_NAME.match(f["name"]):
                c = self._call(base + "/commits?per_page=1&path=" + quote("docs/handover/" + f["name"], safe=""), allow_missing=True)
                try:
                    commit_date = str(c.data[0]["commit"]["committer"]["date"])[:10]
                except (TypeError, KeyError, IndexError):
                    commit_date = None
            rows.append((repo, f["name"], f.get("sha") or text[1], parse_handover(f["name"], text[0], commit_date)))
        keep = {f["name"] for f in chosen}
        with self.store.lock:
            conn = self.store.open()
            try:
                for repo_, file, sha, p in rows:
                    conn.execute("INSERT INTO handover (repo, file, date, title, sha, sections, prompt, body) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                                 "ON CONFLICT(repo, file) DO UPDATE SET date = excluded.date, title = excluded.title, sha = excluded.sha, "
                                 "sections = excluded.sections, prompt = excluded.prompt, body = excluded.body",
                                 (repo_, file, p["date"], p["title"], sha, json.dumps(p["sections"]), p["prompt"], p["body"]))
                for (file,) in conn.execute("SELECT file FROM handover WHERE repo = ?", (repo,)).fetchall():
                    if file not in keep:
                        conn.execute("DELETE FROM handover WHERE repo = ? AND file = ?", (repo, file))
                conn.commit()
            finally:
                conn.close()

    # ---- the thread and the Refresh button ----
    def start(self) -> threading.Thread | None:
        if not self.configured:
            return None

        def loop():
            time.sleep(FIRST_READ_DELAY)
            while True:
                try:
                    self.read()
                except Exception:
                    log.exception("projects thread failed")
                time.sleep(self.interval)

        t = threading.Thread(target=loop, name="projects", daemon=True)
        t.start()
        return t

    def refresh(self) -> bool:
        """The Refresh button: a forced reading in the background when the last one is older than 60 s."""
        if not self.configured:
            return False
        at = _parse(self._get("github_status", {}).get("at"))
        if at and (self.now() - at).total_seconds() < REFRESH_GAP:
            return False
        if self.lock.locked():
            return False
        threading.Thread(target=self.read, kwargs={"force": True}, name="projects-refresh", daemon=True).start()
        return True

    # ---- what the pages get ----
    def _rows(self):
        with self.store.lock:
            conn = self.store.open()
            try:
                projects = [dict(r) for r in conn.execute("SELECT * FROM project ORDER BY repo")]
                handovers = [dict(r) for r in conn.execute("SELECT repo, file, date, title, sha, sections, prompt FROM handover")]
            finally:
                conn.close()
        return projects, handovers

    def _notice(self, status: dict) -> dict | None:
        if status.get("reset"):
            return {"kind": "proj-rate-limit", "text": "GitHub rate limit, resets %s" % github.reset_text(status["reset"], self.tz),
                    "subject": {"reset": github.reset_text(status["reset"], self.tz)}}
        if status.get("token_rejected"):
            return {"kind": "proj-token-rejected", "text": "GitHub does not accept the token", "subject": {}}
        if status.get("error"):
            return {"kind": "proj-github-error", "text": "GitHub: %s" % status["error"], "subject": {"reason": status["error"]}}
        return None

    def _url(self, repo: str, default: str, file: str) -> str:
        return "https://github.com/%s/%s/blob/%s/docs/handover/%s" % (quote(self.owner, safe=""), quote(repo, safe=""),
                                                                        quote(default or "main", safe="/"), quote(file, safe=""))

    def _handover_row(self, h: dict, default: str, latest: bool) -> dict:
        return {"repo": h["repo"], "file": h["file"], "date": h["date"], "title": h["title"], "latest": latest,
                "sections": json.loads(h["sections"] or "{}"), "prompt": h["prompt"] or "",
                "url": self._url(h["repo"], default, h["file"])}

    def projects_view(self) -> dict:
        now = self.now()
        status = self._get("github_status", {})
        base = {"off": not self.configured, "owner_set": self.configured, "has_access": bool(self.token), "notice": None,
                "taken_at": status.get("at"), "page_marks": [], "projects": [],
                "counts": {"projects": 0, "current": 0, "look_soon": 0, "branches": 0, "hidden": 0}}
        if not self.configured:
            base["notice"] = {"text": "Projects off: no GitHub owner set"}
            return base
        at = _parse(status.get("at"))
        base["age_s"] = int((now - at).total_seconds()) if at else None
        n = self._notice(status)
        if n:
            base["notice"] = {"text": n["text"]}
            base["page_marks"].append(_mark(n["kind"], n["text"], n["subject"]))
        projects, handovers = self._rows()
        by_repo: dict[str, list[dict]] = {}
        for h in handovers:
            by_repo.setdefault(h["repo"], []).append(h)
        rows = []
        for p in projects:
            hs = by_repo.get(p["repo"], [])
            latest = newest(hs)
            unmerged = json.loads(p["unmerged"] or "[]")
            read = bool(p["details_at"])
            state = state_of({**p, "unmerged": unmerged}, hs, now) if read else "unread"
            pushed = _parse(p["pushed_at"])
            subject = {"repo": p["repo"], "default": p["default_branch"], "branches": unmerged,
                       "handover": _short_date(latest["date"]) if latest else None, "pushed": _short_date(p["pushed_at"]),
                       "days": ((now - pushed).days if state == "proj-quiet" else
                                max(0, (pushed - _day(latest["date"])).days) if latest and pushed and _day(latest["date"]) else None)}
            label, level = PILLS[state]
            if state == "proj-quiet":
                label = "quiet %d days" % subject["days"]
            marks = []
            if state in STATES:
                marks.append(_mark(state, label, subject))
            if p["error"]:
                marks.append(_mark("proj-github-error", "read failed: %s" % p["error"], {"repo": p["repo"], "reason": p["error"]}))
            row = {"repo": p["repo"], "private": bool(p["private"]), "description": p["description"], "default_branch": p["default_branch"],
                   "pushed_at": p["pushed_at"], "what": p["what"], "units": p["units"], "open_prs": p["open_prs"], "unmerged": unmerged,
                   "state": state, "pill": {"label": label, "level": level}, "marks": marks, "error": p["error"],
                   "handovers": len(hs), "latest": self._handover_row(latest, p["default_branch"], True) if latest else None,
                   "github": "https://github.com/%s/%s" % (quote(self.owner, safe=""), quote(p["repo"], safe=""))}
            rows.append(row)
        rows.sort(key=lambda r: r["pushed_at"] or "", reverse=True)
        cache = self._get("github_list", {})
        hidden = sum(1 for page in cache.values() for g in page.get("repos", [])
                     if str(g["name"]).lower() in self.deny and not g.get("fork") and not g.get("archived"))
        base["projects"] = rows
        base["counts"] = {"projects": len(rows), "current": sum(1 for r in rows if r["state"] == "proj-current"),
                          "look_soon": sum(1 for r in rows if r["state"] in LOOK_SOON), "hidden": hidden,
                          "branches": sum(len(r["unmerged"]) for r in rows)}
        return mask_obj(base)

    def handovers_view(self, query: str = "") -> dict:
        """Every handover of every project, newest first. `query` is the Handovers page's search over the masked text."""
        view = self.projects_view()
        out = {k: view.get(k) for k in ("off", "notice", "taken_at", "age_s", "page_marks")}
        out["handovers"], out["projects"] = [], []
        if view["off"]:
            return out
        params = parse_qs(query or "")
        q = (params.get("q") or [""])[0].strip().lower()[:100]
        want = {"repo": (params.get("repo") or [""])[0], "file": (params.get("file") or [""])[0]}
        now = self.now()
        with self.store.lock:
            conn = self.store.open()
            try:
                rows = [dict(r) for r in conn.execute("SELECT repo, file, date, title, sha, sections, prompt, body FROM handover")]
            finally:
                conn.close()
        meta = {p["repo"]: p for p in view["projects"]}
        latest = {r: (newest([h for h in rows if h["repo"] == r]) or {}).get("file") for r in meta}
        out["projects"] = sorted(meta)
        for h in sorted(rows, key=lambda h: (h["date"] or "", h["file"]), reverse=True):
            p = meta.get(h["repo"])
            if p is None:
                continue
            if q and q not in (h["body"] or "").lower() and q not in h["repo"].lower():
                continue
            row = self._handover_row(h, p["default_branch"], latest.get(h["repo"]) == h["file"])
            if row["latest"] and p["state"] == "proj-unmerged":
                pushed, end = _parse(p["pushed_at"]), _day(h["date"] or "")
                if pushed and end and pushed > end + timedelta(days=1):
                    row["note"] = "The branch %s is newer than this handover and not merged. Read the branch before you continue." % p["unmerged"][0]
            if want["repo"] == h["repo"] and want["file"] == h["file"]:
                row["body"] = h["body"]
            out["handovers"].append(row)
        return mask_obj(out)


def _mark(kind: str, label: str, subject: dict) -> dict:
    g = guide.guide_for(kind, subject, "projects")
    return {"kind": kind, "label": label, "subject": subject, "guide": g, "level": g["serious"]["level"] if g else "soon"}
