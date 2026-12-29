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
| 4 and later | Not started |

## How it fits together

- **Switch:** Site Switches, "New look": off, staff or public. `main/look.py` picks the view, so each
  URL keeps its old view untouched. Turning the switch off is a complete undo. Default: staff.
- **One record rule:** `main/records.py`. Every finished set counts except DQs. The old pages keep
  their own counting, so old and new numbers can differ a little.
- **Event page:** `views_event.py`, `event_page.py`, `static/site/event.css`.
- **Player page:** `views_player.py`, `player_page.py`, `static/site/player.css`, `chart.js`.
  Tabs are plain links that HTMX swaps into `#pmain`; the server sends only that part. No React.
- **Shared:** `base_new.html`, `site.css`, `site.js`, `templatetags/ui.py`, templates in `main/ui/`.
- Never load Bootstrap on a new-look page.

## Decisions made while building

- Old player links still work: `?tab=elo`, `tournaments`, `stages`, `replays`, `?pr_season=`, `?pr_view=`.
- "PR sets only" follows the old PR view: sets that count for the PR, against players it looks at.
- An event where someone only had DQs is listed, but is not in their number of events.
- Replays have no tab yet (not in the first release). Sets with a public replay still link to it.
- The contact page and its links stay hidden until `CONTACT_EMAIL` is set.

## Checks

- Tests: `python manage.py test --settings=melee.test_settings`. The new ones are `main/tests_new_look.py`.
- Pages: `python tools/check_pages.py http://127.0.0.1:8000 /player/500427/ --out shots` looks for script
  errors, sideways scrolling, small boxes and taps, cut-off and overlapping text at seven widths. Needs Playwright.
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

1. Try it on a real phone.
2. Step 4 of the plan.
