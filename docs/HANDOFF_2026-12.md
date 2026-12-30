# Handoff: December 2026 offline session → production

This is for the next working session (human or agent) that brings this work into production. Read it first, then:
- `docs/DEPLOY_NEW_FEATURES.md`: settings, nginx, migrations, commands, the switches.
- `docs/GLOSSARY.md`: what the site's terms mean and where each rule lives.
- `main/FEATURES.md`: shared contracts between the features, and who owns which files.
- `docs/CLAUDE_MD_UPDATES.md`: proposed changes to CLAUDE.md. Tom reviews these; CLAUDE.md is kept out of git.

## Where the work is
- **Branch:** `feature/elo-journey-replays` (about 55 commits), based on `offline-work`. It comes home in `melee-return-<date>.zip` from `offline/melee.sh pack`; bring it in with `bring_back.py`.
- **Merging:** nothing has been merged to `main` or pushed. The branch merges into `main` as one unit. Migrations 0055–0062 run in order and only add tables or columns (0058 also fills data). Two of the new tournament columns have no database default, so old code can't add tournaments afterwards; see section 9 of the deploy guide.
- **Tests:** 534 pass with `python manage.py test main --settings=melee.test_settings`. The suite runs on SQLite; the Postgres-only paths (the `tournament_results` raw SQL, advisory locks) are not covered.
- **Review:** a medium-depth code review ran on the branch before packing (commit `bdee7fe` has the fixes):
  - the merge tool now moves replay, game, alias and profile links
  - replay files are only deleted after an ingest commits
  - the series review page gives 403 instead of a login loop
  - series names in the review page are escaped
  - the 29 February date bug is fixed
  - the stage analytics gate now includes `analytics_access`
  - cache versions now always change
  - tournament-picture memory is bounded
  - the start.gg paging overlap is fixed

  The review concentrated on the riskier server paths. **New templates and front-end JS were only partly reviewed**, so run another review focused on `main/templates/` and `static/js/` before making features public.

## What was built

| Area | Summary | Main files |
| --- | --- | --- |
| Feature switches | One SiteSettings row. Access levels are Off / Logged-in / Everyone; everything new defaults to Off. | `main/site_settings.py`, `SiteSettings` |
| Elo pages | `/elo/` board (Michigan by default), player Elo tile and tab, analytics Elo tab, H2H odds. Charts drawn in the journey style: top-10 hardest wins, a Per event / Timeline switch, a season chart on the analytics and PR season pages. | `main/elo_queries.py`, `main/views_elo.py`, `static/js/elo/elo-timeline.js` |
| Journey v2 | MapLibre + PMTiles. Calm and Cinematic cameras (both north-up), 3D venue columns, chapters, "Beat the odds", tournament pictures, a playback bar on the map. Three layouts; Timeline is the lead. The Leaflet page remains behind `journey_v2=Off`. | `static/js/journey/`, `main/views_journey.py`, `main/templates/main/journey/` |
| Replays | Upload → ingest (slippi-js via Node) → match to sets → review → publish. Watch page with an embedded Slippi Lab, a replay browser, downloads and daily limits. | `main/replays/`, `main/views_replays.py`, `main/views_replay_upload.py`, `frontend/slippilab/`, `tools/replay-analyzer/` |
| Accounts | django-allauth login with rate limits (sign-up was closed on 2026-12-28; staff make accounts), account page, `UserProfile` ("this is me", model only). | `main/accounts.py`, `main/views_accounts.py`, `main/templates/account/` |
| Stage and character data | A `Game` table filled from replays and start.gg. Stages & Characters analytics tab and player tab. | `main/games_import.py`, `main/game_stats.py`, `main/views_stages.py` |
| Series | Grouping command with staff review. Public series pages show only confirmed details; managers (TOs) edit them at `/series/<slug>/manage/`. Tournaments page filters; "This week in Michigan" on the home page. | `main/series.py`, `main/views_series.py` |
| PR notable | Computed from the active season; recalculates automatically (signals and hooks) and from an admin button. "Ranked elsewhere" is used in the H2H PR view. | `main/pr_notable.py`, `main/signals.py` |
| Tournament pictures | start.gg profile images, stored locally (`Tournament.image`) and shown on the journey map. | `main/tournament_images.py` |

## Production tasks, in order
1. Back up the database and `media/` (the CLAUDE.md deploy order).
2. Install `requirements.txt` (which adds django-allauth) and Node 18 or newer.
3. Pull, `check`, then `migrate` straight away (new code on an old schema is the dangerous direction).
4. Add the nginx blocks and `.env` settings from the deploy guide. Copy the map files (`us.pmtiles`, fonts) and the Slippi Lab animation zips into `media/`.
5. Run the one-off commands (deploy guide §6):
   - `sync_startgg_ids`
   - `backfill_games`
   - `group_tournament_series`
   - `pull_tournament_images`
   - `recompute_pr_notable --dry-run`, then the real run
   
   **These have only been tested with mocked start.gg responses.** Check the first real run closely, especially the GraphQL field names in `games_import.py` and `tournament_images.py`.
6. Turn features on in Site Switches (deploy guide §7), then run the smoke test (§8).
7. Tell the PR team that **PR notable is now automatic**. On the December data it drops from 200 hand-kept players to 57. National players are still highlighted through "ranked elsewhere".

## Behaviour changes existing users will notice
- The login page moves to `/accounts/login/`, and the red Admin button only shows for staff.
- Logged-in users who aren't superusers get 403 on superuser pages instead of a login redirect. `/pr-table/` is now superuser-only, matching CLAUDE.md; it had no protection in the code.
- PR notable is read-only in admin and recalculated automatically.
- `/tournaments` hides online events by default and has new filters. The series "kind" filter was removed, because kinds aren't classified reliably.
- Player set tables gained a Round column and replay icons (when replays are on). The Edit link is now staff-only (that was a bug).

## Decisions Tom made (keep unless he says otherwise)
- Elo is **Michigan-first**. Player charts default to Per event; PR-analysis charts default to Timeline (real dates).
- The gold ◆ marks only the **10 hardest event wins** (the lowest run odds).
- PR notable = PR-eligible, or beat a PR-eligible player in the active season. National and regional players count through "ranked elsewhere" (2 years).
- Replays and downloads are intended to be **Logged-in**.
- Series: public pages show only human-confirmed details. Saving the manage form also copies the day into the guessed weekday. "Active" for unconfirmed series is **60 days for now**; the goal is fully user-managed, because annual events don't fit a window.
- "Bi-weekly" is the label for every-two-weeks series.

## Left open / to do later
- **Remove later:** the review page's old "Edit details" form (`_review_card.html`, `SeriesEditForm`, the `'edit'` action in `views_series.py`). It's marked `TODO(remove later)`.
- **Series "active":** move to fully user-managed. Consider per-kind windows or an "annual" kind in the meantime.
- **Journey:** the Cinematic and Split layouts lack the chapter bar and hover tools. Check smoothness on a real GPU (only checked with software rendering). Venue count labels sit at the base of the columns.
- **Cache:** changing a series logo can take 15 minutes to show on the journey page (the cache key doesn't include logos).
- **Replays:** an "ignored" match status needs a model change (today "ignore" means unmatched and unpublished, and a re-upload re-matches it). Node runs one process at a time; two would halve ingest time.
- **Accounts:** email (verification and password reset) needs an SMTP provider. The UI for claiming a player ("this is me") isn't built.
- **Elo:** no dark-mode styling. The national seeds give top ratings above 3000; consider the seed scale before making Elo public.
- **Ideas Tom picked for next:** alias-aware global search, and a PR team workspace (eligibility suggestions, season data gaps, duplicate detection).
- **Later idea:** a full visual refresh (Bootstrap 5 only, a grouped nav, shared components). An opinion on React vs islands is recorded in this session: islands (Solid or Preact) only where needed.

## Working notes for the next session
- Tests live in one big `main/tests.py`. Parallel agents all appending to it caused most merge conflicts; consider splitting it into `main/tests/` (this would change a CLAUDE.md convention).
- A setup that worked:
  1. The integrator owns models, migrations, `base.html`, `urls.py` and settings.
  2. Each agent gets its own worktree, its own Postgres copy (`CREATE DATABASE x TEMPLATE melee_dev`) and its own port.
  3. Resume the same agent for follow-ups in its area.
- Worktrees were created from `main`, not the current branch, so agents had to reset onto the feature branch first. Tell new agents to check their base.
- Offline-only files, not in git: `media/maps/us.pmtiles` (a symlink to `~/Uploads/us.pmtiles`), `media/maps/fonts/` (generated), `media/slippilab-zips` (a symlink into `offline/`), and `media/replays/` (the ingested sample tournament, Zam's Club 10).
