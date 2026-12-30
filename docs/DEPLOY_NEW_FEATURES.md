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

Follow the usual deploy order from CLAUDE.md: backup, clear tracked `.pyc`, pull, check, migrate, restart. The extra steps are below. Read section 9 first: two things have to be saved **before** you pull, or the deploy is hard to undo.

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

allauth adds its own `account` tables. `manage.py migrate` applies all of it. In a rehearsal on a December 2026 copy they took 1.5 seconds on a PC; expect longer on the server.

Old code can read everything on the new schema, but it **cannot add tournaments**: `tournament.series_source` and `tournament.image_url` (0059 and 0060) must have a value and the database has no default for them. Keep the gap between migrate and restart short and away from the nightly sync (03:00 UTC). Section 9 has the fix if you go back to old code.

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
python manage.py backfill_games --missing-only --after 2022-10-01 --dry-run --limit 3
python manage.py backfill_games --missing-only --after 2022-10-01 --delay 0.5                        # per-game stages/characters; well over an hour
python manage.py backfill_games --missing-only --after 2022-01-01 --before 2022-07-01 --delay 0.5
python manage.py group_tournament_series --dry-run               # then without --dry-run; review at /series/review/
python manage.py pull_tournament_images --dry-run --limit 5      # then without --dry-run
python manage.py recompute_pr_notable --dry-run                  # preview, then run it (see step 7)
python manage.py ingest_replays <archive.zip> --tournament <event id> --dry-run   # optional first replays
```

start.gg had nothing for the events of 2021 and July to September 2022 that were tried. Don't run the game import during
the nightly sync. A stopped import can be started again: each event is saved whole, and `--missing-only` skips it.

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

## 9. How to undo a deploy

Rehearsed on local copies on 2026-12-28, going back to `911e9b5`. The server steps (git, gunicorn, nginx) were not rehearsed.

### Before every deploy, save these

Run in the project folder, in bash, with the virtualenv on. The first command loads the database login from Django settings into this shell without showing it. Close the shell when you are done.

```bash
eval "$(python manage.py shell -v 0 -c "
import shlex
from django.db import connection
d = connection.settings_dict
for k, v in dict(PGHOST='HOST', PGPORT='PORT', PGUSER='USER', PGPASSWORD='PASSWORD', PGDATABASE='NAME').items():
    print(f'export {k}={shlex.quote(str(d[v]))}')
")"
B=/path/to/backups/$(date +%F); mkdir -p "$B"
git rev-parse HEAD > "$B/commit.txt"      # the code to go back to
pg_dump -Fc -f "$B/before.dump"           # the database to go back to
pg_restore -l "$B/before.dump" | tail -3  # the file can be read
```

Copy `media/` and `.env` too, and keep a copy of the backup off the server.

### Which undo to use

| | A. Code only | B. Code and database |
| --- | --- | --- |
| Use it when | Pages are broken or slow, but the data is right. **Try this first.** | Data is wrong or missing, or a migration stopped halfway |
| What is lost | Nothing is deleted. New features are hidden until you go forward again. PR notable keeps its new values (see below) | **Everything saved since the backup:** imports, edits to players and sets, new accounts, switches, series details, replay records |
| Time | A few minutes | Longer; the site should be down while you do it |

Never undo with `manage.py migrate main 0054`. It deletes the new tables and everything in them.

### A. Code only

Do this in order, and not close to 03:00 UTC when the nightly sync runs.

1. Give the two columns a default, so old code can add tournaments. It is instant, changes no rows, and is harmless to the new code.
   ```bash
   python manage.py dbshell -- -c "ALTER TABLE tournament ALTER COLUMN series_source SET DEFAULT '', ALTER COLUMN image_url SET DEFAULT ''"
   ```
2. Go back to the saved commit:
   ```bash
   git checkout -- main/migrations/__pycache__
   git switch --detach "$(cat /path/to/backups/<date>/commit.txt)"
   ```
3. `python manage.py check`. **Do not run migrate.**
4. Restart gunicorn.
5. Leave the new nginx blocks, `.env` lines and Python packages in place. Old code ignores them, and the `/media/replays/` block keeps replay files private.
6. Check `/`, `/player`, `/tournaments`, `/analytics/`, and log in at `/admin/login/`. `/accounts/login/` is gone until you go forward.
7. The next morning, check the Sync Error Log in admin. If tournaments failed to import, run `sync_mi_tournaments --after YYYY-MM-DD`, because failures are not retried.

While old code runs on the new database, some deletes fail with an error and change nothing. This happens when the new features have saved something about that record:
- deleting a set that has per-game data or a replay
- merging or deleting a player who has a replay tag, a replay or a linked profile
- deleting a tournament that has replays
- deleting a user who has a profile or a saved email address

Wait until the new code is back to do those.

**PR notable.** The new code recalculates it by itself (200 players became 57 on the December data), and going back does not restore the old picks. To get them back, restore the backup beside the live database and copy that one column:

```bash
createdb notable_check
pg_restore --no-owner --no-privileges -d notable_check "$B/before.dump"
psql -d notable_check -c "\copy (select id from player where pr_notable) to 'notable.txt'"
psql <<'SQL'
create temp table keep (id integer);
\copy keep from 'notable.txt'
update player set pr_notable = (id in (select id from keep)) where pr_notable is distinct from (id in (select id from keep));
SQL
```

**Going forward again:** `git switch main`, `git pull --ff-only origin main`, `check`, `migrate`, restart. The defaults from step 1 can stay.

### B. Code and database

In a new shell, run the `eval` command and set `B` to the backup folder again. This restores into a **new** database beside the broken one, so nothing is overwritten and you can still change your mind.

1. Stop gunicorn, and make sure no sync is running.
2. Take a second backup of the database as it is now (`pg_dump -Fc -f "$B/broken.dump"`). It is the only copy of anything saved since the deploy.
3. Create the new database and restore into it. The site's database user needs the right to create databases; if it can't, an admin user runs `createdb -O <site user> <new name>`.
   ```bash
   createdb <new name>
   pg_restore --no-owner --no-privileges --exit-on-error -d <new name> "$B/before.dump"
   ```
4. Compare a few counts between the two, such as `select count(*) from player` and the same for `"set"` and `tournament`.
5. Go back to the saved commit (A, step 2).
6. Set `DB_NAME` in `.env` to the new name, then run `python manage.py check` and `python manage.py migrate --check`. The second one should end with no error.
7. Start gunicorn and check the pages in A, step 6.
8. Re-import what was lost with `sync_mi_tournaments --after <backup date>`. Edits made by hand since the backup have to be redone, or copied out of the old database.
9. Pictures and replays uploaded since the backup stay in `media/`, but the restored database doesn't know about them. Leave them there.
10. Keep the old database for at least a week.
