"""Settings from the environment (the env file on the Pi). No secrets live here."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

LOOPBACK = ("127.0.0.1", "::1", "localhost")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    host: str = "127.0.0.1"
    port: int = 8097
    data_dir: Path = Path("/var/lib/smartdevops")
    backup_dir: str = ""
    backup_keep: int = 14
    secure_cookie: bool = True
    web_dir: Path = Path(__file__).resolve().parents[2] / "web"
    own_units: tuple[str, ...] = ()
    ports_file: Path = Path("/var/lib/smartdevops-ports/ports.json")
    dbs_file: Path = Path("/var/lib/smartdevops-dbs/dbs.json")
    apps_file: Path = Path("/var/lib/smartdevops-apps/apps.json")
    apps_conf: Path = Path("/etc/smartdevops/apps.conf")
    logs_file: Path = Path("/var/lib/smartdevops-logs/logs.json")
    handbook_file: Path = Path("/etc/smartdevops/handbook.md")
    # ALERT-1 (D101, D103): Telegram bot token and chat id (never shown or logged), summary time, quiet hours, cap
    telegram_token: str = field(default="", repr=False)
    telegram_chat: str = field(default="", repr=False)
    alert_summary: str = "07:00"
    alert_quiet: str = "23:00-07:00"
    alert_max_per_day: int = 6
    # PROJ-1/PROJ-2 (D134, D135, D141): the GitHub owners (accounts and organizations), one optional read-only token per
    # owner as (login, token) pairs (never shown or logged), the setting that holds each token (a name, not a secret),
    # hidden repositories (`name` or `owner/name`)
    github_owners: tuple[str, ...] = ()
    github_tokens: tuple[tuple[str, str], ...] = field(default=(), repr=False)
    github_token_names: tuple[tuple[str, str], ...] = ()
    github_deny: tuple[str, ...] = ()
    github_interval: int = 900

    @property
    def db_path(self) -> Path:
        return self.data_dir / "smartdevops.sqlite3"

    @property
    def ports_request(self) -> Path:
        """Touched by the app on Refresh; a root .path unit starts the ports helper (D24)."""
        return self.data_dir / "ports.request"


def token_setting(login: str) -> str:
    """The setting that holds the token of one GitHub owner: SDO_GITHUB_TOKEN_ and the login upper-cased, every other character an underscore."""
    return "SDO_GITHUB_TOKEN_" + re.sub(r"[^A-Z0-9]", "_", login.upper())


def _int(env: dict, key: str, default: int) -> int:
    raw = env.get(key, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError("%s must be a whole number" % key) from exc


def load(env: dict | None = None) -> Config:
    env = dict(os.environ if env is None else env)
    host = env.get("SDO_HOST", "127.0.0.1").strip() or "127.0.0.1"
    if host not in LOOPBACK:
        # Hard rule: private access only. The tailnet reaches the app through `tailscale serve`.
        raise ConfigError("SDO_HOST must be a loopback address (127.0.0.1 or ::1), got %r" % host)
    port = _int(env, "SDO_PORT", 8097)
    if not 1 <= port <= 65535:
        raise ConfigError("SDO_PORT is out of range")
    kw = dict(
        host=host,
        port=port,
        data_dir=Path(env.get("SDO_DATA_DIR", "").strip() or "/var/lib/smartdevops"),
        backup_dir=env.get("SDO_BACKUP_DIR", "").strip(),
        backup_keep=max(1, _int(env, "SDO_BACKUP_KEEP", 14)),
        secure_cookie=env.get("SDO_SECURE_COOKIE", "1").strip() != "0",
    )
    units = [u.strip().removesuffix(".service") for u in env.get("SDO_OWN_UNITS", "").split(",")]
    kw["own_units"] = tuple(u for u in units if u)
    ports = env.get("SDO_PORTS_FILE", "").strip()
    if ports:
        kw["ports_file"] = Path(ports)
    dbs = env.get("SDO_DBS_FILE", "").strip()
    if dbs:
        kw["dbs_file"] = Path(dbs)
    for env_key, kw_key in (("SDO_APPS_FILE", "apps_file"), ("SDO_APPS_CONF", "apps_conf"), ("SDO_LOGS_FILE", "logs_file"),
                           ("SDO_HANDBOOK_FILE", "handbook_file")):
        value = env.get(env_key, "").strip()
        if value:
            kw[kw_key] = Path(value)
    kw["telegram_token"] = env.get("SDO_TELEGRAM_TOKEN", "").strip()
    kw["telegram_chat"] = env.get("SDO_TELEGRAM_CHAT", "").strip()
    for env_key, kw_key, pattern in (("SDO_ALERT_SUMMARY", "alert_summary", r"\d{2}:\d{2}"),
                                     ("SDO_ALERT_QUIET", "alert_quiet", r"\d{2}:\d{2}-\d{2}:\d{2}|")):
        value = env.get(env_key, "").strip()
        if value or (kw_key == "alert_quiet" and env_key in env):   # an empty quiet setting means none
            if not re.fullmatch(pattern, value):
                raise ConfigError("%s must look like %s" % (env_key, "07:00" if kw_key == "alert_summary" else "23:00-07:00 (or empty for none)"))
            kw[kw_key] = value
    kw["alert_max_per_day"] = max(1, _int(env, "SDO_ALERT_MAX_PER_DAY", 6))
    owners: list[str] = []
    for part in env.get("SDO_GITHUB_OWNER", "").split(","):
        part = part.strip()
        if not part:
            continue
        if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9_-]{0,38})", part):
            raise ConfigError("SDO_GITHUB_OWNER must be GitHub account or organization names separated by commas")
        if part.lower() not in (o.lower() for o in owners):
            owners.append(part)
    by_setting: dict[str, str] = {}
    for login in owners:
        name = token_setting(login)
        if name in by_setting:
            raise ConfigError("SDO_GITHUB_OWNER: %s and %s would both use the setting %s; one of them cannot have its own token"
                              % (by_setting[name], login, name))
        by_setting[name] = login
    tokens, names = [], []
    for i, login in enumerate(owners):
        own = token_setting(login)
        token = env.get(own, "").strip()
        setting = own
        if not token and i == 0:                      # SDO_GITHUB_TOKEN belongs to the first owner; a per-owner setting wins
            token = env.get("SDO_GITHUB_TOKEN", "").strip()
            setting = "SDO_GITHUB_TOKEN"
        names.append((login, setting))
        if token:
            tokens.append((login, token))
    kw["github_owners"] = tuple(owners)
    kw["github_tokens"] = tuple(tokens)
    kw["github_token_names"] = tuple(names)
    deny = [n.strip() for n in env.get("SDO_GITHUB_DENY", "").split(",") if n.strip()]
    if any(not re.fullmatch(r"(?:[A-Za-z0-9](?:[A-Za-z0-9_-]{0,38})/)?[A-Za-z0-9._-]{1,100}", n) for n in deny):
        raise ConfigError("SDO_GITHUB_DENY must be repository names (name or owner/name) separated by commas")
    kw["github_deny"] = tuple(deny)
    kw["github_interval"] = max(300, _int(env, "SDO_GITHUB_INTERVAL", 900))
    web = env.get("SDO_WEB_DIR", "").strip()
    if web:
        kw["web_dir"] = Path(web)
    return Config(**kw)
