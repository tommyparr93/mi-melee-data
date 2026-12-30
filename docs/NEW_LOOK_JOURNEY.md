# New look: Journey (`/journey/`)

Job: `NEW_LOOK_PARTS.md`, "Journey". Mockup: `design/blend/journey-list.html`.

## Next step
Done. Nothing left to build; `python manage.py test main.tests_new_journey --settings=melee.test_settings` covers it.

## Checklist
- [x] server: page, `/journey/trips/` (JSON), `/journey/players/` (search box), switches
- [x] page and css, wide and phone
- [x] js: map, play bar, log, towns, big moments, event card, home zip, map options
- [x] works without the street map
- [x] tests, `check_pages.py`, every control clicked at 1440 and 390, compared with the mockup

## Decisions
- One layout, Tom's. The engine in `static/js/journey/` is imported, never edited: `JourneyMap` and
  `JourneyController` do the map and playback; `static/site/journey.js` draws everything around them.
- `journey_v2` off means the street map is not wanted: the old page shows, as the switch says.
- `?layout=cinematic` (or that default in the switches) opens the map at full size. `timeline` and `split` open the normal page.
- Own JSON address, because the old one counts DQs as losses. Events where someone only had DQs are left off: they did not play there.
- The whole history is sent once; `?year=` and the year menu narrow it in the browser.
- The mockup's "Since" and "Most often" lines gave way to the old page's numbers (events won, highest rank, opponents); the towns table shows where someone went most.
- The map opens as a 3D globe (Tom, 2026-12-29). Turning either off is remembered in that browser.
- Every player page has a "Journey map" button.
- The old heat layer is left out: the size of the dots says the same.
