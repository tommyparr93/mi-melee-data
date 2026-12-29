# New look: the last four parts

Four people work here at the same time, one part each. Read this whole file first, then
`docs/NEW_LOOK_PROGRESS.md`, then in `../ui-overhaul/design/`: `BUILD_PLAN.md`, `REVIEW.md`.
Design mockups are in `../ui-overhaul/design/blend/`, served at http://127.0.0.1:8010/blend/ .

| Part | Pages | Mockup | You own |
|---|---|---|---|
| Stats | `/analytics/` with every tab except head to head, `/elo/?season=` and `?year=` | `stats-list.html` (Ledger list layout, Tom's pick) | `views_stats.py`, `urls_elo.py`, `urls_stages.py`, `stats.css`, `stats.js`, `tests_new_stats.py`, `elo_list` in `views_rankings.py` |
| Journey | `/journey/` | `journey-list.html` (Ledger layout, Tom's pick) | `views_journey_page.py`, `urls_journey.py`, `journey.css`, `journey.js`, `tests_new_journey.py` |
| Replays | browse, watch, a player's Replays tab, upload, upload list, upload review | `replays.html`, `watch.html`, `upload.html` | `urls_replays.py`, `urls_replay_upload.py`, `main/replays/`, `views_replays_new.py`, `replays*.css/js`, `views_player.py`, `player.html`, `tests_new_replays.py` |
| Staff | series edit and review, season list, add, edit and manage, add an event, join duplicates, Ask Tom, chart styles, error pages (404, 403, 500) | none: match the finished pages | `urls.py`, `urls_series.py`, `views_staff.py`, `staff.css`, `staff.js`, `tests_new_staff.py` |

css and js live in `static/site/`, templates in `main/templates/main/ui/` with your part's name first
(`stats_*.html`, `journey_*.html`, `replays_*.html`, `staff_*.html`).

## Rules

1. **Build to the mockup.** Tom has twice sent work back because a page was thinner than its template.
   Same layout, same size of rows and pictures, same use of the screen's width. Take photos of the mockup and of
   your page at 1440, 1920 and 390 wide and compare them side by side before you call it done.
2. **Nothing people can do today may be lost.** List every control and number on the old page first. Each one ends up on the
   new page, or in your note with the reason.
3. **The old page stays untouched.** Wire each address with `by_look(new=..., old=...)` from `main/look.py`. Do not edit old
   templates or change what old views return. Reuse their queries and permission checks. Old links keep working.
4. **No Bootstrap, jQuery or React** on a new-look page. Extend `base_new.html`. Use the tokens and parts in
   `static/site/site.css`, and what is in `templatetags/ui.py`. HTMX is loaded.
5. **Shared files are read-only:** `base_new.html`, `site.css`, `site.js`, `ui.py`, `docs/NEW_LOOK_PROGRESS.md` and everything another part owns.
   Need a change there? Put it in your own css or js if you can, else ask for it in your report.
6. Names go through `show_name`. No grey dot for a player with no known character. Records use `main/records.py`
   (DQs never count). Where Elo leads, say "Elo is not the power ranking". With Elo switched off, the page never mentions Elo.
7. In a list, clicking the name opens its page and clicking the rest of the bar expands it or shows it in the side panel.
   Lists show 20 rows, then "Show more".
8. Words on the site are short and plain. No "tournament organizer dashboard" talk. No text that explains the design.
9. Charts: follow the look of `static/site/chart.js` and `lines.js`. Never colour alone.
10. The repository is public. No credentials, server names, addresses of people or production details in code or docs.
    Never read `.env*` or key files, and never print credentials.

## Working together

- Work directly in this folder, on the branch that is checked out. Never switch branch, stash, reset, rebase, push or deploy.
  Never touch the other worktrees.
- Commit small and often, only your own files: `git add <files> && git commit -m "One short line" -- <files>`.
  One short line, no co-author. If git says it is locked, wait a few seconds and try again.
- The site runs at http://127.0.0.1:8002 and reloads by itself. Do not start or stop servers. A page that fails for a few
  seconds may be someone else saving: wait and retry before looking for a bug of your own.
- The database is a local copy, shared by all four. Do not change Site Switches in it; test those states in unit tests. If you need a logged-in
  person, make a user named `nl_test_<part>_...` with a session made in `manage.py shell`, and delete it when done.
  Delete nothing else.
- Python: `D:/NEW DEV/melee/venv-workstation/Scripts/python.exe`. In Git Bash set `MSYS_NO_PATHCONV=1` when an argument starts with `/`.
- A shell command over about 20,000 characters is refused. Write files with the file tool, one at a time.
- You can be cut off at any time. Keep `docs/NEW_LOOK_<PART>.md` from the start: checklist, exact next step, decisions, what
  was left out and why. Commit it with your work.

## Done means

- `manage.py test main.tests_new_<part> --settings=melee.test_settings` passes: each page for a visitor, a member, an organizer and staff where
  that matters, Elo off, no results, old addresses, and that the old look still answers. Then the whole suite once.
- `python tools/check_pages.py http://127.0.0.1:8002 /your/page/ --out <scratch folder>` is clean at all seven widths. It needs the Python
  in `C:/Users/Tom/.kiro/crew/scratch/b5bddcf5/shotenv/Scripts/python.exe`, which has Playwright.
- You clicked every control in a real browser with a Playwright script and saw it work, at 1440 and at 390.
- Known false alarms of the checker: sticky headers over text, and wide tables that scroll inside their own box.
- Your report: what works, what you left out and why, what you could not check, and any change you need in a shared file.

## The job for each part

**Stats.** `/analytics/` matching `stats-list.html` (read `stats.css` and `stats.js` too), with nothing lost from today's tabs: general,
records, PR, Elo, stages and characters. Old code: `AnalyticsView`, `AnalyticsRecordsView` and `AnalyticsPRView` in `views.py`, `views_elo.py`,
`views_stages.py`, `elo_queries.py`, `partials/analytics_*.html`. Keep the character matchup grid, the PR charts, every filter and every
`?tab=`. Three-player head to head (`?tab=h2h&p3=`) gets a new-look page, or a reason why not. `/elo/?season=` and `?year=` get
one too. `views_stats.py` is a stub that shows the old page. Label numbers truthfully: the mockup called the best eight players' average
"average Elo". Cache heavy numbers by data version; the server is small.

**Journey.** `/journey/` matching `journey-list.html` (read `journey.css`, `journey.js`, `journey-land.js` too), keeping the existing MapLibre
engine in `static/js/journey/`, `views_journey.py` and `main/journey/`. Do not edit engine files the old page uses. Nothing lost: zoom, home zip
code, event card, playback, every filter, the features of the three old layouts, old addresses. Pick players with a type-to-search
box (`views_compare.compare_players`), not a dropdown. If the street map can't load, the page still works and says so. Switches:
`journey_access`, `journey_v2`, `elo_journey`, `journey_default_layout`. `views_journey_page.py` is a stub.

**Replays.** Browse, watch, upload, upload list and review matching the mockups, and a Replays tab on the player page. Keep the viewer engine and
every filter, download, permission check, address and action (match, swap, publish, unpublish, retry). The switches keep deciding who
sees what; nothing becomes more public. Fix the take-over bug in `REVIEW.md` (`main/replays/ingest.py`): a second upload never moves,
takes over, hides or unpublishes another person's set. It skips that game and says so; only staff can move it. Prove it with tests.
Upload shows percent, time left if known, and "keep this tab open". No resumable uploads yet. Test with small files; the disk is nearly full.

**Staff.** No mockup: match the finished pages, light and roomy. Series edit and review; season list, add, edit and manage (add player, search,
rank changes, removal); add an event; join duplicates; Ask Tom; error pages 404, 403, failed form check and 500 (the 500 page works
with no database). HTMX fragments need new versions too. Keep every permission check, CSRF and what each action does to the data. Merging and
removing can't be undone: say what will happen and ask once. Test actions in unit tests only. Never call start.gg or the paid chat service.
