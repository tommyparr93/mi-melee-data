# New look: Replays

Rules and the job: `NEW_LOOK_PARTS.md`. Mockups: `replays.html`, `watch.html`, `upload.html`.

## Checklist

- [x] Take-over bug in `main/replays/ingest.py`, with tests
- [x] Browse (`/replays/`) with the side panel
- [x] Watch (`/replays/set/<id>/`, `/replays/rs/<id>/`)
- [x] Piece for the player page's Replays tab
- [x] Upload form with percent, time left, "keep this tab open"
- [x] Upload list
- [x] Upload progress and review: match, link names, swap, publish, unpublish, retry
- [x] Unit tests (`main/tests_new_replays.py`)
- [x] Photos against the mockups at 1440, 1920, 390
- [x] Every control clicked at 1440 and 390
- [x] `tools/check_pages.py` at seven widths
- [x] The whole test suite once

## Exact next step

Nothing left in this part. To check uploads again, use a copy of the site with its own database, never the shared one.

## Decisions

- New views are in `main/views_replays_new.py`; what an upload still needs is worked out in `main/replays/checking.py`. Old views stay as they are and are reused for data, files, permission checks and every action.
- The viewer (iframe, `/replays/viewer/`, files, downloads, daily limits) is not changed.
- Take-over: a set belongs to whoever sent the upload it came from. Games in someone else's set, or in a set with no known owner, are skipped and the log says so (`ALREADY UPLOADED ...`); the review page shows them. Staff and the command line can move sets.
- A name linked on the review page changes only that upload and teaches no alias, because an alias would change other people's uploads.
- A set somebody published counts as looked at, so it leaves "Have a look at these".
- People without permission get a page that says adding replays is for organizers, still with status 403.
- On Windows the registry can call `.js` files `text/plain`; then the viewer doesn't start on a dev machine. Add the type with `mimetypes.add_type('text/javascript', '.js')` when that happens. The server was not checked for this.

## For the lead

- The player's Replays tab is wired (ddc68d7).
- `base_new.html`: the menu has no link to uploads, which matters when replays are off and uploads are on.
- `base_new.html`: Replays isn't marked as the current page on `replay_rs_watch` and the upload pages.
- `base_new.html`: the default description and preview text mention Elo even with Elo off. The replay pages set their own.

## Known, not changed

- Undoing a wrong hand match keeps the name it taught (`review._learn`), so a later upload can link that name to the wrong player. The old page does the same.
- Not tried: zips of hundreds of MB, a real network cut in the middle of an upload, the server's own upload limits.

## Old controls and where they went

| Old | New |
| --- | --- |
| Browse: name, character, tournament, sort | The filter row (plus "against" another character) |
| Browse: stage, dates, biggest combo, region | More filters |
| Browse: event zip | Button above the list when one event is picked |
| Browse: set zip, "Log in to download" | Panel beside the list; watch page |
| Browse: Hidden badge | Same, on the row and panel |
| Watch: play, seek, frame step, 4 speeds, highlights, full screen, copy link, next game by itself, keys | Under the viewer; the keys are listed under Keys |
| Watch: 12 stats per game and for the set | 5 in the games table, all under All stats |
| Watch: downloads, start.gg link | Beside the viewer; in the heading |
| Player tab: character, stage, opponent, clear | Same |
| Player tab: games, win %, openings per kill, neutral wins, L-cancels, inputs, top characters and stages | The numbers above the list |
| Upload: event search, size limit, naming help, progress | Same; naming help is folded |
| Upload list: every column | Same; "by" for staff only |
| Review: match, swap, publish, hide, hide all, retry, log | Open a set for its own actions; the rest at the bottom |
| Review: counts, score against the site, weak port check, unreadable games | Pile headings, and "Have a look at these" |

## Left out, and why

- "Leave as typed" for a name: leaving it alone does the same.
- Pause and carry on: the server can't resume an upload yet (not part of this job).
- Time left while games are read: the log doesn't say when reading began.
- Sorting by clicking a column heading: the order is a menu.
