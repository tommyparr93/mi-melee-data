# Elo pages, journey v2 and replays: shared contracts

The design notes for the three features added in the 2026-12 offline session. Each
workstream owns the files listed under it. Anything listed under **Shared** is a
stable API; change it only together with everyone who uses it.

## Shared

### Feature switches (`main/site_settings.py`, model `SiteSettings`)
- A single row (pk=1) edited at `/admin/main/sitesettings/`. All switches default to **off**.
- Switches:
  - `elo_player_tile`, `elo_player_tab`, `elo_page`, `elo_journey`, `elo_analytics`
  - `journey_v2`, `journey_default_layout` (`timeline` | `split` | `cinematic`)
  - `replays_public`, `replay_upload`
- Python:
  - `get_site_settings()`
  - `feature_enabled(name)`
  - `@feature_required(name, ...)`: returns 404 when off. Class-based views use `method_decorator(..., name='dispatch')`.
  - `can_upload_replays(user)`: true for staff or for anyone with `main.upload_replays` (the "Tournament Organizers" group).
- Templates: `{% if features.elo_page %}`. The context processor is `main.context_processors.site_features`.
- Caching: `_data_version()` (main/views.py) includes the switches' `updated_at`, the newest `PlayerRating.updated_at` and the published replay count.
  - Don't wrap views with `cached_partial` if their output depends on the user.
  - Output that depends only on the switches is safe to cache.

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

## Ownership

| Workstream | Owns |
| --- | --- |
| Elo surfaces | `main/views_elo.py`, `main/urls_elo.py`, additions to `main/elo_queries.py`, `main/templates/main/elo/`, `static/js/elo/`, the analytics Elo tab (new partial + a button in `analytics.html`), Elo in the H2H tab |
| Journey v2 | `main/views_journey.py`, `main/urls_journey.py`, `main/templates/main/journey/`, `static/js/journey/`, `static/vendor/maplibre*`, `static/vendor/pmtiles*`, `static/vendor/protomaps*`, `static/geo/` |
| Replay backend | `main/replays/` (except `lookup.py`), `main/views_replay_upload.py`, `main/urls_replay_upload.py`, `main/templates/main/replay_upload/`, `tools/replay-analyzer/`, replay management commands |
| Replay viewer and pages | `frontend/slippilab/`, `static/vendor/slippilab/`, `main/views_replays.py`, `main/urls_replays.py`, `main/templates/main/replays/`, `static/js/replays/`, replay icons in the player and tournament set partials |
| Integrator | `main/models.py`, migrations, `base.html`, `main/urls.py`, `melee/settings.py`, `main/site_settings.py`, `lookup.py`, the two shared `elo_queries` functions |

Tests go in `main/tests.py` as new classes appended at the end of the file.
