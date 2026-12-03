# SmartDevOps

A read-only web board of the backend on the owner's Raspberry Pi: databases, services, connections, apps and tunnels, reachable from the owner's devices over the private network (Tailscale) only.

## Status

Construction. Built: S0 foundation (store, sign-in, shell, install) and S1 overview (health of the Pi). Decisions in `docs/inception/decisions.md`, plans in `docs/inception/`.

## Tests

From the repository root (Python 3.11 or newer, standard library only):

```
python -m unittest discover -s tests
```

## Run locally (PC)

```
cd server
$env:SDO_DATA_DIR="$PWD\..\.localdata"; $env:SDO_WEB_DIR="..\web"; $env:SDO_SECURE_COOKIE="0"
python -m smartdevops set-password
python -m smartdevops serve
```

Then open http://127.0.0.1:8097.

## Install or update on the Pi

From a checkout on the Pi:

```
sudo bash deploy/install.sh --backup-dir /mnt/backup/smartdevops --serve-port 8446
sudo smartdevops-set-password        # first install only
sudo bash deploy/check.sh
```

The app binds to 127.0.0.1 and is published to the tailnet with `tailscale serve` (never `funnel`). It runs as the system user `smartdevops`, without root and without a login shell.

## How the work is done

Same process as DMCockpit 2: decisions and mocks first, then one small unit at a time after the owner's "please implement". Rules in `CLAUDE.md`, the design session in `docs/inception/design-session.md`, the architecture in `docs/architecture.md`.
