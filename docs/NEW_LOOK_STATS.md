# New look: Stats

The brief is `NEW_LOOK_PARTS.md`. Mockup: http://127.0.0.1:8010/blend/stats-list.html (tabs `?tab=scene`, `?tab=one`).

## Exact next step

Nothing left. Changes wanted in files of other parts are under "For other parts".

Files: `views_stats.py` (page and tabs), `views_stats_tabs.py` (Records, The scene, Number one, Power ranking), `views_stats_elo.py`,
`views_stats_stages.py`, `views_stats_trio.py`, `stats_book.py` (numbers), `ui/stats_*.html`, `site/stats.css`, `site/stats.js`.
A tab named `x` uses `stats_x.html`.

## Checklist

- [x] `main/stats_book.py`: records, scene, number one, cached by data version
- [x] Frame: years on the left, tabs, `views_stats.py`, `stats.html`, `stats.css`, `stats.js`
- [x] Tab Records (`?tab=records`, also the old `?tab=general`)
- [x] Tab The scene (`?tab=scene`)
- [x] Tab Number one (`?tab=one`)
- [x] Tab Power ranking (`?tab=pr`)
- [x] Tab Elo (`?tab=elo`)
- [x] Tab Characters and stages (`?tab=stages`)
- [x] Three-player head to head (`?tab=h2h&p3=`)
- [x] `/elo/?season=` and `?year=`
- [x] Tests `main/tests_new_stats.py`, then the whole suite once
- [x] `tools/check_pages.py` at all widths; click every control at 1440 and 390; compare with the mockup

## What the old pages have, and where it goes

| Old | New |
|---|---|
| Season and year filters on Records | Years on the left as in the mockup, season in a menu above the tabs |
| Top 10 rivalries with record and a link to compare | Records, "Most played rivalry" opened |
| Best win streaks, most sets, most events, biggest events (10 each) | Records, each row opens its top ten |
| Tournaments per year | The scene |
| PR: season, top N, min sets; grid; win rate; most active; rank movement | Power ranking |
| Elo: region, season; season chart; spread of ratings; Elo and PR order; upsets; gains | Elo |
| Stages: season, year, region, min games, PR sets only; coverage; matchups; stage picks; win rate by stage | Characters and stages. Win rates count close matches (40 to 60% odds) unless the toggle is off, `?close=0` (Tom, 2026-12-29) |
| Head to head, two players | Already `/compare/` |
| Head to head, three players, pinned opponents, win rate chart | Its own page at the same address |
| `/elo/` as of a season or year; region, min sets, active, name, sorting, movers, row chart | Its own page at the same address |

## Decisions

- Records follow `main/records.py`: DQs never count. Every finished set counts, so totals are a little above the mockup's.
- Record holders are Michigan players, as in the mockup. "Everyone" shows all players, as the old page did.
- "Most sets played" was added to Records because the old page had it. "Strongest field" says "top-eight average", which is what it is.
- Doubles nights imported like singles are left out of upsets.
- A season wins when an old link gives both a season and a year.
- Two players go to `/compare/`. Three keep the old address and get their own page.
- "Tournaments per year" is the count beside each year on the left.
- The spread of Elo uses 200-point bars, not 100, so every bar can carry its count on a phone.

## Left out, and why

- The season chart's switch from dates to one step per event: the new season page shows dates only, and this matches it.
- Grouping records by "general" and "records": one tab holds both. The old addresses still open it.
- Sorting the season and year Elo page by clicking a heading: the "Order" menu does it, and old links with `sort=` and `dir=` still work.
- The win rate of three players as one line chart: a bar for each player and year instead, so it doesn't rest on color.

## For other parts

- `ui/compare.html` says "Show all 0 sets": the count needs its own number from the view (`add` can't take a list's length).
- Compare has no way to add a third player. The address is `/analytics/?tab=h2h&p1=&p2=&p3=`.
