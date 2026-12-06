# Unit PROJ-2: Projects from several GitHub owners (an account and an organization)

**Status: proposed**   (becomes `approved for build` with the owner's "please implement" and its date)

Depends on: PROJ-1 (merged, deployed)
Kind: server (reader, settings, store), front end (owner shown, notices), guidance texts, deploy settings
Migration: yes (0007)
Branch: unit/proj-2
Build record: D142 (in `decisions-2.md`); the decision is D141

## Why
PROJ-1 reads only the repositories of one account (`SDO_GITHUB_OWNER`, `/user/repos?affiliation=owner`). The owner's DMCockpit project lives in the private repository `DMCockpit/dmcp`, owned by an organization, so its handovers (`docs/handover/`, same layout as the other projects) are never found. D134 said "the owner's GitHub account"; D141 widens it.

A GitHub fine-grained token has exactly one resource owner, so one token cannot cover both the account and the organization. Each owner therefore gets its own read-only token (D135 unchanged: a classic token cannot be limited to read-only and is not used).

## Reads first
- `CLAUDE.md`; D101, D102, D114, D132 to D138, D141.
- PROJ-1 code: `github.py`, `projects.py` (`Reader`, `_list`, `_sync`, `_read_repo`, `_rows`, `projects_view`, `handovers_view`, `_notice`), `config.py`, `guide.py` (`proj_*`), `web/projects.js`, migration `0006_projects.sql`, the D140 row (its choices stay).
- Mocks 15 and 17: no new screen; the owner appears as small text (see rule 7).

## Rules
1. **Settings** (all optional, in the env file):
   - `SDO_GITHUB_OWNER` is a comma-separated list of logins, for example `maxSHPLmax,DMCockpit`. One login keeps working exactly as in PROJ-1. Order matters only for rule 2.
   - `SDO_GITHUB_TOKEN` is the token of the **first** owner in the list (so the PROJ-1 setup keeps working unchanged).
   - `SDO_GITHUB_TOKEN_<LOGIN>` is the token of that owner: the login upper-cased, every character outside `A-Z0-9` turned into `_` (`DMCockpit` gives `SDO_GITHUB_TOKEN_DMCOCKPIT`). It wins over `SDO_GITHUB_TOKEN` for the first owner as well. Builder: if two logins map to the same name, refuse to start with a short message that names the variables, not their values.
   - `SDO_GITHUB_DENY` takes `name` (any owner) or `owner/name` (one owner), case-insensitive. `SDO_GITHUB_INTERVAL` is unchanged.
   - Every token is kept out of `repr`, masked everywhere, never in a log, error text, store row or page (D135). An owner without a token reads public repositories only (the call is still GET to `api.github.com`).
2. **Finding repositories per owner.** Learn the owner's type once with `GET /users/<login>` (`type` is `User` or `Organization`) and cache it in `settings`. Then:
   - User with a token: `GET /user/repos?affiliation=owner&per_page=100` (as PROJ-1).
   - User without a token: `GET /users/<login>/repos?per_page=100&type=owner`.
   - Organization: `GET /orgs/<login>/repos?per_page=100&type=all` (with a token) or `type=public` (without). Pages are followed up to 5 per owner. Forks, archived repositories and the deny-list are skipped as before.
3. **Repository key is `owner/name`** everywhere (store, API `repo` and `key` fields, `data-key`, links). The read of files, branches and pull requests uses that repository's own owner (`/repos/<owner>/<name>/...`); GitHub links use it too. Migration 0007 drops and recreates `project` and `handover` with the key `repo = 'owner/name'` and an `owner` column: both tables are only a cache filled again on the next reading (state that explicitly in the migration and in D142). The cached list pages and ETags in `settings` are keyed by path and stay valid.
4. **One owner never stops another.** A token rejected (401), a rate limit, a timeout or "no network" now stops that owner's reading only; the other owners are read as usual. Rate limits are tracked per token (per owner). Stored data of the stopped owner stays on the pages, with its notice. The Refresh button and the 60 s rule are unchanged.
5. **Notices and states per owner.** `proj-token-rejected` and `proj-rate-limit` carry the owner in their subject and say which setting to renew ("the token of DMCockpit: `SDO_GITHUB_TOKEN_DMCOCKPIT`"). `/api/projects` returns `notices` (a list, one per owner with a problem); the old single `notice` is kept for the first one if the front end still needs it (builder's choice, record in D142). A repository's own read error (`proj-github-error`) is unchanged. Project states (D137) are unchanged and still outside alerts, overview, agents and Telegram.
6. **Token expiry hint.** Fine-grained tokens answer with the header `github-authentication-token-expiration`. When it is present and the date is 14 days away or less, the Projects page shows a quiet notice "Token of <owner> expires <date>" with the same setting name. It is a notice only: no alert, no Telegram, no badge. When the header is absent nothing is shown. Not verified against the real GitHub (the header name is as documented); test it with the fake.
7. **Pages.** When more than one owner is configured, the project list, the Continue rows, the Handovers filter and the detail show the owner in small text (`DMCockpit / dmcp`); with one owner the pages look as they do now. The Handovers project filter lists `owner/name` when names clash. "Hidden by you" counts all owners. Search also matches the owner. No new screen and no layout change otherwise.
8. **Masking, outbound call, read-only** (D133, D136): unchanged. Still GET only, only `api.github.com`, no redirects, 5 s, 1 MiB, only the files PROJ-1 reads. The new `GET /users/<login>` and `GET /orgs/<login>/repos` are the only new paths. The path check in `github.py` must keep rejecting anything that is not a fixed API path.
9. **Deploy.** `deploy/smartdevops.env.example` shows the list form and the per-owner token with a short how-to (resource owner, Contents and Metadata read-only, the organization may need an owner to approve the token, note the expiry date). `README.md` gets the steps for the PC (PowerShell) and the Pi (bash), as CLAUDE.md requires. No change to `install.sh` or the sandbox is expected (same host).

## Acceptance criteria
1. Settings: one owner as before; two owners; token mapping (`SDO_GITHUB_TOKEN` for the first, `SDO_GITHUB_TOKEN_<LOGIN>` winning, odd characters in a login, a name clash refused); the deny-list in both forms; no token in `repr`, a reason, a log line, the store or any API answer.
2. Reader with the fake opener: user with and without a token, organization with and without a token, owner type learned once and cached, paging, forks and archived skipped, the same repository name under two owners kept apart.
3. Isolation: a 401 for one owner, a rate limit for one token, a timeout for one owner leave the other owner's reading and data untouched; both notices are shown when both fail; every request is GET to `api.github.com` (the PROJ-1 host and method test still holds).
4. Migration 0007 on a store at 0006 (with rows) and on a new store; key `owner/name`; handovers of two owners with the same file name do not collide.
5. Views: owner shown with two owners and hidden with one; links go to `https://github.com/<owner>/<repo>/...`; `?repo=` takes the full key; Handovers filter and search work across owners; the Projects group badge counts all owners.
6. Expiry hint: header present and near, present and far, absent, unparsable.
7. Guides: `proj-token-rejected` and `proj-rate-limit` name the owner and the setting; the full guide shape still holds for every `proj-*` kind (the existing coverage test passes).
8. Pages at 1280 px and 390 px, light and dark, with synthetic data for two owners: select a project, Copy prompt, project search, Handovers filter and search, phone list-to-reading flow, no console errors, no horizontal overflow.
9. All earlier tests pass; `test_frontend.py` parses the changed modules.
10. On the Pi (owner checks): the owner list and the second token in the env file, a restart through `install.sh`, the Projects page lists the `DMCockpit` repositories (private `dmcp` too), the DMCockpit handovers appear in Handovers with their prompts, a wrong second token shows a notice naming `DMCockpit` while the account's projects still show.
11. Docs: `README.md`, `docs/architecture.md`, build record D142.

## May touch
Changed: `server/smartdevops/config.py`, `github.py` (only if the path check needs it), `projects.py`, `guide.py`, `__main__.py`, `web/projects.js`, `web/guide.js` only if a notice needs it, `web/app.css` (owner text), `tests/test_github.py`, `tests/test_projects.py`, `tests/test_guide.py`, `tests/test_frontend.py`, `deploy/smartdevops.env.example`, `README.md`, `docs/architecture.md`, the D142 row, "Open questions" here.
New: `server/smartdevops/migrations/0007_owners.sql`.

## Left out
- Classic tokens, GitHub Apps, OAuth; any token that can write.
- Teams, user lists, searching GitHub; repositories the owners do not own (collaborator repositories of other accounts).
- Any write to GitHub; reading more files than PROJ-1 reads.
- Alerts, Telegram or the overview for token expiry or project states.
- The PC scanner and any other D138 exclusion.

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)
