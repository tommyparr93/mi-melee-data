# Proposed CLAUDE.md updates (December 2026 session)

CLAUDE.md is kept out of git (`.git/info/exclude`), so these changes are written here for Tom to review and apply. Each one names the section it belongs in. Apply them once the branch is live.

## Stack: add
- django-allauth for viewer accounts (login at `/accounts/`; sign-up is closed, staff make accounts in Django admin). Django admin keeps its own login.
- MapLibre GL JS + PMTiles for the journey map (journey v2), with map files self-hosted under `MAP_FILES_ROOT`. The old journey page (Leaflet) stays behind the `journey_v2` switch.
- Node.js 18 or newer on the server for replay analysis. The analyzer is one bundled file, `main/replays/node/analyze.cjs`, built from `tools/replay-analyzer/` (slippi-js, LGPL-3.0).
- Slippi Lab (SolidJS) is forked in `frontend/slippilab/` and built into `static/vendor/slippilab/`. Its character animation zips are game data: never commit them.
- Front-end libraries live in `static/vendor/` (versions are in `static/vendor/README-journey.md`); no CDN.

## Layout: add rows

| Path | What it holds |
| --- | --- |
| `main/site_settings.py` | Feature switches (access levels), `feature_required`, daily quotas |
| `main/views_*.py`, `main/urls_*.py` | One pair per feature: elo, journey, replays, replay_upload, stages, series, accounts |
| `main/elo_queries.py` | Read-side Elo queries for pages (boards, series, key wins, season windows) |
| `main/replays/` | Replay archive reader, matching, Node analysis, storage, ingest, review |
| `main/series.py` | Series grouping, cadence and gap logic |
| `main/pr_notable.py`, `main/signals.py` | Automatic PR notable, and the signals that trigger it |
| `main/games_import.py`, `main/game_stats.py` | Per-game start.gg import; stage and character stats |
| `docs/` | Deploy guide, glossary, handoff notes |

## Data model: add

| Model | Notes |
| --- | --- |
| `SiteSettings` | One row. Access levels are `'off'`/`'login'`/`'public'`, and `'off'` is a truthy string, so never test them as booleans. Use `feature_enabled(name, user)` or `features.x` in templates. |
| `ReplayUpload`, `ReplaySet`, `ReplayGame`, `ReplayPlayerGame`, `PlayerTagAlias` | Replays. Only `is_published` sets are shown anywhere. Files are gzipped under `REPLAY_ROOT`. |
| `Stage`, `Game` | Per-game data. `Game.source` is replay/startgg/manual; replay data wins. `Character.melee_id` and `startgg_id` map character ids between sources. |
| `TournamentSeries` | `status` is suggested/confirmed/hidden; public pages show confirmed only. Schedule and venue details are public only once `details_confirmed`. `managers` are the TOs who may edit it. `Tournament.series_source='manual'` is never changed automatically. |
| `UserProfile`, `DailyUsage` | Viewer accounts and their daily usage counters. |
| `Tournament.image` / `image_url` | start.gg picture, stored locally |

Also add:
- **PR notable is computed:** PR-eligible, or beat a PR-eligible player in the active season (`main/pr_notable.py`). It is read-only in admin.
- **Tournament Organizers group:** it carries `main.upload_replays`.

## Pages: add rows

| URL | Purpose | Access |
| --- | --- | --- |
| `/elo/` | Elo leaderboard (Michigan by default) | `elo_page` switch |
| `/replays/`, `/replays/set/<id>/` | Replay browser and watch page | `replays_public` (intended: Logged-in) |
| `/replays/upload/`, `/replays/uploads/` | Upload, review and publish replays | Staff and Tournament Organizers, `replay_upload` |
| `/series/`, `/series/<slug>/` | Series (confirmed only) | Public |
| `/series/<slug>/manage/` | Edit a series' real details | Staff and the series' managers |
| `/series/review/` | Review grouping suggestions | Staff |
| `/accounts/...` | Log in, account page (sign-up is closed) | Public |

**Change:** the `/admin/` row ("also the login page") becomes "Django admin (staff); site login is `/accounts/login/` (`LOGIN_URL`)".

## Caching: replace the key description
`_data_version()` includes the max set id, max tournament id, eligible player count, newest `PlayerRating.updated_at`, published replay count and the switches' `updated_at`. Don't use `cached_partial` on output that differs between logged-in and anonymous users.

## Local development: add
- Parallel agents each get their own database copy (`CREATE DATABASE melee_wt_<name> TEMPLATE melee_dev`) and port (8011 and up). Claude uses 8001.
- Agent worktrees are created from `main`. Check their base and reset onto the feature branch first.
- Map and replay files for local work live in `media/` (git-ignored); see `docs/DEPLOY_NEW_FEATURES.md` §5.

## Conventions: add
- Use the terms and rules in `docs/GLOSSARY.md`. Update it when a rule changes.
- New feature code goes in its own `views_<feature>.py` / `urls_<feature>.py`, gated with `feature_required`.
- Consider splitting `main/tests.py` into `main/tests/` (one file per feature). Parallel work on one tests file caused most merge conflicts this session. If you do, update the "Add tests in `main/tests.py`" line.

## Production rules: add
- Enable replay uploads on the home server, not on Lightsail (Node and memory).
- After deploying, run the one-off commands in `docs/DEPLOY_NEW_FEATURES.md` §6. Their start.gg queries have only been tested against mocked responses.
