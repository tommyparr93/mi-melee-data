# New look: Rankings part

Pages: `/pr_season/<id>`, `/pr-eligible-players/`, `/pr-table/`, and the 404, 403, failed form check and 500 pages.

## Checklist

- [x] Season page: every season's graphic side by side, or its leaderboard (Tom picked "Slide", 2026-12-29)
- [x] Nominations: new name everywhere, small text gone, staff Edit link back
- [x] Grid: score opens the sets, top names are links, both name rows stay in view
- [x] Error pages, following the look switch
- [x] `main/tests_new_rankings.py`, then the whole suite once
- [x] `check_pages.py` at seven widths, every control clicked at 1440 and 390

## Next step

Nothing left in this part. Waiting for Tom to look at it, and to try it on a real phone.

## How it works

- **Season page:** `season.html`, `_season_*.html`, `season.css`, `season.js`. The season in the middle is the open one, and
  the address follows it. The switch turns it to its leaderboard: `/pr_season/<id>?view=list`.
- **One leaderboard at a time:** the page works out only the open season's. `season.js` asks for the others with
  `HX-Request`, which gets just `_season_board.html`, and fetches the two next to it early.
- **Graphic:** a plain link to the picture. `season.js` opens the `<dialog>` instead. "Full size" only shows when the
  picture is bigger than the screen. A season without a graphic gets a plain poster with its first three.
- **Video:** plays muted when it is in the middle, and loads only then. Its still is
  `media/season_videos/posters/<the video's name>.jpg`. Without a still the video loads its own first frame.
- **Sets behind a score:** `/pr-table/?p1=<id>&p2=<id>`, no new address. The pop-up asks for just the sets (`HX-Request`);
  without script the same link is a page with the sets above the grid. `_grid_sets()` is the one query both use, so the
  sets always add up to the score.
- **Grid scrolling:** where the table fits across, the page scrolls and the names stick under the top bar (`.fits`).
  Where it doesn't, the table scrolls in its own box, because a wide table can't do both any other way.
- **Sorting nominations:** click a column's name, and again to turn it round (`?ordering=wr`, `?ordering=-wr`). Phones hide two
  columns, so they also get the Order box. Players without sets stay last both ways.
- **Error pages:** `main/views_errors.py`, named in `melee/urls.py` and by `CSRF_FAILURE_VIEW` in `melee/settings.py`.
  Only a browser opening a page (Accept: text/html, not HTMX) gets them. Everything else keeps Django's short answer.
  They show only with DEBUG off: `DEBUG=False python manage.py runserver 127.0.0.1:8021 --insecure --noreload`.
- **500:** `errors_500.html` stands alone and asks the database nothing. If the switch can't be read because the database
  is down, everyone gets this page, also people on the old look.

## Old controls and where they went

| Old page | New look |
|---|---|
| Season: dates, movement note, counts in chips | Removed (Tom) |
| Season: Graphic / Rankings toggle, `#rankings` | The Graphics / Leaderboards switch |
| Season: Elo chart, and "Highest Elo today" for the running season | Removed. Elo is on the Players and Stats pages |
| Season: win % on the top three | Removed |
| Season: links to the grid, analytics and journey | Nominations page (grid) and the More menu |
| Nominations: season name | Browser tab title, and in the pop-up on the grid |
| Nominations: Admin link on each row | "Edit", for staff only, on wide screens. The old page showed it to everyone |
| Nominations: pages of 50 | 20 rows, then "Show more players" |
| Grid: 0-0 for players who haven't met | Empty |

## To know

- The old grid is for superusers only. The new one is open to everyone, as the build plan says.
- `check_pages.py` still reports a known false alarm here: the grid in its own box at 820 and narrower.
