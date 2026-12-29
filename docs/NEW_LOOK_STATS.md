# New look: Stats

The brief is `NEW_LOOK_PARTS.md`. Mockup: http://127.0.0.1:8010/blend/stats-list.html (tabs `?tab=scene`, `?tab=one`).

## Exact next step

Write `views_stats.py` (period, tabs), `stats.html`, `stats_records.html`, `stats.css`, `stats.js`: the frame and the Records tab.

## Checklist

- [x] `main/stats_book.py`: records, scene, number one, cached by data version
- [ ] Frame: years on the left, tabs, `views_stats.py`, `stats.html`, `stats.css`, `stats.js`
- [ ] Tab Records (`?tab=records`, also the old `?tab=general`)
- [ ] Tab The scene (`?tab=scene`)
- [ ] Tab Number one (`?tab=one`)
- [ ] Tab Power ranking (`?tab=pr`)
- [ ] Tab Elo (`?tab=elo`)
- [ ] Tab Characters and stages (`?tab=stages`)
- [ ] Three-player head to head (`?tab=h2h&p3=`)
- [ ] `/elo/?season=` and `?year=`
- [ ] Tests `main/tests_new_stats.py`, then the whole suite once
- [ ] `tools/check_pages.py` at all widths; click every control at 1440 and 390; compare with the mockup

## What the old pages have, and where it goes

| Old | New |
|---|---|
| Season and year filters on Records | Years on the left as in the mockup, season in a menu above the tabs |
| Top 10 rivalries with record and a link to compare | Records, "Most played rivalry" opened |
| Best win streaks, most sets, most events, biggest events (10 each) | Records, each row opens its top ten |
| Tournaments per year | The scene |
| PR: season, top N, min sets; grid; win rate; most active; rank movement | Power ranking |
| Elo: region, season; season chart; spread of ratings; Elo and PR order; upsets; gains | Elo |
| Stages: season, year, region, min games, PR sets only; coverage; matchups; stage picks; win rate by stage | Characters and stages |
| Head to head, two players | Already `/compare/` |
| Head to head, three players, pinned opponents, win rate chart | Its own page at the same address |
| `/elo/` as of a season or year; region, min sets, active, name, sorting, movers, row chart | Its own page at the same address |

## Decisions

- Records follow `main/records.py`: DQs never count.

## Left out, and why

Nothing yet.
