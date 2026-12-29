# New look: Lists (players, events, series, map)

The job is in `NEW_LOOK_PARTS.md`. State: done, waiting for Tom to look at it.

## Checklist

- [x] Players: "Plays most at" gone, column and query
- [x] Players: starts with Michigan and Last year; one "When" menu with the seasons
- [x] Players: character and Power ranked in "More filters"; one click to search everyone
- [x] Players: no Elo sentence in the header
- [x] Events: name, series, year and order; city, size, where and Has replays in "More filters"
- [x] By series has only name and city, so it needs no menu
- [x] Event panel: top 8, no scroll bar of its own at 1440 x 900, nor on 720 high screens
- [x] Tests (`main/tests_new_lists.py`), page checks at seven widths, every control clicked at 1440 and 390
- [ ] Photos compared by eye. They could not be opened here, so sizes were measured against the mockups instead

## Next step

One change is needed in `site.js`, which belongs to the lead. On wide screens "More filters" shuts after each choice:
the list picks its first row with `first.click()`, and the "click outside" rule takes that for a real click. In that rule,
use `if (event.isTrusted && !menu.contains(event.target) ...`. Until then people open the menu again for a second choice.

## Decisions

- `?played=` holds both jobs: `30`, `90`, `any`, or `s<id>` for a season. Nothing, `365` or a bad value means the last year.
- "Played" is a finished set that is not a DQ (`_who_played`). It is looked up once per choice and kept 15 minutes.
- Only seasons that have events are offered. National lists and seasons before 2021 have none.
- An old link without `?played=` now starts with the last year too.
- "Last played" in the table comes from the same sets, so it agrees with the filter.
- The panel says "Top 8", or "Results" when fewer than eight have a place. Ties for 8th all show. When more than ten
  share the top places, or everyone has the same one, no places show.
- The players panel shows two to four latest results on lower screens, so it fits; six on tall ones.
- Phones show all filters. The "Filters" button is gone, as only four boxes and the menu are left.
- The line that explained the dots on the map is gone (rule 2).

## Left out

- Tier, dates, venue, most players, online and season have had no box on the new events page since it was built. Old links
  with them still work. Tom wants fewer filters there, so none were added.
