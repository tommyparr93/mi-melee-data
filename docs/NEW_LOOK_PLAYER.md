# New look: Player part

Page: `/player/<id>/`. The job and rules are in `NEW_LOOK_PARTS.md`.

## Checklist

- [x] Left column: small text and "Plays most at" gone
- [x] No explaining text on any tab
- [x] "Plays at" tab gone; Results has "By event | By series"; `?tab=series` and `?tab=tournaments` land right
- [x] Mockup with three ideas: `../ui-overhaul/design/blend/player-series.html`, committed there
- [x] Best idea (A) built into Results, By series
- [x] Clean place for a Replays tab
- [x] `main/tests_new_player.py`
- [x] Whole suite once: 740 tests, one failure, in the three-player link the Stats part was changing (`test_old_head_to_head_links_come_here`)
- [x] `check_pages.py` clean at seven widths, every control clicked at 1440 and 390

## Next step

None. Real phones are still to try.

## How it works

- `views_player.py`: `TABS` holds each tab's label, template and the function that fills it. `_open_tabs()` says who sees it.
- **To add Replays:** write a function that returns the context, add a line to `TABS` and to `_open_tabs()`, and take `replays` out of
  `OLD_TABS` (today `?tab=replays` opens Results). A tab gets `career` and `ask` (params, season, PR only, show all, history).
- By series: `?tab=results&by=series`. Opening a row asks for `&at=<slug>` and gets `_series_events.html`: the places chart
  (`static/site/places.js`), then each event with the same bar as By event (`_run.html`), so its sets open too.
- `Career.series_rows(season, others=True)` ends with a "No series" row, so the rows add up to all their events.

## The three ideas in the mockup

- **A, Open the row (built):** each series opens in place: a line of places over time, then every event with its sets.
- **B, Side by side:** series in a list on the left, the picked one on the right.
- **C, One timeline:** a dot for every event on one shared calendar, a line per series; a dot opens its sets.

A works the same way as the other lists on the site, keeps the numbers of all series comparable, and is as good on a phone. B needs a menu
on phones. C is good to look at, but dots pile up for someone who goes every week.

## Decisions

- An event where they only had a DQ is not a visit to the series, as in their number of events. It is still listed by event.
- On the places chart a mouse click opens the event below and a tap only shows it, like the Elo chart. Arrow keys and Enter work.
- Places are spaced like a bracket: 1st to 2nd is as big a step as 9th to 17th. Under three places there is no chart.
- The Series menu under By event also has "No series".

## Put back from the old page

- Events out of state (left column).
- PR view (`?prview=on` / `off` flips and remembers it, `?pr=1` shows it once) changes Overview, Results, Head to head, Best wins, and Characters and stages.
  In Results the record and Elo change are then from those sets only.
- Characters and stages: season filter, PR view, the full lists, percentages, games by year, and how many sets have games recorded.

## Left out, and why

- The record of rated sets only: the page has one record rule.
- Where recorded games came from (replay or start.gg): explaining text.
- "Expand all" events in the Elo tab: events open one by one, and all are listed under Results.
- Colours for good and bad stage records: the bar and the percentage say it.

## Quick edits for staff (Tom, 2026-12-29)

- "Add character" (only when they have none) and "Set to Michigan" (only when they are not), under the name here and in the
  panel on Players. For staff who may change players. Code: `main/views_quick_edit.py`, `_quick_edit.html`.
- The characters they have played most come first. "Undo" shows right after a change. Each change is in the admin history.
- It never replaces a character; the Edit button does that.
