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


def build_app(config, collector=None, start=False):
    """Build the app with every unit's routes. Later units hook in here."""
    import os

    from . import collect_host
    from .web import App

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
    app.get("/api/overview", lambda r: (200, collect_host.overview(store)))

    def refresh(_r):
        ran = collector.refresh()
        return 200, {"ran": ran, **collect_host.overview(store)}

    app.post("/api/refresh", refresh)
    if start:
        collector.start()
    return app


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="smartdevops", description="Read-only board of the Pi backend.")
    p.add_argument("command", choices=["serve", "migrate", "set-password", "backup", "version"])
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
