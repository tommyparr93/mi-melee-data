# New look: progress

Branch `feature/new-look`. It includes `feature/release-prep` (step 1, see `RELEASE_PREP.md`).
Nothing is pushed or deployed. The plan is `design/BUILD_PLAN.md` on the ui-overhaul branch.

## Where it stands

| Step | State |
|---|---|
| 1. Release prep | Done locally. Needs Tom: a fresh production backup to rehearse on, the shared-logo decision, a yes to go live |
| 2. Base page, search, staff switch, robots, sitemap, Elo page, contact page | Built and checked |
| 3. Event page | Built and checked |
| 3. Player page | Built and checked |
| 4. Home, events, series, players, compare, rankings, log in | Built and checked. Real phones still to try |
| Events side panel, PR nominations, PR seasons, player by series | Built and checked |
| Stats, Journey, Replays, error pages | Built and checked |
| Add a tournament, merge players, ranking seasons, series editing, Ask Tom | Left on the old look (Tom, 2026-12-28) |

Notes for each part: `NEW_LOOK_RANKINGS.md`, `NEW_LOOK_LISTS.md`, `NEW_LOOK_PLAYER.md`, `NEW_LOOK_STATS.md`,
`NEW_LOOK_JOURNEY.md`, `NEW_LOOK_REPLAYS.md`. Tom's page notes, sorted into parts: `NEW_LOOK_PARTS.md`.

## How it fits together

- **Switch:** Site Switches, "New look": off, staff or public. `main/look.py` picks the view, so each
  URL keeps its old view untouched. Turning the switch off is a complete undo. Default: staff.
- **One record rule:** `main/records.py`. Every finished set counts except DQs. The old pages keep
  their own counting, so old and new numbers can differ a little.
- **Event page:** `views_event.py`, `event_page.py`, `static/site/event.css`.
- **Player page:** `views_player.py`, `player_page.py`, `static/site/player.css`, `chart.js`.
  Tabs are plain links that HTMX swaps into `#pmain`; the server sends only that part. No React.
- **Lists:** `views_browse.py` with `browse.css` and `events.css`. Events has three views: by date
  (`/tournaments`), by series (`/series/`) and on a map (`/tournaments/map`). The map is plain SVG drawn by
  the server (`_michigan.html`, `_dot.html`); `map.js` only adds the names. Dots use the middle coordinate of a
  city's events, and cities within 7 km share one.
- **Compare, rankings, home:** `views_compare.py`, `views_rankings.py`, `views_home.py`, each with its own css file.
- **Log in and account pages:** `account/site_base.html` picks the new or the old frame.
- **Shared:** `base_new.html`, `site.css`, `site.js`, `templatetags/ui.py`, templates in `main/ui/`.
- Never load Bootstrap on a new-look page.

## Decisions made while building

- Old player links still work: `?tab=elo`, `tournaments`, `stages`, `replays`, `?pr_season=`, `?pr_view=`.
- "PR view" is a switch beside the player tabs: sets that count for the PR, against PR notable players, in the current season. It stays on from player to player (a cookie) until switched off (Tom, 2026-12-29).
- An event where someone only had DQs is listed, but is not in their number of events.
- The player's Replays tab shows only when there is a replay the visitor may see. Sets with a public replay link to it.
- On every list, the name opens its page. The rest of the bar opens the panel or the row, and on phones the page.
- Check each page against its mockup in `design/blend/` at 1440 and 1920. Tom wants the same fullness.
- Home shows start times only for series whose details someone confirmed. Until then it says when each was last held.
- Home has no power ranking (Tom, 2026-12-29).
- The list on the left is the same on a series page and on its events (`_pics_event.html`); keep it that way (Tom, 2026-12-29).
- No small explaining text on pages (Tom). "How Elo works" is linked in the footer only.
- Few filters in the bar; the rest go under "More filters".
- Compare has an "Add a third player" box. Three players open their own Stats page.
- The contact page and its links stay hidden until `CONTACT_EMAIL` is set.

## Checks

- Tests: `python manage.py test --settings=melee.test_settings`. The new ones are `main/tests_new_*.py`.
- Pages: `python tools/check_pages.py http://127.0.0.1:8000 /player/500427/ --out shots` looks for script
  errors, sideways scrolling, small boxes and taps, cut-off and overlapping text at seven widths. Needs Playwright.
- Old addresses: `python tools/check_addresses.py http://127.0.0.1:8000` opens 54 of them. It needs the new look on for everyone.
- Good test pages: events 1354624 (2,421 players), 943698 (no places), 1247386 (same place for all),
  981946 (not rated); players 500427 (long history), 149037 (most sets), 1050 (no Elo), 2 (no sets),
  2413721 (no name).

## Local database

This worktree's `.env.sandbox` points at its own copy, `melee_newlook`, with migration 0063 applied and the
switch on public. The shared development database was not changed. Edits made in this site's admin stay
in the copy.

## Parked

- Tom tried an overview with latest results and top opponents, and Elo in its own tab. Put back for now
  (2026-12-28), to adjust later. That version is commit `18cb27a`.

## Next

1. Tom looks it over, and picks an idea for a player's results by series (`design/blend/player-series.html`; A is built).
2. Try it on a real phone and in Safari.

Before launch:

- Turn on `journey_v2`.
- Put the season graphics 18 to 24 in `media/season_graphics/` and the three video stills in
  `media/season_videos/posters/` on the server, and set the graphics on their seasons. Media is not in git.
- Check that the server sends byte ranges for videos, or skipping ahead won't work.
- The PR head-to-head grid is open to all on the new look. The old one was for top admins only.
- Check upload limits and the `.js` file type on the server. Very big replay uploads are untried.
- The first Stats load after a cache clear took 2 to 4 seconds here.
- Known old problem: undoing a wrong replay match keeps the name it learned.
- Waiting on Tom: a fresh production backup, the contact email, the shared-logo decision, an ok for the small
  migration for the defaults, and a yes to go live.
