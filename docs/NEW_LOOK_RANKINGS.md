# New look: Rankings part

Pages: `/pr_season/<id>`, `/pr-eligible-players/`, `/pr-table/`, and the 404, 403, failed form check and 500 pages.

## Checklist

- [x] Season page: small text gone, graphic grows on the same page
- [x] Nominations: new name everywhere, small text gone, staff Edit link back
- [x] Grid: score opens the sets, top names are links, both name rows stay in view
- [x] Error pages, following the look switch
- [x] `main/tests_new_rankings.py`, then the whole suite once
- [x] `check_pages.py` at seven widths, every control clicked at 1440 and 390

## Next step

Nothing left in this part. Waiting for Tom to look at it, and to try it on a real phone.

## How it works

- **Graphic:** a plain link to the picture. `rankings.js` opens the `<dialog>` instead. "Full size" replaces the old page's
  click on the picture, and only shows when the picture is bigger than the screen. A season with a video has no pop-up.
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
| Season: Graphic / Rankings toggle, `#rankings` | Both are on one page |
| Season: win % on the top three | Next to the record |
| Season: links to the grid, analytics and journey | Nominations page (grid) and the More menu |
| Nominations: season name | Browser tab title, and in the pop-up on the grid |
| Nominations: Admin link on each row | "Edit", for staff only, on wide screens. The old page showed it to everyone |
| Nominations: pages of 50 | 20 rows, then "Show more players" |
| Grid: 0-0 for players who haven't met | Empty |

## To know

- The old grid is for superusers only. The new one is open to everyone, as the build plan says.
- `check_pages.py` still reports known false alarms here: the season list's sticky title, and the grid in its own box
  at 820 and narrower.
