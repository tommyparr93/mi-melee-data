// Builds the journey page's fallback basemap (static/geo/*.json) from npm data
// packages. Run once, commit the output. See README.md in this folder.
//
//   node tools/journey-geo/build.mjs <node_modules dir> <output dir>
//
// Layers, drawn bottom to top by static/js/journey/map.js:
//   world-land.json     every country except the US (world-atlas, Natural Earth 1:50m),
//                       so the few overseas events still sit on land
//   lakes.json          large North American lakes (geo-maps earth-lakes-10km, OSM data)
//   us-states.json      US state polygons with name/abbr/label point (us-atlas 1:10m)
//   us-state-lines.json borders between states (one line per shared edge)
//   us-county-lines.json county borders inside each state (drawn only when zoomed in)
import { createRequire } from 'node:module';
import fs from 'node:fs';
import path from 'node:path';

const [modulesDir, outDir] = process.argv.slice(2);
if (!modulesDir || !outDir) {
    console.error('usage: node build.mjs <node_modules dir> <output dir>');
    process.exit(2);
}
const require = createRequire(path.resolve(modulesDir) + '/');
const topo = require('topojson-client');
const simp = require('topojson-simplify');
const d3 = require('d3-geo');
const readJson = (rel) => JSON.parse(fs.readFileSync(path.join(modulesDir, rel), 'utf8'));

// North America, roughly: lakes outside it are left out.
const BBOX = [-170, 5, -50, 72];

const FIPS = {
    '01': 'AL', '02': 'AK', '04': 'AZ', '05': 'AR', '06': 'CA', '08': 'CO', '09': 'CT', '10': 'DE',
    '11': 'DC', '12': 'FL', '13': 'GA', '15': 'HI', '16': 'ID', '17': 'IL', '18': 'IN', '19': 'IA',
    '20': 'KS', '21': 'KY', '22': 'LA', '23': 'ME', '24': 'MD', '25': 'MA', '26': 'MI', '27': 'MN',
    '28': 'MS', '29': 'MO', '30': 'MT', '31': 'NE', '32': 'NV', '33': 'NH', '34': 'NJ', '35': 'NM',
    '36': 'NY', '37': 'NC', '38': 'ND', '39': 'OH', '40': 'OK', '41': 'OR', '42': 'PA', '44': 'RI',
    '45': 'SC', '46': 'SD', '47': 'TN', '48': 'TX', '49': 'UT', '50': 'VT', '51': 'VA', '53': 'WA',
    '54': 'WV', '55': 'WI', '56': 'WY', '60': 'AS', '66': 'GU', '69': 'MP', '72': 'PR', '78': 'VI',
};

// Round coordinates and drop repeated points so the files stay small.
function roundGeometry(geom, digits) {
    const f = 10 ** digits;
    const r = (c) => [Math.round(c[0] * f) / f, Math.round(c[1] * f) / f];
    const line = (cs) => {
        const out = [];
        for (const c of cs) {
            const p = r(c);
            const last = out[out.length - 1];
            if (!last || last[0] !== p[0] || last[1] !== p[1]) out.push(p);
        }
        return out;
    };
    const ring = (cs) => { const l = line(cs); return l.length >= 4 ? l : null; };
    switch (geom.type) {
    case 'LineString': return { type: geom.type, coordinates: line(geom.coordinates) };
    case 'MultiLineString':
        return { type: geom.type, coordinates: geom.coordinates.map(line).filter((l) => l.length >= 2) };
    case 'Polygon': {
        const rings = geom.coordinates.map(ring).filter(Boolean);
        return rings.length ? { type: geom.type, coordinates: rings } : null;
    }
    case 'MultiPolygon': {
        const polys = geom.coordinates.map((p) => p.map(ring).filter(Boolean)).filter((p) => p.length);
        return polys.length ? { type: geom.type, coordinates: polys } : null;
    }
    default: return geom;
    }
}

function intersectsBbox(feature) {
    const [[x0, y0], [x1, y1]] = d3.geoBounds(feature);
    // geoBounds wraps for features that cross the antimeridian (x0 > x1); keep those.
    if (x0 > x1) return true;
    return !(x1 < BBOX[0] || x0 > BBOX[2] || y1 < BBOX[1] || y0 > BBOX[3]);
}

function simplified(topology, minWeight) {
    const pre = simp.presimplify(topology);
    return simp.simplify(pre, minWeight);
}

function fc(features) { return { type: 'FeatureCollection', features }; }

function write(name, data) {
    const file = path.join(outDir, name);
    fs.writeFileSync(file, JSON.stringify(data));
    console.log(name.padEnd(22), (fs.statSync(file).size / 1024).toFixed(1), 'KB');
}

fs.mkdirSync(outDir, { recursive: true });

// --- US states and borders (us-atlas, Census cartographic boundaries, clipped to shorelines)
const statesTopo = simplified(readJson('us-atlas/states-10m.json'), 0.0015);
const states = topo.feature(statesTopo, statesTopo.objects.states).features.map((f) => {
    const abbr = FIPS[f.id] || '';
    // label at the centroid; fall back to the bbox centre for oddly shaped states
    let [lx, ly] = d3.geoCentroid(f);
    if (!d3.geoContains(f, [lx, ly])) {
        const [[x0, y0], [x1, y1]] = d3.geoBounds(f);
        [lx, ly] = [(x0 + x1) / 2, (y0 + y1) / 2];
    }
    return {
        type: 'Feature',
        properties: { name: f.properties.name, abbr, lx: +lx.toFixed(2), ly: +ly.toFixed(2) },
        geometry: roundGeometry(f.geometry, 3),
    };
}).filter((f) => f.geometry);
write('us-states.json', fc(states));

const stateLines = topo.mesh(statesTopo, statesTopo.objects.states, (a, b) => a !== b);
write('us-state-lines.json', fc([{ type: 'Feature', properties: {}, geometry: roundGeometry(stateLines, 3) }]));

// --- County borders, interior to a state only (state borders are drawn separately)
const countiesTopo = simplified(readJson('us-atlas/counties-10m.json'), 0.005);
const countyLines = topo.mesh(countiesTopo, countiesTopo.objects.counties,
    (a, b) => a !== b && String(a.id).slice(0, 2) === String(b.id).slice(0, 2));
write('us-county-lines.json', fc([{ type: 'Feature', properties: {}, geometry: roundGeometry(countyLines, 3) }]));

// --- Other countries (Natural Earth 1:50m via world-atlas). The US is left out:
// the states layer above is more detailed and follows the Great Lakes shoreline.
const worldTopo = simplified(readJson('world-atlas/countries-50m.json'), 0.03);
const others = topo.feature(worldTopo, worldTopo.objects.countries).features
    .filter((f) => f.properties.name !== 'United States of America' && f.properties.name !== 'Antarctica')
    .map((f) => ({ type: 'Feature', properties: { name: f.properties.name }, geometry: roundGeometry(f.geometry, 2) }))
    .filter((f) => f.geometry);
write('world-land.json', fc(others));

// --- Lakes (OpenStreetMap via geo-maps). Natural Earth country shapes include the
// Great Lakes as land, so these are drawn on top to put the water back.
const lakesRaw = readJson('@geo-maps/earth-lakes-10km/map.geo.json');
const lakeGeoms = (lakesRaw.geometries || lakesRaw.features.map((f) => f.geometry));
const lakes = [];
for (const g of lakeGeoms) {
    const polys = g.type === 'Polygon' ? [g.coordinates] : g.coordinates;
    for (const p of polys) {
        const feature = { type: 'Feature', properties: {}, geometry: { type: 'Polygon', coordinates: p } };
        // keep lakes in the box that are big enough to see at state zoom (~>250 km^2)
        if (!intersectsBbox(feature)) continue;
        if (d3.geoArea(feature) * 6371 * 6371 < 250) continue;
        const geometry = roundGeometry(feature.geometry, 2);
        if (geometry) lakes.push({ type: 'Feature', properties: {}, geometry });
    }
}
write('lakes.json', fc(lakes));
