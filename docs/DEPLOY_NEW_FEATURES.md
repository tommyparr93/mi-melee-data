# Deploying the December 2026 features

This covers the Elo pages, journey v2 (MapLibre + Protomaps), replays, viewer accounts, stage and character data, tournament series, and automatic PR notable. All of it was built on branch `feature/elo-journey-replays`.

**Most new features start switched off.** Elo pages, journey v2, replays and stage stats stay hidden until you turn them on in Site Switches. These changes show as soon as you deploy:
- **Series.** The Series link and pages, and "This week in Michigan" on the home page. Only confirmed series appear.
- **Tournaments page.** New filters, and online events are hidden by default.
- **Accounts.** The Log in button. Nobody can sign up: staff make accounts at `/admin/auth/user/add/` (see step 7).
- **Set tables.** A Round column on player pages.
- **`/pr-table/`.** Now for superusers only.
- **Login page.** It moves from `/admin/login/` to `/accounts/login/`, and the red Admin button only shows for staff.
- **PR notable.** It now recalculates from the active season as soon as eligibility, seasons or sets change. See step 7 to preview it first.

Follow the usual deploy order from CLAUDE.md: backup, clear tracked `.pyc`, pull, check, migrate, restart. The extra steps are below.

## 1. Server requirements

| Need | Why | Notes |
| --- | --- | --- |
| New Python packages | allauth and friends | `pip install -r requirements.txt`. This adds `django-allauth==65.19.7`. |
| Node.js 18 or newer | Replay stats (slippi-js) | Only the `node` binary is needed; the analyzer is one bundled file (`main/replays/node/analyze.cjs`). Ubuntu 24.04: `apt install nodejs`. Set `REPLAY_NODE_BIN` if `node` isn't on the PATH for the gunicorn user. |
| Disk | Replays, map tiles | About 0.9 MB per game (gzipped). The sample tournament was 176 MB. The US basemap is 403 MB. |
| Memory | Replay ingest | An ingest peaks around 210 MB and runs in its own process, one at a time (`REPLAY_ROOT/ingest.lock`). Enable uploads on the home server, not on Lightsail. |

## 2. Settings (`.env`)

All of these are optional except `ALLAUTH_TRUSTED_CLIENT_IP_HEADER` behind nginx. Values shown are the defaults unless a comment says otherwise. Keep comments on their own lines: anything after a value becomes part of the value.

```
# Replays
# Uploads and gzipped .slp files
REPLAY_ROOT=<project>/media/replays
REPLAY_NODE_BIN=node
REPLAY_ANALYZE_TIMEOUT=120
REPLAY_MAX_UPLOAD_MB=1024
# Character animations, see step 5
SLIPPILAB_ZIPS_ROOT=<project>/media/slippilab-zips

# Journey map
MAP_FILES_ROOT=<project>/media/maps
MAP_FILES_URL=/maps/
# Default is blank, which shows the built-in outline map
MAP_PMTILES_FILE=us.pmtiles

# Accounts (production values)
SESSION_COOKIE_SECURE=true
CSRF_COOKIE_SECURE=true
# Change to mandatory once email works
ACCOUNT_EMAIL_VERIFICATION=none
# Required behind nginx with a unix socket, or every login gives 403
ALLAUTH_TRUSTED_CLIENT_IP_HEADER=X-Real-IP
# EMAIL_URL=smtp+tls://user:password@host:587   (or EMAIL_HOST / EMAIL_PORT / ...)
# DEFAULT_FROM_EMAIL=MI Melee Stats <noreply@mimeleestats.com>
```

Behind the planned Cloudflare Tunnel, add the site origin to `CSRF_TRUSTED_ORIGINS` (see `melee/settings.py`).

Three more settings are read with `getattr` and default to True; they are plain Python settings, not env vars:
- `STARTGG_IMPORT_GAMES`: fetch per-game data during imports.
- `STARTGG_IMPORT_IMAGES`: fetch tournament pictures during imports.
- `PR_NOTABLE_AUTO`: recalculate PR notable automatically.

The test settings turn the third off.

## 3. nginx

```nginx
client_max_body_size 1100M;        # replay archives (>= REPLAY_MAX_UPLOAD_MB)
client_body_timeout 600s;
proxy_read_timeout 120s;

location /media/ { alias /path/to/melee/media/; }
# Replay files must go through Django, which checks the login and daily limits.
location ^~ /media/replays/ { return 404; }

# Map tiles: PMTiles needs HTTP Range requests (nginx supports them for static files).
location /maps/ {
    alias /path/to/melee/media/maps/;
    default_type application/octet-stream;
    types { application/x-protobuf pbf; application/json json; image/png png; }
    gzip off;
    add_header Accept-Ranges bytes;
    add_header Cache-Control "public, max-age=604800";
    disable_symlinks off;
}

# Slippi Lab character animations
location /replay-assets/zips/ { alias /path/to/SLIPPILAB_ZIPS_ROOT/; add_header Cache-Control "public, max-age=2592000"; }
```

The site's `location /` block must set `proxy_set_header X-Real-IP $remote_addr;`, which `ALLAUTH_TRUSTED_CLIENT_IP_HEADER` relies on. Behind a proxy such as the Cloudflare Tunnel, `$remote_addr` is the proxy, so nginx also needs `real_ip_header` set up.

Optional: let nginx send replay files instead of Django by setting `REPLAY_X_ACCEL_PREFIX`. The `location` block is in the docstring of `main.views_replays.replay_file`; it must re-add `Content-Encoding: gzip`.

## 4. Migrations (0055 to 0062)

| Migration | What it does |
| --- | --- |
| 0055 | Site switches and the replay tables |
| 0056 | The "Tournament Organizers" group, with the `upload_replays` permission |
| 0057 and 0058 | Access levels (Off / Logged-in / Everyone), user profiles, daily usage, and the `Stage` and `Game` tables. Fills the stage list and `Character.melee_id`. |
| 0059 | Tournament series |
| 0060 | Tournament image fields |
| 0061 | Confirmed series details (day, time, address, notes, Discord link) and series managers |
| 0062 | Label change only: "Bi-weekly" |

allauth adds its own `account` tables. `manage.py migrate` applies all of it. Every change adds tables or nullable columns, so old code keeps working on the new schema.

## 5. Files that are not in git

| What | Put it in | Where it comes from |
| --- | --- | --- |
| Protomaps basemap | `MAP_FILES_ROOT/us.pmtiles` | Your `us.pmtiles` |
| Map fonts | `MAP_FILES_ROOT/fonts/` | Generated locally by `tools/journey-geo/make_glyphs.py`, or the `fonts/` folder from protomaps/basemaps-assets, which is better |
| Map icons (optional) | `MAP_FILES_ROOT/sprites/v4/` | protomaps/basemaps-assets |
| Slippi Lab animations | `SLIPPILAB_ZIPS_ROOT/*.zip` | `offline/replays/slippilab/public/zips/` (26 files, about 90 MB; game data, never commit) |
| Replays | `REPLAY_ROOT/` | Created by uploads. **Back this up** along with the database and `media/`. |

## 6. One-off commands, in order

```bash
python manage.py check && python manage.py migrate
python manage.py sync_startgg_ids --save-json startgg_ids.json   # start.gg character/stage ids; check the "missing" list is empty
python manage.py backfill_games --after 2024-01-01 --dry-run --limit 3
python manage.py backfill_games --after 2024-01-01               # per-game stages/characters; about 1 s per page
python manage.py group_tournament_series --dry-run               # then without --dry-run; review at /series/review/
python manage.py pull_tournament_images --dry-run --limit 5      # then without --dry-run
python manage.py recompute_pr_notable --dry-run                  # preview, then run it (see step 7)
python manage.py ingest_replays <archive.zip> --tournament <event id> --dry-run   # optional first replays
```

New imports do all of this themselves: game data, series assignment, images and PR notable. The nightly sync needs no crontab change.

## 7. Turning things on

Go to `/admin/main/sitesettings/` (or Admin, then Site Switches).

| Switch | Suggested |
| --- | --- |
| `elo_page`, `elo_player_tile`, `elo_player_tab` | Everyone |
| `elo_analytics` (analytics Elo tab, H2H odds, PR season Elo chart) | Everyone |
| `elo_journey`, `journey_v2` | Turn on together once the map files are in place |
| `stage_analytics` | Once `backfill_games` has run |
| `replays_public`, `replay_downloads` | Logged-in users |
| `replay_upload` | On. Add TO accounts to the "Tournament Organizers" group. |
| `journey_access`, `analytics_access` | Everyone (as today) |
| Daily limits | 200 games watched and 20 downloads per account; staff are exempt |

**Accounts:** sign-up is closed in code (`ACCOUNT_ADAPTER` in `melee/settings.py`), so "Logged-in users" means only people staff made accounts for. A superuser adds one at `/admin/auth/user/add/` with a temporary password, and the person changes it at `/accounts/password/change/`. Only superusers should make accounts, because anyone who can edit users can give themselves more rights.

**PR notable:** with an active season, the first eligibility change or import recalculates it. On the December 2026 data, 200 notable players become 57. Players ranked on SSBMRank or on another region's PR in the last two years are still highlighted in the H2H PR view through a separate "ranked elsewhere" rule. Preview with `recompute_pr_notable --dry-run`, or the "Recalculate PR notable" button on the admin Players list.

## 8. Smoke test

- Logged out, these should load: `/`, `/player/<id>/`, `/tournaments`, `/series/`, `/analytics/`, `/journey/?player=<id>`, `/elo/`.
- `/replays/set/<id>/` should redirect to the login page when watching is set to Logged-in.
- `/accounts/signup/` should say new accounts are closed.
- Log in at `/accounts/login/`, watch a replay, and download a game.
- Upload a small archive at `/replays/upload/` and publish it from the review page.
- The journey map should show streets and labels. If it shows state outlines only, check `MAP_PMTILES_FILE` and the `/maps/` nginx block, and look for a `206` in the network tab.
