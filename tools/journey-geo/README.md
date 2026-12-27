# Journey map data tools

Two one-off generators for the journey page's map. Neither runs on the server.

## `build.mjs`: the fallback basemap (`static/geo/*.json`, committed)

US states, state borders, county borders, world land and North American lakes
as small GeoJSON files, so the journey map works with no map downloads at all.

```bash
mkdir /tmp/journey-geo && cd /tmp/journey-geo
npm init -y
npm install us-atlas@3.0.1 world-atlas@2.0.2 topojson-client@3.1.0 \
    topojson-simplify@3.0.3 d3-geo@3.1.2 @geo-maps/earth-lakes-10km@0.6.0
node <repo>/tools/journey-geo/build.mjs node_modules <repo>/static/geo
```

Simplification weights and rounding are at the top of each section in the
script; the output is about 720 KB (220 KB gzipped), with the county lines
(80 KB gzipped) only fetched when the map is zoomed in.

Data: us-atlas (US Census Bureau), world-atlas (Natural Earth, public domain),
lakes from geo-maps (© OpenStreetMap contributors, ODbL; credited on the map).

## `make_glyphs.py`: map fonts (`media/maps/fonts/`, not committed)

The Protomaps style draws labels with glyph files named after the fonts
"Noto Sans Regular", "Noto Sans Medium" and "Noto Sans Italic". The official ones
are in github.com/protomaps/basemaps-assets (`fonts/`). This script renders
equivalent files from locally installed Noto Sans fonts, using the same SDF
code MapLibre uses (@mapbox/tiny-sdf) in headless Chromium:

```bash
cd /tmp/journey-geo && npm install @mapbox/tiny-sdf@2.3.0
python3 <repo>/tools/journey-geo/make_glyphs.py \
    --tiny-sdf /tmp/journey-geo/node_modules/@mapbox/tiny-sdf/index.js \
    --regular "/usr/local/share/google-fonts/NotoSans[wdth,wght].ttf" \
    --italic "/usr/local/share/google-fonts/NotoSans-Italic[wdth,wght].ttf" \
    --out <repo>/media/maps/fonts
```

Needs `playwright` (with Chromium) and `fontTools` for that python3. It writes
about 60 files (3.6 MB) covering code points up to U+2FFF. Replace the folder
with the basemaps-assets one when it is available.
