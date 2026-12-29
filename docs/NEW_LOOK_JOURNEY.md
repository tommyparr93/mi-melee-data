# New look: Journey (`/journey/`)

Job: `NEW_LOOK_PARTS.md`, "Journey". Mockup: `design/blend/journey-list.html`.

## Next step
All pieces exist and load. Compare with the mockup at 1440, 1920, 390; then tests in `main/tests_new_journey.py`, `check_pages.py`, click every control.

## Checklist
- [x] server: page, `/journey/trips/` (JSON), `/journey/players/` (search box), switches
- [ ] page and css, wide and phone
- [ ] js: map, play bar, log, towns, big moments, event card, home zip, map options
- [ ] works without the street map
- [ ] tests, `check_pages.py`, every control clicked at 1440 and 390, compared with the mockup

## Decisions
- One layout, Tom's. The engine in `static/js/journey/` is imported, never edited: `JourneyMap` and
  `JourneyController` do the map and playback; `static/site/journey.js` draws everything around them.
- `journey_v2` off means the street map is not wanted: the old page shows, as the switch says.
- `?layout=cinematic` (or that default in the switches) opens the map at full size. `timeline` and `split` open the normal page.
- Own JSON address, because the old one counts DQs as losses. Events where someone only had DQs are left off: they did not play there.
- The whole history is sent once; `?year=` and the year menu narrow it in the browser.
