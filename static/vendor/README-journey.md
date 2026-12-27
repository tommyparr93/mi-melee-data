# Journey v2: vendored libraries and map files

The journey page (`/journey/` with the `journey_v2` switch on) runs on these
files. Everything is served from our own server; no CDN or tile service.

## Libraries in `static/vendor/`

Installed with npm in a scratch folder outside the repo; only the dist files and
licences were copied in.

| Folder | Package | Version | Files | Size (gzip) | Licence |
| --- | --- | --- | --- | --- | --- |
| `maplibre-gl-6.22.0/` | `maplibre-gl` | 6.22.0 | `maplibre-gl.js`, `maplibre-gl-worker.js`, `maplibre-gl.css` | 1.13 MB (305 KB), 525 KB (150 KB), 71 KB (10 KB) | BSD-3-Clause, `LICENSE.txt` |
| `pmtiles-4.5.0/` | `pmtiles` | 4.5.0 | `pmtiles.js` (IIFE, global `pmtiles`) | 20 KB (8 KB) | BSD-3-Clause, `LICENSE` |
| `protomaps-basemaps-5.7.2/` | `@protomaps/basemaps` | 5.7.2 | `basemaps.js` (IIFE, global `basemaps` with `layers()` and `namedFlavor()`) | 39 KB (7 KB) | BSD-3-Clause, `LICENSE` |
| `chart/` (already here) | `chart.js` | 4.4.0 | `chart-4.4.0.umd.min.js` | | MIT |

Notes:
- **MapLibre 6 ships only ES modules** (`dist/maplibre-gl.mjs` and a module
  worker); there is no UMD build any more. The two `.mjs` files were renamed to
  `.js` so every web server sends them as JavaScript, and the page calls
  `setWorkerUrl()` with the worker's static URL. `//# sourceMappingURL` lines were
  removed because the maps aren't vendored.
- `pmtiles` and `@protomaps/basemaps` don't ship a LICENSE file in the npm
  package; the `LICENSE` here is the standard BSD-3-Clause text for the licence
  their `package.json` declares.
- No `chartjs-adapter-date-fns`: the Elo chart uses a linear x axis (event
  number) and formats dates itself.

To upgrade: `npm install maplibre-gl@X pmtiles@Y @protomaps/basemaps@Z` in a
scratch folder, copy the same files into new versioned folders, and update the
paths in `main/views_journey.py` (`vendor`) and `main/templates/main/journey/_page.html`.

## Fallback basemap in `static/geo/`

Used when no `.pmtiles` file is configured, and for journeys with events outside
the `.pmtiles` bounds (a few events are in Europe, Mexico and Japan). Built once by
`tools/journey-geo/build.mjs` (see the README there):

| File | Source | Size (gzip) |
| --- | --- | --- |
| `us-states.json` | us-atlas 3.0.1 (US Census cartographic boundaries), simplified | 148 KB (45 KB) |
| `us-state-lines.json` | us-atlas, shared state borders | 26 KB (9 KB) |
| `us-county-lines.json` | us-atlas, county borders; loaded only when zoomed in | 258 KB (79 KB) |
| `world-land.json` | world-atlas 2.0.2 (Natural Earth 1:50m), every country except the US | 245 KB (81 KB) |
| `lakes.json` | @geo-maps/earth-lakes-10km 0.6.0 (© OpenStreetMap contributors, ODbL) | 45 KB (9 KB) |

No fonts exist in this mode, so venue counts and state abbreviations are HTML
markers rather than map text.

## Self-hosted map files (`MAP_FILES_ROOT`, served at `MAP_FILES_URL`)

Settings (`melee/settings.py`, from the environment):

- `MAP_FILES_ROOT`: folder on disk, default `media/maps` (git-ignored).
- `MAP_FILES_URL`: URL prefix, default `/maps/`.
- `MAP_PMTILES_FILE`: the basemap's file name inside that folder, e.g. `us.pmtiles`.
  Blank, or a name that doesn't exist, means the fallback basemap.

Layout of the folder:

```
media/maps/
  us.pmtiles                        # Protomaps basemap (v4 schema), any extract
  fonts/Noto Sans Regular/0-255.pbf # glyphs: fonts/<fontstack>/<range>.pbf
  fonts/Noto Sans Medium/...
  fonts/Noto Sans Italic/...
  sprites/v4/light.json, light.png, light@2x.json, light@2x.png, dark.json, ...
```

- **Basemap.** A `.pmtiles` extract of the Protomaps daily build, e.g.
  `pmtiles extract https://build.protomaps.com/<date>.pmtiles us.pmtiles --bbox=-125,24,-66,50 --maxzoom=10`.
  The page reads its bounds and max zoom from the file header, limits panning to
  those bounds plus a margin and overzooms at most 3 levels past the last tile zoom.
  It may be a symlink; the file can live anywhere on disk.
- **Fonts.** The `fonts/` folder from github.com/protomaps/basemaps-assets. Until
  that is downloaded, `tools/journey-geo/make_glyphs.py` renders equivalent glyph
  files from the Noto Sans fonts on the machine (Latin, Greek, Cyrillic and
  punctuation). Other scripts fall back to MapLibre drawing them in the browser.
  Without a `fonts/` folder at all, the map has no basemap labels.
- **Sprites.** The `sprites/v4/` folder from basemaps-assets. Without it the page
  keeps the text of icon layers (city names) and drops the icons (POI symbols,
  town dots).

### Serving in production (nginx)

The Django view behind `MAP_FILES_URL` only answers when `DEBUG` is on. In
production nginx serves the folder directly. nginx answers `Range` requests for
plain files itself with `206 Partial Content`, which PMTiles needs:

```nginx
location /maps/ {
    alias /path/to/melee/media/maps/;        # = MAP_FILES_ROOT, trailing slash required
    default_type application/octet-stream;
    types {
        application/x-protobuf pbf;
        application/json       json;
        image/png              png;
    }
    gzip off;                                # ranges must be byte offsets of the file as stored
    add_header Accept-Ranges bytes;
    add_header Cache-Control "public, max-age=604800";
    disable_symlinks off;                    # us.pmtiles may be a symlink
}
```

Check it with `curl -sI -H 'Range: bytes=0-126' https://<host>/maps/us.pmtiles`
(expect `206` and `Content-Range: bytes 0-126/<size>`).
