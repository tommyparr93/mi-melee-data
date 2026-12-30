# Elo pages, journey v2 and replays: shared contracts

The design notes for the three features added in the 2026-12 offline session. Each
workstream owns the files listed under it. Anything listed under **Shared** is a
stable API; change it only together with everyone who uses it.

## Shared

### Feature switches (`main/site_settings.py`, model `SiteSettings`)
- A single row (pk=1) edited at `/admin/main/sitesettings/`.
- **Access levels.** Most switches are an access level, `'off'` | `'login'` | `'public'`. They are:
  - `elo_player_tile`, `elo_player_tab`, `elo_page`, `elo_journey`, `elo_analytics`
  - `stage_analytics`
  - `replays_public`: watching and browsing
  - `replay_downloads`: .slp and zip downloads
  - `journey_access`, `analytics_access`: the existing pages, default `'public'`
  - New features default to `'off'`.
- **Plain settings:** `journey_v2` (bool), `journey_default_layout`, `replay_upload` (bool), `replay_daily_game_limit`, `replay_daily_download_limit`.
- Python:
  - `feature_enabled(name)`: true if the feature is on at all.
  - `feature_enabled(name, request.user)`: true if this user may see it.
  - `@feature_required(name, ...)`: 404 when off. For `'login'` features it redirects anonymous users to `LOGIN_URL`?next=..., or sends an `HX-Redirect` for HTMX requests.
  - `use_quota(user, 'replay_games'|'replay_downloads')` returns `(allowed, remaining)`. It counts per day in `DailyUsage`; staff are exempt.
  - `can_upload_replays(user)`.
  - **Never read `get_site_settings().<access field>` as a boolean**: `'off'` is a truthy string.
- Templates:
  - `{% if features.elo_page %}` is true when this user may see the feature.
  - `{% if feature_locks.replays_public %}` is true when it exists but the visitor must log in. Use it to show a "Log in to watch" teaser.
- In tests, set levels with `SiteSettings(elo_page='public').save()`.
- Caching: `_data_version()` (main/views.py) includes the switches' `updated_at`, the newest `PlayerRating.updated_at` and the published replay count.
  - Never wrap anything that varies by user or login state with `cached_partial`.

### Accounts (django-allauth)
- Viewer accounts log in through allauth (`/accounts/...`). **Sign-up is closed** (`main/adapters.py`, `ACCOUNT_ADAPTER`): superusers make accounts at `/admin/auth/user/add/` with a temporary password, and the person changes it at `/accounts/password/change/`.
- `UserProfile` (user → optional `player`, `player_verified`) is the "this is me" link. For now only the model and admin exist.
- `DailyUsage` holds the per-day counters.
- Pages: `/accounts/login/` (username or email), `/accounts/signup/` (only says accounts are closed), `/accounts/logout/` (POST), `/accounts/profile/` (account page: email, today's usage against the limits, linked player, delete), `/accounts/delete/`, `/accounts/email/`, `/accounts/password/change/`, `/accounts/password/reset/`.
- `settings.LOGIN_URL` is `/accounts/login/`. `/admin/login/` still works for staff.
- Admin-only pages (`superuser_required` in `main/views.py`, `/pr-table/`, the `/seasons/` views, Ask Tom) send logged-out visitors to the login page and give logged-in non-superusers **403**. Don't use `user_passes_test` for staff checks: it sends logged-in users to the login page, and allauth sends them straight back to `?next=`, which loops.
- Python: `from main.accounts import get_profile` returns the user's `UserProfile`, creating it the first time (None for anonymous). Never do `user.profile` directly, because it may not exist yet.
- **Login teaser.** Use this for a feature whose level is `'login'`, shown to a visitor who is logged out:
  ```django
  {% load account_extras %}
  {% if feature_locks.replays_public %}
    {% include 'main/partials/login_teaser.html' with message='Log in to watch replays' %}
  {% endif %}
  ```
  - Optional: `next='/some/page/'` (the default is the current page) and `compact=True` (a single line for table cells).
  - `{% login_url_next %}` gives a bare URL with `?next=` set to the current page, for example `<a href="{% login_url_next %}">`. `{% login_url_next '/replays/' %}` sets an explicit `next`.
  - Inside an HTMX fragment, `next` is the page in the address bar (`HX-Current-URL`), not the fragment's own URL.
- Tournament Organizers: add a user to that group in `/admin/auth/user/` to let them upload replays.
- Production settings (env vars):
  - `SESSION_COOKIE_SECURE=true` and `CSRF_COOKIE_SECURE=true` once the site is on HTTPS. Both default to false so local http works.
  - `CSRF_TRUSTED_ORIGINS=https://mimeleestats.com,https://www.mimeleestats.com` behind nginx or the Cloudflare Tunnel.
  - Email verification is off (`ACCOUNT_EMAIL_VERIFICATION=none`) until there is an email provider. Without one, emails go to the console, and the password-reset page tells people to contact an admin. To turn verification on:
    - set `EMAIL_URL=smtp+tls://user:password@smtp.example.com:587`, or `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` and `EMAIL_USE_TLS`
    - set `DEFAULT_FROM_EMAIL`
    - set `ACCOUNT_EMAIL_VERIFICATION=mandatory`
    - restart gunicorn
  - After that change, accounts without a verified email (including staff made with `createsuperuser`) are asked to confirm one when they log in at `/accounts/login/`. `/admin/login/` is not affected.
- Bot and abuse protection:
  - allauth rate limits (`ACCOUNT_RATE_LIMITS` in settings), such as 5 failed logins per account every 5 minutes.
  - The counts are kept in the per-process LocMem cache.

### Per-game data (`Stage`, `Game`, `Character.melee_id` / `startgg_id`)
- `Stage.id` is Melee's stage id (the same as in .slp files), seeded with all stages, with `is_legal` set on the 6 usual tournament stages.
- `Character.melee_id` is Melee's external id; all 26 are filled. `Character.startgg_id` gets filled by a sync command when start.gg is reachable.
- `Game` has one row per game of a Set: stage, winner, characters and stocks, with player 1/2 following `Set.player1/2`.
  - `source` is startgg | replay | manual.
  - `replay_game` links to the replay when there is one.
  - Replays are exact, so replay data wins over start.gg data.

### Elo reads (`main/elo_queries.py`)
- `player_elo_series(player_id)` returns a list, oldest first, of:
  `{set_id, date, tournament_id, tournament_name, round, opponent_id, opponent_name, won, before, after, delta, expected}`.
- `player_elo_by_tournament(player_id, series=None)` returns an OrderedDict keyed by tournament id:
  `{date, tournament_name, before, after, delta, sets}`.
- The Elo workstream may add functions here, such as leaderboards and movers. It must not change these two signatures.

### Replay links (`main/replays/lookup.py`)
- `published_replay_set_ids(set_ids)` returns the set of Set ids with a published replay. It is one query.
- `replay_url_for_set(set_id)` returns the URL of the watch page (URL name `replay_set_watch`).

### Replay data model (`main/models.py`, migration 0055)
- `ReplayUpload`: one uploaded archive. Its status runs pending → processing → review → published, or failed.
- `ReplaySet`: one bracket set.
  - `set` is a OneToOne to `Set`. It is null for side brackets and unmatched sets.
  - `match_status` is one of auto / manual / unmatched / side.
  - `player1` and `player2` are the players in replay filename order.
  - **`is_published` gates all public display.**
- `ReplayGame`: one `.slp` file.
  - Stored gzipped at `REPLAY_ROOT/<file_path>`.
  - `stats` holds the trimmed slippi-js JSON, and `highlights` is a list of `{type, port, start_frame, end_frame, label, damage?, kill?}`.
  - Frame numbers follow slippi-js: the first playable frame is -123, and `start_frame` values are slippi-js frame numbers.
- `ReplayPlayerGame`: one port's side of a game, with the stats that can be queried.
  - `character_id` uses Melee's **external** character id (0 Falcon, 1 DK, 2 Fox, … 25 Ganon; see `CHARS` in `offline/replays/match_replays.py`).
- `PlayerTagAlias`: a normalised alternative tag for a player, learned from replays or added by hand.

### Page hooks already in place
- Player header: `#player-elo-tile` loads `player_elo_tile` when `elo_player_tile` is on.
- Player tabs: buttons `btn-elo` and `btn-replays` load `player_elo_tab` and `player_replays_tab` into `#table-content`. A full page load with `?tab=elo` or `?tab=replays` triggers the same fragment.
- The nav links `/elo/` and `/replays/` in `base.html` follow `elo_page` and `replays_public`.

### Settings (`melee/settings.py`)
- Replays:
  - `REPLAY_ROOT` (default `media/replays`)
  - `REPLAY_NODE_BIN`
  - `REPLAY_ANALYZE_TIMEOUT`
  - `REPLAY_MAX_UPLOAD_MB`
- Viewer: `SLIPPILAB_ZIPS_ROOT` (default `media/slippilab-zips`), the character animations. These are not in git.
- Map: `MAP_FILES_ROOT` (default `media/maps`), `MAP_FILES_URL` (`/maps/`), `MAP_PMTILES_FILE` (blank means the fallback basemap).
- `media/` is git-ignored.

### Tournament series (`TournamentSeries`, `Tournament.series`, `Tournament.series_source`)
- A series is a weekly, monthly, circuit or recurring major.
- `status` is suggested | confirmed | hidden. Public pages show **confirmed** series only.
- `Tournament.series_source`:
  - `'auto'`: set by the grouping command, which may change it.
  - `'manual'`: set by staff. Never change it automatically.
- `match_pattern`: an optional regex so new imports join the series.

## Ownership

| Workstream | Owns |
| --- | --- |
| Elo surfaces | `main/views_elo.py`, `main/urls_elo.py`, additions to `main/elo_queries.py`, `main/templates/main/elo/`, `static/js/elo/`, the analytics Elo tab (new partial + a button in `analytics.html`), Elo in the H2H tab |
| Journey v2 | `main/views_journey.py`, `main/urls_journey.py`, `main/templates/main/journey/`, `static/js/journey/`, `static/vendor/maplibre*`, `static/vendor/pmtiles*`, `static/vendor/protomaps*`, `static/geo/` |
| Replay backend | `main/replays/` (except `lookup.py`), `main/views_replay_upload.py`, `main/urls_replay_upload.py`, `main/templates/main/replay_upload/`, `tools/replay-analyzer/`, replay management commands |
| Replay viewer and pages | `frontend/slippilab/`, `static/vendor/slippilab/`, `main/views_replays.py`, `main/urls_replays.py`, `main/templates/main/replays/`, `static/js/replays/`, replay icons in the player and tournament set partials |
| Viewer accounts | `main/accounts.py`, `main/views_accounts.py`, `main/urls_accounts.py`, `main/templatetags/account_extras.py`, `main/templates/account/`, `main/templates/allauth/`, `main/templates/main/partials/login_teaser.html`, the User admin in `main/admin.py` |
| Stage and character data | `main/games_import.py`, `main/game_stats.py`, `main/views_stages.py`, `main/urls_stages.py`, stage templates, game sync commands |
| Series and tournaments | `main/series.py`, `main/views_series.py`, `main/urls_series.py`, `main/templates/main/series/`, the Tournaments list page and its filters, the home "this week" strip |
| Integrator | `main/models.py`, migrations, `base.html`, `main/urls.py`, `melee/settings.py`, `main/site_settings.py`, `lookup.py`, the two shared `elo_queries` functions |

Tests go in `main/tests.py` as new classes appended at the end of the file.
