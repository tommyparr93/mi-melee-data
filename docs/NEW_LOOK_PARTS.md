# New look: the workstreams

Six people work here at the same time, one part each. Read this whole file first, then
`docs/NEW_LOOK_PROGRESS.md`. Design mockups are in `../ui-overhaul/design/blend/`, served at http://127.0.0.1:8010/blend/ .
The plan and an outside review are in `../ui-overhaul/design/`: `BUILD_PLAN.md`, `REVIEW.md`.

| Part | Pages | You own |
|---|---|---|
| Rankings | `/pr_season/<id>`, `/pr-eligible-players/`, `/pr-table/`, error pages (404, 403, failed form check, 500) | `views_rankings.py` (all but `elo_list`), `season.html`, `shortlist.html`, `grid.html`, `_ranked.html`, `rankings.css`, `rankings.js`, `errors_*.html`, handlers in `melee/urls.py`, `tests_new_rankings.py` |
| Lists | `/player`, `/tournaments`, `/series/`, `/tournaments/map` | `views_browse.py`, `players.html`, `_players_list.html`, `events.html`, `_events_list.html`, `_series_list.html`, `_places_list.html`, `_peek_*.html`, `browse.css`, `events.css`, `tests_new_lists.py` |
| Player | `/player/<id>/` | `views_player.py`, `player_page.py`, `player.html`, `_player_main.html`, `_tab_*.html`, `_run.html`, `_h2h_sets.html`, `player.css`, `tests_new_player.py`, the mockup `../ui-overhaul/design/blend/player-series.html` |
| Stats | `/analytics/` with every tab except head to head, `/elo/?season=` and `?year=` | `views_stats.py`, `urls_elo.py`, `urls_stages.py`, `stats_*.html`, `stats.css`, `stats.js`, `tests_new_stats.py`, `elo_list` in `views_rankings.py` |
| Journey | `/journey/` | `views_journey_page.py`, `urls_journey.py`, `journey_*.html`, `journey.css`, `journey.js`, `tests_new_journey.py` |
| Replays | browse, watch, upload, upload list, upload review, and the piece for a player's Replays tab | `urls_replays.py`, `urls_replay_upload.py`, `main/replays/`, `views_replays_new.py`, `replays_*.html`, `replays*.css/js`, `tests_new_replays.py` |

css and js live in `static/site/`, templates in `main/templates/main/ui/`.

**Left on the old look for now (Tom, 2026-12-28):** add a tournament, merge duplicate players, power ranking seasons, and the other
staff tools (series edit and review, Ask Tom, chart styles). Do not work on them.

## Rules

1. **Match the mockup where there is one.** Tom has twice sent work back because a page was thinner than its template.
   Same layout, same size of rows and pictures, same use of the screen's width. Compare photos of the mockup and of
   your page at 1440, 1920 and 390 wide before you call it done. **Tom's notes below beat the mockup.**
2. **Clean pages (Tom, 2026-12-28).** No small explaining text under titles, tables or numbers: no "Elo is not the power ranking" lines, no
   record rules, no "How Elo works" links. The link in the page's bottom right is enough. Keep only words someone needs to use the
   page, such as "no players match".
3. **Few filters.** Show the three or four that matter most. The rest go in the shared "More filters" menu:
   `<details class="more more-f"><summary>More filters</summary><div class="menu">selects and checks</div></details>` inside
   `form.filters`. `site.css` and `site.js` already style it, close it, and show how many are in use.
4. **Nothing people can do today may be lost**, except what Tom asks to remove. List every control and number on the old page
   first. Each one ends up on the new page, or in your note with the reason.
5. **The old page stays untouched.** Wire each address with `by_look(new=..., old=...)` from `main/look.py`. Do not edit old
   templates or change what old views return. Reuse their queries and permission checks. Old links keep working.
6. **No Bootstrap, jQuery or React** on a new-look page. Extend `base_new.html`. Use the tokens and parts in
   `static/site/site.css`, and what is in `templatetags/ui.py`. HTMX is loaded.
7. **Shared files are read-only:** `base_new.html`, `site.css`, `site.js`, `lines.js`, `chart.js`, `ui.py`, `docs/NEW_LOOK_PROGRESS.md`, this file, and
   everything another part owns. Need a change there? Put it in your own css or js if you can, else ask for it in your report.
   `tests_new_look.py` is shared: change only a test that your own change makes wrong, and commit it at once.
8. Names go through `show_name`. No grey dot for a player with no known character. Records use `main/records.py`
   (DQs never count). With Elo switched off, a page never mentions Elo.
9. In a list, clicking the name opens its page and clicking the rest of the bar expands it or shows it in the side panel.
   Lists show 20 rows, then "Show more". Never put a scrolling box inside a scrolling page if it can be avoided.
10. Words on the site are short and plain. No "dashboard" talk. No text that explains the design.
11. Charts: follow the look of `static/site/chart.js` and `lines.js`. Never colour alone.
12. The repository is public. No credentials, server names, addresses of people or production details in code or docs.
    Never read `.env*` or key files, and never print credentials.

## Working together

- Work directly in this folder, on the branch that is checked out. Never switch branch, stash, reset, rebase, push or deploy.
  Never touch the other worktrees (the Player part may add its one mockup file, and commit only that file there).
- Commit small and often, only your own files: `git add <files> && git commit -m "One short line" -- <files>`.
  One short line, no co-author. If git says it is locked, wait a few seconds and try again.
- The site runs at http://127.0.0.1:8002 and reloads by itself. Do not stop it. If it is down for over a minute, run your own on a free
  port from 8021 up and stop only that one. A page that fails for a few seconds may be someone else saving: retry first.
- The database is a local copy, shared by all. Do not change Site Switches in it; test those states in unit tests. If you need a
  logged-in person, make a user named `nl_test_<part>_...` with a session made in `manage.py shell`, and delete it when done.
  Delete nothing else.
- Python: `D:/NEW DEV/melee/venv-workstation/Scripts/python.exe`. In Git Bash set `MSYS_NO_PATHCONV=1` when an argument starts with `/`.
- Keep commands quick: run your own tests while you work, and slow independent checks side by side, not one after another.
- A shell command over about 20,000 characters is refused. Write files with the file tool, one at a time.
- You can be cut off at any time. Keep `docs/NEW_LOOK_<PART>.md` from the start: checklist, exact next step, decisions, what
  was left out and why. Commit it with your work.

## Done means

- `manage.py test main.tests_new_<part> --settings=melee.test_settings` passes: each page for a visitor, a member and staff where
  that matters, Elo off, no results, old addresses, and that the old look still answers. Then the whole suite once.
- `python tools/check_pages.py http://127.0.0.1:8002 /your/page/ --out <folder in $KIROCREW_SCRATCH>` is clean at all seven widths. Use the Python in
  `C:/Users/Tom/.kiro/crew/workspace/melee-shots/env/Scripts/python.exe`, which has Playwright.
- You clicked every control in a real browser with a Playwright script and saw it work, at 1440 and at 390.
- Known false alarms of the checker: sticky headers over text, and wide tables that scroll inside their own box.
- Your report: what works, what you left out and why, what you could not check, and any change you need in a shared file.

## The job for each part

**Rankings.** Tom's notes:
- On a season page, clicking the graphic makes it grow on the same page. Today it opens a new tab. Use a `<dialog>`: the picture as big
  as the screen allows, closed by Escape, a click outside, a close button. Focus comes back. Look at how the old
  `pr_season_detail.html` did it. The video keeps its own full-screen button.
- Remove the small text under the season's title: the dates and the sentence about who came 1st, who climbed and how many
  are new. Remove the note under the Elo chart too. A season with no ranking still says so, in one line.
- "PR shortlist" is now called "PR nominations" everywhere on the new look, including titles, link previews and the button on an active season.
  The word "shortlist" no longer shows. Addresses stay the same. Remove the small text under the title there and on the grid.
- On the head-to-head grid, clicking a score such as 3–2 brings up that head to head: both names, the record, and each set with its
  event, date, round and score, in a pop-up on the same page, with a link to Compare. The sets shown must add up to the score clicked
  (same season and PR rules). It works by keyboard and by touch, and as a plain link without script.
- The names across the top are links to the player, like the names down the side. Keep both in view while scrolling.
- More menu: Series, PR head to head and How Elo works are already gone from it. The grid is reached from the nominations page.
Also the error pages: 404, 403, failed form check and 500, in the new look, short and friendly, with a way back and the search. The 500 page
works with no database. Follow the look switch where that is safe; the old look keeps what it has.

**Lists.** Tom's notes:
- Players feels overfilled. Remove the "Plays most at" column, and its query if nothing else uses it. Let the rest breathe.
- The list starts with Michigan players who played in the last year. Both filters show as chosen, and both can be changed.
- Add a filter by season: players who played in that season. Suggested: one "When" menu with Last year (start), Last 90 days, Last 30 days,
  Any time, then the seasons, so one filter does both jobs. Use real sets at events in that season, never DQs only, and keep it fast.
- Show only the main filters: name, where from, when, order. Character and Power ranked go in "More filters".
- A name search that finds nobody because of the starting filters offers one click to search everyone. Old links with
  `?played=`, `?region=`, `?char=`, `?ranked=` still work.
- Remove the "Elo is not the power ranking" text in the header.
- Events also has too many filters. Keep name, series, year and order. City, size, where and Has replays go in "More filters". Do the
  same for By series if it needs it.
- The event side panel shows the **top 8**, not the top 3. It should fit without a second scroll bar at 1440 x 900: tighten rows, or drop the biggest
  upset below the fold before the top 8. Ties and events with fewer than 8 players must read right. Same for the series panel's
  latest event if it lists places.

**Player.** Tom's notes:
- Remove the small text at the bottom of the left column (records rule, Elo note, How Elo works) and "Plays most at" there.
- Remove the "Plays at" tab. It becomes a choice inside Results, such as "By event | By series". `?tab=series` and `?tab=tournaments` still land right.
- Tom wants a better click-through on results by series, and asked to see ideas. First make a mockup page with three clearly different ideas, real
  data and working clicks: `../ui-overhaul/design/blend/player-series.html`, in the look of the other mockups there, one below the other with a short
  letter and name each. Then build the one you think is best into the site, so Tom can judge it live. For example: a series row opens in place to
  show every time they went (date, place, record, Elo change) with a small line of their places over time; clicking the series name goes to its page.
- Best wins stays as it is. Tom will come back to it. The Overview stays as it is too.
- Follow rule 2 on every tab. Leave a clean way for a Replays tab to be added later: the Replays part makes the piece, the lead wires it.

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

**Replays.** Browse, watch, upload, upload list and review matching `replays.html`, `watch.html` and `upload.html`. For the player page make
`replays_player_tab.html` and a function in `views_replays_new.py` that gives it its data for one player; the lead wires the tab. Keep the viewer engine and
every filter, download, permission check, address and action (match, swap, publish, unpublish, retry). The switches keep deciding who
sees what; nothing becomes more public. Fix the take-over bug in `REVIEW.md` (`main/replays/ingest.py`): a second upload never moves,
takes over, hides or unpublishes another person's set. It skips that game and says so; only staff can move it. Prove it with tests.
Upload shows percent, time left if known, and "keep this tab open". No resumable uploads yet. Test with small files.
