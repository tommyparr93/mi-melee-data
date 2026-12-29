# New look: Rankings part

Pages: `/pr_season/<id>`, `/pr-eligible-players/`, `/pr-table/`, and the 404, 403, failed form check and 500 pages.

## Checklist

- [ ] Season page: small text gone, graphic grows on the same page
- [ ] Nominations: new name everywhere, small text gone, staff Edit link back
- [ ] Grid: score opens the sets, top names are links, both name rows stay in view
- [ ] Error pages, following the look switch
- [ ] `main/tests_new_rankings.py`, then the whole suite once
- [ ] `check_pages.py` clean at seven widths, every control clicked at 1440 and 390

## Next step

Build in the order of the checklist.

## Decisions

- The sets behind a score are at `/pr-table/?p1=<id>&p2=<id>`, the same address as the grid. No new URL.
- The error pages live in `main/views_errors.py`. Only browsers opening a page (Accept: text/html) get them. Pictures,
  scripts and HTMX requests keep Django's short answer.
