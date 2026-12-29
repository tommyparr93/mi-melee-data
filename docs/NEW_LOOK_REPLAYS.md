# New look: Replays

Rules and the job: `NEW_LOOK_PARTS.md`. Mockups: `replays.html`, `watch.html`, `upload.html`.

## Checklist

- [ ] Take-over bug in `main/replays/ingest.py`, with tests
- [ ] Browse (`/replays/`) with the side panel
- [ ] Watch (`/replays/set/<id>/`, `/replays/rs/<id>/`)
- [ ] Piece for the player page's Replays tab
- [ ] Upload form with percent, time left, "keep this tab open"
- [ ] Upload list
- [ ] Upload progress and review: match, link names, swap, publish, unpublish, retry
- [ ] Tests, page checker at seven widths, every control clicked at 1440 and 390

## Exact next step

Fix `ingest.py`, then the browse page.

## Decisions

- New views are in `main/views_replays_new.py`; old views stay as they are and are reused for data, files and permission checks.
- The viewer (iframe, `/replays/viewer/`, files, downloads, daily limits) is not changed.

## Old controls and where they went

To fill in per page.

## Left out, and why

Nothing yet.
