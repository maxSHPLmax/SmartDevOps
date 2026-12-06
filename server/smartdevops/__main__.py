"""Command line: python3 -m smartdevops serve | migrate | set-password | backup"""
from __future__ import annotations

import argparse
import getpass
import logging
import sys

from . import version
from .auth import Auth, PasswordRuleError
from .backup import BackupError, run_backup
from .config import ConfigError, load
from .store import Store


def _ts(text) -> float:
    """'2026-12-04T11:52:00Z' -> seconds, for sorting; 0 when missing."""
    from datetime import datetime, timezone
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return 0.0


def build_app(config, collector=None, services=None, databases=None, apps=None, network=None, logs=None, alerts=None, projects=None, start=False):
    """Build the app with every unit's routes. Later units hook in here."""
    import os

    import re

    from . import collect_apps, collect_databases, collect_host, collect_logs, collect_network, collect_services, guide, handbook, marks
    from .web import App, Raw

    store = Store(config.db_path)
    store.setup()
    auth = Auth(store)
    app = App(config, auth)
    app.store = store

    # S1: health of the Pi
    if collector is None:
        mount = os.path.dirname(config.backup_dir.rstrip("/")) if config.backup_dir else ""
        collector = collect_host.HostCollector(store, backup_mount=mount)
    app.collector = collector

    # S2: services, timers, ports
    if services is None:
        services = collect_services.ServicesCollector(
            store, own_units=config.own_units, ports_file=config.ports_file, ports_request=config.ports_request)
    app.services = services

    # S3: databases (the root helper writes the file; the Refresh request file starts it too)
    if databases is None:
        databases = collect_databases.DatabasesCollector(store, dbs_file=config.dbs_file, own_store=config.db_path,
                                                         backup_dir=config.backup_dir)
    app.databases = databases

    # S4: apps and host services (the root apps helper writes the git data; the Refresh request file starts it too)
    if apps is None:
        apps = collect_apps.AppsCollector(store, own_units=config.own_units, apps_file=config.apps_file,
                                          conf_file=config.apps_conf, ports_file=config.ports_file)
    app.apps = apps

    # S5: network (entry points, connections, outside services) from the ports helper's file
    if network is None:
        network = collect_network.NetworkCollector(store, own_units=config.own_units, ports_file=config.ports_file)
    app.network = network

    # S6: logs (the root logs helper writes the masked groups; the Refresh request file starts it too)
    if logs is None:
        logs = collect_logs.LogsCollector(store, own_units=config.own_units, logs_file=config.logs_file)
    app.logs = logs

    def overview_payload():
        data = collect_host.overview(store)
        view = collect_services.services_view(store)
        dbv = collect_databases.databases_view(store)
        apv = collect_apps.apps_view(store)
        nwv = collect_network.network_view(store)
        lgv = collect_logs.logs_view(store)
        extra = (collect_network.attention(nwv) + collect_apps.attention(apv) + collect_databases.attention(dbv)
                 + collect_logs.attention(lgv))
        if lgv.get("snapshot"):
            live = [g for g in lgv["snapshot"]["groups"] if g["n24"]]
            rank = lambda g: (g["level"] != "err", g["kind"] != "own", -(_ts(g.get("last_seen"))))
            data["logs"] = {"counts": lgv["counts"],
                            "top": [{k: g.get(k) for k in ("unit", "user_unit", "app", "kind", "level", "message", "n24", "last_seen", "new")}
                                    for g in sorted(live, key=rank)[:3]]}
        if nwv.get("snapshot"):
            live = [e for e in nwv["snapshot"]["entries"] if not e.get("gone")]
            rank = lambda e: (not e.get("new"), {"public": 0, "lan": 1, "tailnet": 2}.get(e["reach"], 3),
                              e.get("level") != "bad", e["entry"])
            data["network"] = {"counts": nwv["counts"],
                               "top": [{"entry": e["entry"], "kind": e["kind"], "reach": e["reach"], "app": e.get("app"),
                                        "new": e["new"], "level": e.get("level"),
                                        "answer": (e.get("answer") or {}).get("level")}
                                       for e in sorted([e for e in live if e["reach"] != "tailnet" or e.get("new")], key=rank)[:4]]}
        if apv.get("snapshot"):
            rank = lambda a: (not a["problems"], a["name"])
            data["apps"] = {"counts": apv["counts"],
                            "top": [{"name": a["name"], "state": a["state"], "version": a["version"].get("text"),
                                     "health": a.get("health"), "problems": a["problems"]}
                                    for a in sorted(apv["snapshot"]["apps"], key=rank)[:4]]}
        if dbv.get("snapshot"):
            dbs = dbv["snapshot"]["databases"]
            data["databases"] = {"counts": dbv["counts"],
                                 "top": [{"name": d["name"], "app": d["app"], "size": (d.get("size") or 0) + (d.get("wal_size") or 0),
                                          "problems": d["problems"], "new": d["new"]}
                                         for d in sorted([d for d in dbs if not d.get("gone")], key=lambda d: (not d["problems"], -((d.get("size") or 0))))[:4]]}
        if view.get("snapshot"):
            extra = collect_services.attention(view) + extra
        if extra:
            data["attention"] = sorted(data.get("attention", []) + extra,
                                       key=lambda i: {"bad": 0, "warn": 1}.get(i["level"], 2))
            guide.with_guides(data["attention"])           # GUIDE-1: what to do, with commands to copy
            if data.get("status") not in (None, "unknown"):
                levels = {i["level"] for i in data["attention"]} - {"info"}
                data["status"] = "bad" if "bad" in levels else "warn" if levels else "ok"
        if view.get("snapshot"):
            units = view["snapshot"]["units"]
            rank = lambda u: (u["active"] != "failed", -u.get("restarts_24h", 0), not u["own"], u["name"])
            data["services"] = {"counts": view["counts"],
                                "top": [{k: u[k] for k in ("name", "active", "since", "restarts_24h", "own")}
                                        for u in sorted(units, key=rank)[:4]]}
        return data

    app.get("/api/overview", lambda r: (200, overview_payload()))
    # GUIDE-1b (D125): every mark on a page carries its kind and guidance
    app.get("/api/services", lambda r: (200, marks.services(collect_services.services_view(store))))
    app.get("/api/databases", lambda r: (200, marks.databases(collect_databases.databases_view(store))))
    app.get("/api/apps", lambda r: (200, marks.apps(collect_apps.apps_view(store))))
    app.get("/api/network", lambda r: (200, marks.network(collect_network.network_view(store))))
    app.get("/api/logs", lambda r: (200, marks.logs(collect_logs.logs_view(store))))

    # AG-1: the infrastructure handbook, put together on request from the latest snapshots (D76 to D84)
    def handbook_json(_r):
        doc = handbook.build(store, config.handbook_file)
        doc["lines"] = len(handbook.to_markdown(doc).splitlines())
        return 200, doc

    def handbook_md(_r):
        doc = handbook.build(store, config.handbook_file)
        name = re.sub(r"[^A-Za-z0-9-]", "-", doc.get("host") or "pi")[:40]
        return 200, Raw(handbook.to_markdown(doc).encode("utf-8"), "text/markdown; charset=utf-8",
                        {"Content-Disposition": 'attachment; filename="handbook-%s-%s.md"' % (name, doc["written_at"][:10])})

    app.get("/api/handbook", handbook_json)

    # AG-2: the read-only MCP endpoint for agents (D86 to D96) and its page data
    from . import agents, mcp
    app.mcp = mcp.Server(store, config.handbook_file)

    def agents_view(r):
        host = r.h.headers.get("Host") or "<this board>"
        return 200, {"endpoint": "https://%s/mcp" % host, "tools": [{"name": t["name"], "description": t["description"]} for t in mcp.TOOLS],
                     "versions": list(mcp.SUPPORTED), "tokens": agents.list_tokens(store), "calls": agents.recent_calls(store)}

    app.get("/api/agents", agents_view)

    # ALERT-1: Telegram alerts with counts and area names only (D99 to D107)
    if alerts is None:
        alerts = make_alerts(config, store)
    app.alerts = alerts
    app.get("/api/alerts", lambda r: (200, alerts.view()))

    def mute(r):
        b = r.body if isinstance(r.body, dict) else {}
        key = b.get("id")
        if not isinstance(key, str) or not key:
            return 400, {"error": "id needed"}
        days = b.get("days", 7)
        if not isinstance(days, int) or isinstance(days, bool):
            return 400, {"error": "days must be a whole number"}
        return (200, {"ok": True}) if alerts.mute(key, days) else (404, {"error": "no open item with that key"})

    def unmute(r):
        b = r.body if isinstance(r.body, dict) else {}
        key = b.get("id")
        if not isinstance(key, str) or not key:
            return 400, {"error": "id needed"}
        return (200, {"ok": True}) if alerts.unmute(key) else (404, {"error": "no open item with that key"})

    app.post("/api/alerts/mute", mute)
    app.post("/api/alerts/unmute", unmute)
    app.get("/api/handbook.md", handbook_md)

    # PROJ-1: projects and handovers read from GitHub (read-only). Not part of "Needs a look", the alerts or the agent tools (D137).
    from urllib.parse import urlsplit
    if projects is None:
        projects = make_projects(config, store)
    app.projects = projects
    app.get("/api/projects", lambda r: (200, projects.projects_view()))
    app.get("/api/handovers", lambda r: (200, projects.handovers_view(urlsplit(r.h.path).query)))

    def refresh(_r):
        ran = collector.refresh()
        services.refresh(request_ports=True)     # the request file also starts the databases helper
        databases.refresh()
        apps.refresh()
        network.refresh()        # reads the current ports file; the helper's fresh one is picked up when written
        logs.refresh()           # the same: the logs helper's new file is picked up within a minute
        projects.refresh()       # a reading of GitHub in the background, at most once a minute
        return 200, {"ran": ran, **overview_payload()}

    app.post("/api/refresh", refresh)
    if start:
        collector.start()
        services.start()
        databases.start()
        apps.start()
        network.start()
        logs.start()
        alerts.start()
        projects.start()
    return app


def make_projects(config, store):
    from . import projects
    return projects.Reader(store, owners=config.github_owners, tokens=dict(config.github_tokens),
                           token_names=dict(config.github_token_names), deny=config.github_deny,
                           interval=config.github_interval)


def make_alerts(config, store):
    from . import alerts
    return alerts.Engine(store, token=config.telegram_token, chat=config.telegram_chat, summary=config.alert_summary,
                         quiet=config.alert_quiet, max_per_day=config.alert_max_per_day)


def alert_test(config) -> int:
    """D106: one test message from the Pi; prints 'sent' or the short reason (never the token)."""
    store = Store(config.db_path)
    store.setup()
    ok, reason = make_alerts(config, store).test()
    print(reason)
    return 0 if ok else 1


def agent_token(config, argv: list[str]) -> int:
    """AG-2 (D88): tokens are made and removed only on the Pi, as the smartdevops user."""
    from . import agents
    store = Store(config.db_path)
    store.setup()
    if argv[:1] == ["list"] and len(argv) == 1:
        rows = agents.list_tokens(store)
        for t in rows:
            print("%-40s made %s  last used %s" % (t["name"], t["created_at"], t["last_used_at"] or "never"))
        if not rows:
            print("No agent token yet. Add one: smartdevops-agent-token add <name>")
        return 0
    if len(argv) == 2 and argv[0] == "add":
        try:
            token = agents.add_token(store, argv[1])
        except agents.TokenError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print("Token for %s (shown once; it is stored only as a hash):" % argv[1])
        print()
        print("  " + token)
        print()
        print("On the computer where the agent runs (user settings, never a project's .mcp.json):")
        print('  claude mcp add --scope user --transport http smartdevops https://<this board>/mcp --header "Authorization: Bearer %s"' % token)
        return 0
    if len(argv) == 2 and argv[0] == "remove":
        if agents.remove_token(store, argv[1]):
            print("Removed %s." % argv[1])
            return 0
        print("No token named %s." % argv[1], file=sys.stderr)
        return 1
    print("Use: smartdevops-agent-token add <name> | remove <name> | list", file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="smartdevops", description="Read-only board of the Pi backend.")
    p.add_argument("command", choices=["serve", "migrate", "set-password", "backup", "version", "agent-token", "alert-test"])
    p.add_argument("args", nargs="*", help="agent-token: add <name> | remove <name> | list")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        config = load()
    except ConfigError as exc:
        print("Settings error: %s" % exc, file=sys.stderr)
        return 2

    if args.command == "version":
        print(version())
        return 0
    if args.command == "migrate":
        applied = Store(config.db_path).setup()
        print("applied: %s" % (", ".join(map(str, applied)) or "nothing (up to date)"))
        return 0
    if args.command == "set-password":
        store = Store(config.db_path)
        store.setup()
        first = getpass.getpass("New password: ")
        second = getpass.getpass("Again: ")
        if first != second:
            print("The two entries differ. Nothing changed.", file=sys.stderr)
            return 1
        try:
            Auth(store).set_password(first)
        except PasswordRuleError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print("Password set. Every open session was signed out.")
        return 0
    if args.command == "alert-test":
        return alert_test(config)
    if args.command == "agent-token":
        return agent_token(config, args.args)
    if args.command == "backup":
        try:
            path = run_backup(config.db_path, config.backup_dir, config.backup_keep)
        except BackupError as exc:
            print("Backup FAILED: %s" % exc, file=sys.stderr)
            return 1
        print("Backup written: %s" % path.name)
        return 0

    app = build_app(config, start=True)
    srv = app.server()
    logging.getLogger("smartdevops").info(
        "SmartDevOps %s listening on http://%s:%d", version(), config.host, config.port
    )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
