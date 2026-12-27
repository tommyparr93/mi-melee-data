// Journey map: MapLibre GL with either the self-hosted Protomaps basemap or the
// built-in fallback (US states, counties, lakes and world land from static/geo/).
//
// Everything the journey draws is a GeoJSON source plus data-driven layers, and
// all per-event changes go through feature-state (no setData while playing):
//   j-legs     one feature per leg (great-circle arc). Two layers: every leg, faint,
//              width by how often that trip was made; and travelled legs (feature
//              state `done`) coloured by the Elo change at the event they lead to.
//              Hovering a venue sets `hl` on every trip to or from it.
//   j-active   the leg in progress: loaded once per leg, then a comet (line-gradient
//              on line-progress, plus a blurred glow) is revealed frame by frame.
//   j-venues   one disc per venue, flat on the ground: size = events, colour = W/L
//              balance, gold ring = won an event there; plus a heatmap at low zoom.
//   j-columns  the same venues as 3D columns (fill-extrusion), height = events.
// The player marker and home pin are HTML markers (CSS pulse, no re-render cost).
import { LOCAL_ZOOM, escapeHtml, fmtDate, mercatorProgress, pointAlong, placeOf } from './core.js';

let ml = null;                 // the maplibre-gl module, loaded once
let pmtilesProtocol = null;
const headerCache = new Map();  // pmtiles url -> header (bounds, zooms)

const COLORS = {
    light: { route: '#0d6efd', faint: '#64748b', win: '#198754', loss: '#dc3545', even: '#6c757d', stroke: '#1f2937', gold: '#d99a00', current: '#0d6efd' },
    dark: { route: '#60a5fa', faint: '#94a3b8', win: '#22c55e', loss: '#f43f5e', even: '#94a3b8', stroke: '#0b1220', gold: '#fbbf24', current: '#93c5fd' },
};
const FALLBACK_THEME = {
    light: { water: '#cfe3f3', land: '#eceae4', us: '#fbfaf7', county: '#d9d5cc', state: '#9aa3ae', label: '#64748b' },
    dark: { water: '#0d1b2a', land: '#1b2533', us: '#223044', county: '#2c3a4f', state: '#52637a', label: '#94a3b8' },
};

export async function loadMapLibre(vendor) {
    if (ml) return ml;
    ml = await import(vendor.maplibre);
    // The vendored files are renamed .mjs -> .js (servers know .js), so point
    // MapLibre at its module worker explicitly.
    ml.setWorkerUrl(new URL(vendor.maplibre_worker, location.href).href);
    if (window.pmtiles && !pmtilesProtocol) {
        pmtilesProtocol = new window.pmtiles.Protocol();
        ml.addProtocol('pmtiles', pmtilesProtocol.tile);
    }
    return ml;
}

// Bounds and zoom range of the .pmtiles basemap, read from its header (one Range request).
export async function pmtilesHeader(url) {
    const abs = new URL(url, location.href).href;
    if (headerCache.has(abs)) return headerCache.get(abs);
    const archive = new window.pmtiles.PMTiles(abs);
    pmtilesProtocol.add(archive);
    const h = await archive.getHeader();
    const header = { abs, minLon: h.minLon, minLat: h.minLat, maxLon: h.maxLon, maxLat: h.maxLat, maxZoom: h.maxZoom };
    headerCache.set(abs, header);
    return header;
}

function protomapsStyle(cfg, header, theme) {
    const flavor = window.basemaps.namedFlavor(theme);
    let layers = window.basemaps.layers('protomaps', flavor, { lang: 'en' });
    // Without the basemaps-assets sprites: keep the text of icon+text layers (city
    // labels, for example) but strip their icons, and drop icon-only or pattern layers.
    if (!cfg.sprite) {
        layers = layers.filter((l) => !(l.paint && l.paint['fill-pattern'])).map((l) => {
            if (l.type !== 'symbol' || !l.layout || !l.layout['icon-image']) return l;
            if (!l.layout['text-field']) return null;
            const strip = (o) => Object.fromEntries(Object.entries(o || {}).filter(([k]) => !k.startsWith('icon-')));
            return { ...l, layout: strip(l.layout), paint: strip(l.paint) };
        }).filter(Boolean);
    }
    // Without glyphs, drop text entirely (MapLibre can't draw it).
    if (!cfg.glyphs) layers = layers.filter((l) => l.type !== 'symbol');
    const style = {
        version: 8,
        sources: {
            protomaps: {
                type: 'vector', url: 'pmtiles://' + header.abs, maxzoom: header.maxZoom,
                attribution: '<a href="https://protomaps.com">Protomaps</a> © <a href="https://openstreetmap.org/copyright">OpenStreetMap</a>',
            },
        },
        layers,
    };
    if (cfg.glyphs) style.glyphs = new URL(cfg.glyphs, location.href).href.replace(/%7B/g, '{').replace(/%7D/g, '}');
    if (cfg.sprite) style.sprite = new URL(cfg.sprite + theme, location.href).href;
    return style;
}

function fallbackStyle(cfg, theme) {
    const c = FALLBACK_THEME[theme];
    const geo = (f) => new URL(cfg.geo_url + f, location.href).href;
    return {
        version: 8,
        sources: {
            world: { type: 'geojson', data: geo('world-land.json'), attribution: 'Natural Earth, US Census (us-atlas), © OpenStreetMap contributors (lakes)' },
            lakes: { type: 'geojson', data: geo('lakes.json') },
            states: { type: 'geojson', data: geo('us-states.json') },
            statelines: { type: 'geojson', data: geo('us-state-lines.json') },
        },
        layers: [
            { id: 'bg', type: 'background', paint: { 'background-color': c.water } },
            { id: 'world', type: 'fill', source: 'world', paint: { 'fill-color': c.land } },
            { id: 'lakes', type: 'fill', source: 'lakes', paint: { 'fill-color': c.water } },
            { id: 'states', type: 'fill', source: 'states', paint: { 'fill-color': c.us } },
            { id: 'states-edge', type: 'line', source: 'states', paint: { 'line-color': c.state, 'line-width': 0.6, 'line-opacity': 0.7 } },
            { id: 'statelines', type: 'line', source: 'statelines', paint: { 'line-color': c.state, 'line-width': ['interpolate', ['linear'], ['zoom'], 3, 0.8, 8, 1.6] } },
        ],
    };
}

// Colour ramp for travelled legs: the Elo change at the event the leg arrives at.
const DELTA_RAMP = (c) => ['interpolate', ['linear'], ['coalesce', ['get', 'delta'], 0],
    -40, c.loss, -4, c.route, 4, c.route, 40, c.win];
const RGB = { light: [13, 110, 253], dark: [96, 165, 250] };

// A ground-level disc as a polygon (for the 3D venue columns).
function disc(lng, lat, meters, steps = 28) {
    const ring = [];
    const dLat = meters / 111320;
    const dLng = meters / (111320 * Math.cos(lat * Math.PI / 180));
    for (let k = 0; k <= steps; k++) {
        const a = (k / steps) * Math.PI * 2;
        ring.push([lng + Math.cos(a) * dLng, lat + Math.sin(a) * dLat]);
    }
    return [ring];
}

const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x));

// Tournament pictures on the map: a rounded square with a white border, drawn at
// 2x (THUMB px, shown at THUMB/2 CSS px times icon-size).
const THUMB = 96;
function roundedThumb(img) {
    const c = document.createElement('canvas');
    c.width = c.height = THUMB;
    const ctx = c.getContext('2d');
    const r = 18;
    const path = (inset) => {
        const a = inset;
        const b = THUMB - inset;
        ctx.beginPath();
        ctx.moveTo(a + r, a);
        ctx.arcTo(b, a, b, b, r);
        ctx.arcTo(b, b, a, b, r);
        ctx.arcTo(a, b, a, a, r);
        ctx.arcTo(a, a, b, a, r);
        ctx.closePath();
    };
    path(2);
    ctx.fillStyle = '#ffffff';
    ctx.fill();
    ctx.save();
    path(7);
    ctx.clip();
    const s = Math.min(img.naturalWidth, img.naturalHeight) || 1;
    ctx.drawImage(img, (img.naturalWidth - s) / 2, (img.naturalHeight - s) / 2, s, s, 7, 7, THUMB - 14, THUMB - 14);
    ctx.restore();
    path(2);
    ctx.lineWidth = 2;
    ctx.strokeStyle = 'rgba(15,23,42,0.35)';
    ctx.stroke();
    return ctx.getImageData(0, 0, THUMB, THUMB);
}
const easeInOutSine = (t) => -(Math.cos(Math.PI * t) - 1) / 2;

// Calm camera (see the Camera section below). Tweak these to taste.
const CALM_PITCH = 30;           // degrees, the whole journey (0 when 3D is off)
const CALM_DEFAULT_ZOOM = 7;     // cruise zoom when there's no home region
const CALM_MIN_ZOOM = 5.5;       // the cruise zoom frames the home region, clamped to these
const CALM_MAX_ZOOM = 8;
const CALM_COMFORT = 0.6;        // no pan while the destination is inside the middle 60% of the view
const CALM_MS_PER_PX = 2.4;      // pan duration per on-screen pixel (constant ground speed)
const CAMERA_DEBOUNCE_MS = 220;  // jumps wait this long for the next one before moving

// Both camera modes keep a standard north-up map; cinematic adds tilt, flights
// and a slow push-in at each event, but never rotates the map.
const PUSH_IN_ZOOM = 0.3;        // cinematic: zoom gained while lingering at an event
const PUSH_IN_PER_SEC = 0.06;

export class JourneyMap {
    constructor(container, cfg, { onVenueClick, onVenueHover } = {}) {
        this.container = container;
        this.cfg = cfg;
        this.onVenueClick = onVenueClick;
        this.onVenueHover = onVenueHover;
        this.theme = 'light';
        this.mode = null;               // 'protomaps' | 'fallback'
        this.globe = false;
        this.threeD = true;             // pitch + venue columns
        this.map = null;
        this.header = null;
        this.data = { legs: null, venues: null, columns: null };
        this.htmlMarkers = [];          // venue count labels + state labels (fallback / no glyphs)
        this.currentVenue = null;
        this.hoverVenue = null;
        this.doneUpTo = 0;              // legs 1..doneUpTo are drawn as travelled
        this.legsByVenue = new Map();   // venue key -> [leg ids], for hover highlighting
        this.leg = null;
        this.playerMarker = null;
        this.homeMarker = null;
        this.popup = null;
        this._camToken = 0;
        this._focusTimer = null;
        this.cameraMode = 'calm';       // 'calm' | 'cinematic'
        this.region = null;
        this.cruiseZoom = CALM_DEFAULT_ZOOM;
        this.images = new Map();        // image id -> rendered ImageData (kept across restyles)
        this._imageLoads = new Map();   // image id -> pending download
        this.currentImage = null;
        this._reduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    }

    get hasGlyphs() { return this.mode === 'protomaps' && !!this.cfg.map.glyphs; }

    // Pick the basemap for a set of events: Protomaps when they all sit inside the
    // .pmtiles bounds, otherwise the fallback (which covers the whole world).
    async chooseMode(points) {
        const m = this.cfg.map;
        if (m.mode !== 'protomaps') return 'fallback';
        await loadMapLibre(this.cfg.vendor);
        try {
            this.header = await pmtilesHeader(m.pmtiles_url);
        } catch (e) {
            console.warn('PMTiles basemap unavailable, using the fallback map', e);
            return 'fallback';
        }
        const h = this.header;
        const inside = points.every((p) => p.lng >= h.minLon - 1 && p.lng <= h.maxLon + 1 && p.lat >= h.minLat - 1 && p.lat <= h.maxLat + 1);
        return inside ? 'protomaps' : 'fallback';
    }

    _style() {
        return this.mode === 'protomaps' ? protomapsStyle(this.cfg.map, this.header, this.theme) : fallbackStyle(this.cfg.map, this.theme);
    }

    _limits() {
        if (this.mode === 'protomaps' && !this.globe) {
            const h = this.header;
            // Tiles stop at the archive's max zoom; overzoom a little for city views.
            return { maxBounds: [[h.minLon - 8, h.minLat - 5], [h.maxLon + 8, h.maxLat + 5]], maxZoom: Math.min(13, h.maxZoom + 3) };
        }
        return { maxBounds: null, maxZoom: 12 };
    }

    async ensure(mode, theme) {
        this.theme = theme;
        if (this.map && this.mode === mode) return;
        this.mode = mode;
        const maplibre = await loadMapLibre(this.cfg.vendor);
        if (!this.map) {
            const lim = this._limits();
            this.map = new maplibre.Map({
                container: this.container,
                style: this._style(),
                center: [-84.5, 43.5], zoom: 5,
                maxZoom: lim.maxZoom, maxBounds: lim.maxBounds || undefined,
                minZoom: 1, maxPitch: 70,
                keyboard: false,                 // arrow keys step through events instead
                attributionControl: false,
                fadeDuration: 150,
                canvasContextAttributes: { antialias: true },
            });
            this.map.addControl(new maplibre.NavigationControl({ showCompass: true, visualizePitch: true }), 'top-left');
            this.map.addControl(new maplibre.AttributionControl({ compact: true }), 'bottom-left');
            this.map.on('style.load', () => this._onStyleLoad());
            this.map.setMissingStyleImageResolver((id) => this._resolveImage(id));
            this.map.on('zoom', () => this._onZoom());
            // A drag or wheel by the user cancels the scripted camera (orbit, flights).
            this.map.on('movestart', (e) => { if (e.originalEvent) this._camToken++; });
            await new Promise((resolve) => this.map.once('load', resolve));
        } else {
            await this._restyle();
        }
    }

    async setTheme(theme) {
        if (theme === this.theme || !this.map) { this.theme = theme; return; }
        this.theme = theme;
        await this._restyle();
    }

    async _restyle() {
        const lim = this._limits();
        this.map.setMaxBounds(lim.maxBounds);
        this.map.setMaxZoom(lim.maxZoom);
        await new Promise((resolve) => {
            this.map.once('style.load', resolve);
            this.map.setStyle(this._style(), { diff: false });
        });
    }

    setGlobe(on) {
        this.globe = !!on;
        if (!this.map) return;
        const lim = this._limits();
        this.map.setMaxBounds(lim.maxBounds);
        this.map.setProjection({ type: this.globe ? 'globe' : 'mercator' });
    }

    set3D(on) {
        this.threeD = !!on;
        if (!this.map) return;
        const vis = this.threeD ? 'visible' : 'none';
        if (this.map.getLayer('j-columns')) this.map.setLayoutProperty('j-columns', 'visibility', vis);
        this._camToken++;
        this.map.easeTo({ pitch: this._pitch(this.calm ? CALM_PITCH : 45), bearing: 0, duration: this._dur(700) });
    }

    // --- Layers (re-added after every style change) ------------------------------

    _onStyleLoad() {
        const map = this.map;
        if (this.globe) map.setProjection({ type: 'globe' });
        const c = COLORS[this.theme];
        const empty = { type: 'FeatureCollection', features: [] };
        map.addSource('j-legs', { type: 'geojson', data: this.data.legs || empty });
        map.addSource('j-active', { type: 'geojson', data: this.leg ? this.leg.feature : empty, lineMetrics: true });
        map.addSource('j-venues', { type: 'geojson', data: this.data.venues || empty, promoteId: 'key' });
        map.addSource('j-columns', { type: 'geojson', data: this.data.columns || empty, promoteId: 'key' });
        const fs = (k) => ['boolean', ['feature-state', k], false];

        // "Where they play": a soft heat layer that fades out as you zoom in.
        map.addLayer({ id: 'j-heat', type: 'heatmap', source: 'j-venues', maxzoom: 8,
            paint: {
                'heatmap-weight': ['interpolate', ['linear'], ['get', 'count'], 1, 0.25, 30, 1],
                'heatmap-radius': ['interpolate', ['linear'], ['zoom'], 2, 14, 7, 40],
                'heatmap-intensity': ['interpolate', ['linear'], ['zoom'], 2, 0.6, 7, 1.2],
                'heatmap-opacity': ['interpolate', ['linear'], ['zoom'], 3, 0.55, 7.5, 0],
                'heatmap-color': ['interpolate', ['linear'], ['heatmap-density'],
                    0, 'rgba(37,99,235,0)', 0.25, 'rgba(96,165,250,0.35)', 0.6, 'rgba(245,158,11,0.5)', 1, 'rgba(239,68,68,0.6)'],
            } });

        // Every leg, faint; width grows with how often that trip was made.
        map.addLayer({ id: 'j-legs-all', type: 'line', source: 'j-legs', layout: { 'line-cap': 'round' },
            paint: {
                'line-color': ['case', fs('hl'), c.gold, c.faint],
                'line-width': ['interpolate', ['linear'], ['get', 'freq'], 1, 1.2, 6, 3, 20, 5],
                'line-opacity': ['case', fs('hl'), 0.95, 0.35],
                'line-dasharray': [2, 2.5],
            } });
        // Travelled legs, coloured by the Elo change at the event they lead to.
        map.addLayer({ id: 'j-legs-done', type: 'line', source: 'j-legs', layout: { 'line-cap': 'round', 'line-join': 'round' },
            paint: {
                'line-color': ['case', ['get', 'toHome'], c.faint, DELTA_RAMP(c)],
                'line-width': ['interpolate', ['linear'], ['zoom'], 3, ['case', fs('hl'), 4.5, 2.2], 10, ['case', fs('hl'), 6.5, 4]],
                'line-opacity': ['case', fs('done'), 0.85, 0],
            } });
        // The leg in progress: a comet (glow + gradient) revealed by line-progress.
        map.addLayer({ id: 'j-active-glow', type: 'line', source: 'j-active', layout: { 'line-cap': 'round' },
            paint: { 'line-width': 12, 'line-blur': 8, 'line-gradient': this._glow(this.leg ? this.leg.t : 0) } });
        map.addLayer({ id: 'j-active', type: 'line', source: 'j-active', layout: { 'line-cap': 'round', 'line-join': 'round' },
            paint: { 'line-width': 4.5, 'line-gradient': this._gradient(this.leg ? this.leg.t : 0) } });

        // Venue discs lie flat on the ground when the map is pitched.
        const base = ['interpolate', ['linear'], ['zoom'], 3, ['*', ['get', 'r'], 0.5], 8, ['get', 'r'], 12, ['*', ['get', 'r'], 1.3]];
        map.addLayer({ id: 'j-venue-dots', type: 'circle', source: 'j-venues',
            paint: {
                'circle-pitch-alignment': 'map',
                'circle-radius': base,
                'circle-color': ['match', ['get', 'wl'], 'w', c.win, 'l', c.loss, c.even],
                'circle-opacity': ['case', fs('current'), 0.95, fs('hover'), 0.95, 0.82],
                'circle-stroke-color': ['case', fs('current'), c.current, fs('hover'), c.gold, ['get', 'won'], c.gold, c.stroke],
                'circle-stroke-width': ['case', fs('current'), 4, fs('hover'), 4, ['get', 'won'], 3, 1.5],
            } });
        // 3D columns: height = events attended there. They grow in as you zoom into a region.
        map.addLayer({ id: 'j-columns', type: 'fill-extrusion', source: 'j-columns', minzoom: 6,
            layout: { visibility: this.threeD ? 'visible' : 'none' },
            paint: {
                'fill-extrusion-color': ['case', fs('current'), c.current, fs('hover'), c.gold,
                    ['match', ['get', 'wl'], 'w', c.win, 'l', c.loss, c.even]],
                'fill-extrusion-height': ['interpolate', ['linear'], ['zoom'], 6, 0, 8, ['get', 'h']],
                'fill-extrusion-base': 0,
                'fill-extrusion-opacity': ['interpolate', ['linear'], ['zoom'], 6, 0, 7.5, 0.88],
                'fill-extrusion-vertical-gradient': true,
            } });
        if (this.hasGlyphs) {
            map.addLayer({ id: 'j-venue-count', type: 'symbol', source: 'j-venues', filter: ['>', ['get', 'count'], 1],
                layout: { 'text-field': ['to-string', ['get', 'count']], 'text-font': ['Noto Sans Medium'], 'text-size': 11,
                    'text-allow-overlap': true, 'text-ignore-placement': true },
                paint: { 'text-color': '#ffffff', 'text-halo-color': 'rgba(0,0,0,0.45)', 'text-halo-width': 1 } });
        }
        // Tournament pictures under the pins. Other venues: their latest event's
        // picture, only from regional zoom, with collision (bigger venues win).
        // The event you're at / heading to: larger, always placed.
        map.addSource('j-current', { type: 'geojson', data: this.currentImage || empty });
        map.addLayer({ id: 'j-venue-img', type: 'symbol', source: 'j-venues', minzoom: 6.5,
            filter: ['all', ['has', 'img'], ['!=', ['get', 'key'], this.currentVenue || '']],
            layout: {
                'icon-image': ['concat', 'timg:', ['get', 'img']],
                'icon-size': ['interpolate', ['linear'], ['zoom'], 6.5, 0.42, 10, 0.6],
                'icon-anchor': 'top', 'icon-offset': ['get', 'ioff'],
                'icon-padding': 4, 'symbol-sort-key': ['-', 0, ['get', 'count']],
            } });
        map.addLayer({ id: 'j-current-img', type: 'symbol', source: 'j-current', minzoom: 3.5,
            layout: {
                'icon-image': ['concat', 'timg:', ['get', 'img']],
                'icon-size': ['interpolate', ['linear'], ['zoom'], 3.5, 0.6, 8, 0.9],
                'icon-anchor': 'top', 'icon-offset': ['get', 'ioff'],
                'icon-allow-overlap': true, 'icon-ignore-placement': true,
            } });
        this._countiesAdded = false;
        this._onZoom();
        this._syncHtmlLabels();
        this._bindVenueEvents();
        // Feature state lives with the source, so re-apply it after a restyle.
        const upTo = this.doneUpTo;
        this.doneUpTo = 0;
        this.setDone(upTo);
        const cur = this.currentVenue;
        this.currentVenue = null;
        this.setCurrentVenue(cur);
    }

    _onZoom() {
        if (!this.map) return;
        const z = this.map.getZoom();
        this.container.classList.toggle('jv-z-states', z >= 3.2 && z < 7.5);
        // County borders (fallback only) are 250 KB, so they load the first time you zoom in.
        if (this.mode === 'fallback' && !this._countiesAdded && z >= 5.5 && this.map.getSource('statelines')) {
            this._countiesAdded = true;
            const c = FALLBACK_THEME[this.theme];
            this.map.addSource('counties', { type: 'geojson', data: new URL(this.cfg.map.geo_url + 'us-county-lines.json', location.href).href });
            this.map.addLayer({ id: 'counties', type: 'line', source: 'counties', minzoom: 5.5,
                paint: { 'line-color': c.county, 'line-width': 0.7 } }, 'statelines');
        }
    }

    _bindVenueEvents() {
        if (this._venueBound) return;
        this._venueBound = true;
        const map = this.map;
        for (const layer of ['j-venue-dots', 'j-columns']) {
            map.on('click', layer, (e) => {
                const f = e.features && e.features[0];
                if (f && this.onVenueClick) this.onVenueClick(f.properties.key);
            });
            map.on('mousemove', layer, (e) => {
                const f = e.features && e.features[0];
                if (!f) return;
                map.getCanvas().style.cursor = 'pointer';
                this.setHover(f.properties.key, true);
                this._popup(f.properties.key);
            });
            map.on('mouseleave', layer, () => {
                map.getCanvas().style.cursor = '';
                this.setHover(null, true);
            });
        }
    }

    _popup(key) {
        const v = this.venueInfo && this.venueInfo.get(key);
        if (!v) return;
        if (!this.popup) this.popup = new ml.Popup({ closeButton: false, closeOnClick: false, offset: 16, className: 'jv-pop' });
        if (this._popupKey === key && this.popup.isOpen()) return;
        this._popupKey = key;
        this.popup.setLngLat([v.lng, v.lat])
            .setHTML(`<b>${escapeHtml(v.place || 'Venue')}</b><br>${v.count} event${v.count > 1 ? 's' : ''} · <span class="text-success">${v.wins}</span>–<span class="text-danger">${v.losses}</span>${v.won ? ' · <span class="jv-gold">won here</span>' : ''}<br><small>${escapeHtml(v.last)}</small>`)
            .addTo(this.map);
    }

    // Hover (from the map or from the event list): the venue, and every trip to or
    // from it, light up. `fromMap` tells the page to highlight the list as well.
    setHover(key, fromMap) {
        if (key === this.hoverVenue) return;
        const map = this.map;
        const prev = this.hoverVenue;
        this.hoverVenue = key;
        if (map && map.getSource('j-venues')) {
            if (prev) {
                map.setFeatureState({ source: 'j-venues', id: prev }, { hover: false });
                map.setFeatureState({ source: 'j-columns', id: prev }, { hover: false });
                (this.legsByVenue.get(prev) || []).forEach((id) => map.setFeatureState({ source: 'j-legs', id }, { hl: false }));
            }
            if (key) {
                map.setFeatureState({ source: 'j-venues', id: key }, { hover: true });
                map.setFeatureState({ source: 'j-columns', id: key }, { hover: true });
                (this.legsByVenue.get(key) || []).forEach((id) => map.setFeatureState({ source: 'j-legs', id }, { hl: true }));
            }
        }
        if (!key && this.popup) { this.popup.remove(); this._popupKey = null; }
        if (fromMap && this.onVenueHover) this.onVenueHover(key);
    }

    // HTML labels stand in for symbol layers when there are no glyphs: venue
    // counts, plus state abbreviations on the fallback map.
    _syncHtmlLabels() {
        this.htmlMarkers.forEach((m) => m.remove());
        this.htmlMarkers = [];
        if (!this.map || !ml) return;
        if (!this.hasGlyphs && this.data.venues) {
            for (const f of this.data.venues.features) {
                if (f.properties.count < 2) continue;
                const el = document.createElement('div');
                el.className = 'jv-vcount';
                el.textContent = f.properties.count;
                this.htmlMarkers.push(new ml.Marker({ element: el, pitchAlignment: 'map' }).setLngLat(f.geometry.coordinates).addTo(this.map));
            }
        }
        if (this.mode === 'fallback') {
            if (!this._stateLabels) {
                this._stateLabels = fetch(new URL(this.cfg.map.geo_url + 'us-states.json', location.href).href)
                    .then((r) => r.json()).then((fc) => fc.features.map((f) => f.properties)).catch(() => []);
            }
            const version = this._labelVersion = (this._labelVersion || 0) + 1;
            this._stateLabels.then((list) => {
                if (version !== this._labelVersion || this.mode !== 'fallback') return;
                for (const p of list) {
                    if (!p.abbr) continue;
                    const el = document.createElement('div');
                    el.className = 'jv-state-label';
                    el.textContent = p.abbr;
                    el.title = p.name;
                    this.htmlMarkers.push(new ml.Marker({ element: el }).setLngLat([p.lx, p.ly]).addTo(this.map));
                }
            });
        }
    }

    // --- Journey data -------------------------------------------------------------

    setJourney(data, groups) {
        const venues = [];
        const columns = [];
        this.venueInfo = new Map();
        for (const g of groups.values()) {
            const count = g.events.length;
            const last = data[g.events[count - 1]];
            const r = Math.min(6 + Math.sqrt(count) * 4, 22);
            const props = {
                key: g.key, count, wins: g.wins, losses: g.losses, won: g.hasWin,
                wl: g.wins > g.losses ? 'w' : (g.wins < g.losses ? 'l' : 'e'),
                r, h: Math.round(900 + 1400 * Math.sqrt(count)),
                ioff: [0, Math.round((r + 7) / 0.5)],          // icon offset is scaled by icon-size
            };
            // The venue's picture: its most recent event that has one.
            for (let k = count - 1; k >= 0; k--) {
                if (data[g.events[k]].image) { props.img = data[g.events[k]].image; break; }
            }
            venues.push({ type: 'Feature', geometry: { type: 'Point', coordinates: [g.lng, g.lat] }, properties: props });
            columns.push({ type: 'Feature', geometry: { type: 'Polygon', coordinates: disc(g.lng, g.lat, Math.min(1900, 550 + 260 * Math.sqrt(count))) }, properties: props });
            this.venueInfo.set(g.key, { ...props, lng: g.lng, lat: g.lat, place: placeOf(g),
                last: count > 1 ? `Last: ${last.name}` : `${last.name} · ${fmtDate(last.date)}` });
        }
        // Big venues underneath small ones so every dot stays clickable.
        venues.sort((a, b) => b.properties.count - a.properties.count);
        this.data.venues = { type: 'FeatureCollection', features: venues };
        this.data.columns = { type: 'FeatureCollection', features: columns };
        this._set('j-venues', this.data.venues);
        this._set('j-columns', this.data.columns);
        this._syncHtmlLabels();
    }

    // One feature per leg (id = route index). `freq` counts how often the same pair of
    // places was travelled; `delta` is the Elo change at the arrival event.
    setRoute(route, data) {
        this.route = route;
        const keyOf = (n) => (n.kind === 'home' ? 'home' : `${n.lat.toFixed(4)},${n.lng.toFixed(4)}`);
        const pairCount = new Map();
        const pairOf = (i) => [keyOf(route.nodes[i - 1]), keyOf(route.nodes[i])].sort().join('|');
        for (let i = 1; i < route.nodes.length; i++) pairCount.set(pairOf(i), (pairCount.get(pairOf(i)) || 0) + 1);
        this.legsByVenue = new Map();
        const features = [];
        for (let i = 1; i < route.nodes.length; i++) {
            const to = route.nodes[i];
            const a = keyOf(route.nodes[i - 1]);
            const b = keyOf(to);
            [a, b].forEach((k) => { if (!this.legsByVenue.has(k)) this.legsByVenue.set(k, []); this.legsByVenue.get(k).push(i); });
            features.push({ type: 'Feature', id: i, geometry: { type: 'LineString', coordinates: route.legs[i] },
                properties: { freq: pairCount.get(pairOf(i)), toHome: to.kind === 'home',
                    delta: to.kind === 'stop' ? data[to.stopIdx].elo_delta : null } });
        }
        this.setDone(0);            // feature state outlives setData: clear the old journey's travelled legs
        this.data.legs = { type: 'FeatureCollection', features };
        this._set('j-legs', this.data.legs);
        this.endLeg();
        this.setHome(route.home);
    }

    // Legs 1..ri are travelled. Only the legs that changed get a feature-state update.
    setDone(ri) {
        const map = this.map;
        const from = Math.min(ri, this.doneUpTo);
        const to = Math.max(ri, this.doneUpTo);
        this.doneUpTo = ri;
        if (!map || !map.getSource('j-legs') || !this.data.legs) return;
        for (let i = Math.max(1, from + 1); i <= to; i++) map.setFeatureState({ source: 'j-legs', id: i }, { done: i <= ri });
    }

    setCurrentVenue(key) {
        const map = this.map;
        if (map && map.getSource('j-venues')) {
            if (this.currentVenue) {
                map.setFeatureState({ source: 'j-venues', id: this.currentVenue }, { current: false });
                map.setFeatureState({ source: 'j-columns', id: this.currentVenue }, { current: false });
            }
            if (key) {
                map.setFeatureState({ source: 'j-venues', id: key }, { current: true });
                map.setFeatureState({ source: 'j-columns', id: key }, { current: true });
            }
            if (key !== this.currentVenue && map.getLayer('j-venue-img')) {
                map.setFilter('j-venue-img', ['all', ['has', 'img'], ['!=', ['get', 'key'], key || '']]);
            }
        }
        this.currentVenue = key;
    }

    // The picture of the event you're at (or heading to), shown large under its pin.
    setCurrentImage(event) {
        const info = event && this.venueInfo && this.venueInfo.get(`${event.lat.toFixed(4)},${event.lng.toFixed(4)}`);
        this.currentImage = event && event.image ? {
            type: 'Feature', geometry: { type: 'Point', coordinates: [event.lng, event.lat] },
            properties: { img: event.image, ioff: [0, Math.round(((info ? info.r : 10) + 7) / 0.9)] },
        } : null;
        this._set('j-current', this.currentImage || { type: 'FeatureCollection', features: [] });
    }

    // Pictures are loaded on demand: MapLibre asks the resolver for 'timg:<url>' the
    // first time a feature needs it and waits for the promise. Rendered pictures are
    // cached, so a theme or basemap change re-adds them without downloading again.
    async _resolveImage(id) {
        if (!id || !id.startsWith('timg:') || !this.map) return;
        let data = this.images.get(id);
        if (!data) {
            let pending = this._imageLoads.get(id);
            if (!pending) {
                pending = new Promise((resolve) => {
                    const img = new Image();
                    img.decoding = 'async';
                    img.onload = () => resolve(roundedThumb(img));
                    img.onerror = () => resolve(null);
                    img.src = id.slice(5);
                });
                this._imageLoads.set(id, pending);
            }
            data = await pending;
            if (!data) return;
            this.images.set(id, data);
        }
        if (this.map && !this.map.hasImage(id)) this.map.addImage(id, data, { pixelRatio: 2 });
    }

    _set(id, data) {
        const src = this.map && this.map.getSource(id);
        if (src) src.setData(data);
    }

    // --- Markers ----------------------------------------------------------------

    placeMarker(lngLat) {
        if (!this.map) return;
        if (!this.playerMarker) {
            const el = document.createElement('div');
            el.className = 'jv-player';
            el.setAttribute('aria-hidden', 'true');
            this.playerMarker = new ml.Marker({ element: el }).setLngLat(lngLat).addTo(this.map);
        } else {
            this.playerMarker.setLngLat(lngLat);
        }
    }

    setHome(home) {
        if (this.homeMarker) { this.homeMarker.remove(); this.homeMarker = null; }
        if (!home || !this.map) return;
        const el = document.createElement('div');
        el.className = 'jv-home';
        el.title = 'Home base' + (home.label ? ': ' + home.label : '');
        this.homeMarker = new ml.Marker({ element: el, anchor: 'bottom' }).setLngLat([home.lng, home.lat]).addTo(this.map);
    }

    // --- Active leg: a comet drawn along the arc by line-progress ----------------

    _gradient(t) {
        const [r, g, b] = RGB[this.theme];
        const col = (a) => `rgba(${r},${g},${b},${a})`;
        if (t <= 0.002) return ['step', ['line-progress'], 'rgba(0,0,0,0)', 0.5, 'rgba(0,0,0,0)'];
        const s1 = Math.max(0.0005, t - 0.3);
        const s2 = Math.max(s1 + 0.0005, t - 0.04);
        const s3 = Math.max(s2 + 0.0005, t);
        const stops = [0, col(0.35), s1, col(0.7), s2, col(1), s3, '#ffffff'];
        if (s3 + 0.0005 < 1) stops.push(s3 + 0.0005, 'rgba(255,255,255,0)');
        return ['interpolate', ['linear'], ['line-progress'], ...stops];
    }

    _glow(t) {
        const [r, g, b] = RGB[this.theme];
        if (t <= 0.002) return ['step', ['line-progress'], 'rgba(0,0,0,0)', 0.5, 'rgba(0,0,0,0)'];
        const s1 = Math.max(0.0005, t - 0.12);
        const s2 = Math.max(s1 + 0.0005, t);
        const stops = [0, 'rgba(0,0,0,0)', s1, `rgba(${r},${g},${b},0)`, s2, `rgba(${r},${g},${b},0.75)`];
        if (s2 + 0.0005 < 1) stops.push(s2 + 0.0005, 'rgba(0,0,0,0)');
        return ['interpolate', ['linear'], ['line-progress'], ...stops];
    }

    startLeg(ri) {
        const coords = this.route.legs[ri];
        this.leg = { ri, coords, progress: mercatorProgress(coords), t: 0,
            feature: { type: 'Feature', geometry: { type: 'LineString', coordinates: coords }, properties: {} } };
        this._set('j-active', this.leg.feature);
        this._paintLeg(0);
    }

    // t: eased 0..1 along the current leg. Moves the marker and the comet head.
    updateLeg(t) {
        if (!this.leg) return;
        this.leg.t = t;
        this.placeMarker(pointAlong(this.leg.coords, this.leg.progress, t));
        this._paintLeg(t);
    }

    _paintLeg(t) {
        if (!this.map.getLayer('j-active')) return;
        this.map.setPaintProperty('j-active', 'line-gradient', this._gradient(t));
        this.map.setPaintProperty('j-active-glow', 'line-gradient', this._glow(t));
    }

    endLeg() {
        this.leg = null;
        this._set('j-active', { type: 'FeatureCollection', features: [] });
    }

    // --- Camera ---------------------------------------------------------------------
    // Two styles, chosen with the Camera control (remembered in localStorage):
    //
    // CALM (default): one steady "cruise" altitude for the whole journey, north up,
    // fixed pitch, no orbit. The cruise zoom frames the player's home region (the
    // events in their most-played state). The camera moves at most once per leg:
    //   * destination already inside the comfortable middle of the view: no move,
    //     the comet simply travels across the frame;
    //   * destination nearby (within ~1.6 screen widths): one easeTo pan at a
    //     constant ground speed (duration from on-screen distance, 700-2200 ms);
    //   * destination far away: one flyTo whose arrival zoom is the cruise zoom, so
    //     the pull-out and the return are a single curve (no separate dive).
    // CINEMATIC: north up like calm, but tilted, with a pull-out then dive-in on
    // long trips and a slow push-in (no rotation) while lingering at an event.
    //
    // Jumps (list, chapters, scrubbing, held arrow keys) wait CAMERA_DEBOUNCE_MS and
    // then make one move to wherever you stopped. Every command bumps _camToken, so
    // chained callbacks from an older move never fire over a newer one.
    // Reduced-motion users get cuts (jumpTo) in both styles.

    _dur(ms) { return this._reduced ? 0 : ms; }
    _pitch(p) { return this.threeD ? p : 0; }
    get calm() { return this.cameraMode !== 'cinematic'; }

    // The zoom that frames the home region, set once per journey.
    setRegion(region) {
        this.region = region;
        this.cruiseZoom = CALM_DEFAULT_ZOOM;
        if (!region || !this.map) return;
        const cam = this.map.cameraForBounds([[region.minLng, region.minLat], [region.maxLng, region.maxLat]], { padding: 50, bearing: 0 });
        if (cam) this.cruiseZoom = clamp(cam.zoom, CALM_MIN_ZOOM, CALM_MAX_ZOOM);
    }

    fitAll(points, { animate = false } = {}) {
        if (!this.map || !points.length) return;
        const b = new ml.LngLatBounds();
        points.forEach((p) => b.extend([p.lng, p.lat]));
        this._camToken++;
        clearTimeout(this._focusTimer);
        const pitch = this.calm ? this._pitch(CALM_PITCH) : this._pitch(animate ? 20 : 0);
        this.map.fitBounds(b, { padding: 70, maxZoom: 8, pitch, bearing: 0, duration: animate ? this._dur(2200) : 0 });
    }

    // Calm move to a point: nothing, a constant-speed pan, or one flight.
    _calmMove(lngLat) {
        const map = this.map;
        const target = { center: lngLat, zoom: this.cruiseZoom, pitch: this._pitch(CALM_PITCH), bearing: 0 };
        if (this._reduced) { map.jumpTo(target); return; }
        const atCruise = Math.abs(map.getZoom() - this.cruiseZoom) < 0.25
            && Math.abs(map.getPitch() - target.pitch) < 2 && Math.abs(map.getBearing()) < 2;
        const canvas = map.getCanvas();
        const w = canvas.clientWidth;
        const h = canvas.clientHeight;
        const pad = map.getPadding();
        const p = map.project(lngLat);
        const cx = pad.left + (w - pad.left - pad.right) / 2;
        const cy = pad.top + (h - pad.top - pad.bottom) / 2;
        const dx = p.x - cx;
        const dy = p.y - cy;
        const inComfort = Math.abs(dx) < (w - pad.left - pad.right) * CALM_COMFORT / 2
            && Math.abs(dy) < (h - pad.top - pad.bottom) * CALM_COMFORT / 2;
        if (atCruise && inComfort) return;                     // the comet crosses a still frame
        const px = Math.hypot(dx, dy);
        if (atCruise && px < w * 1.6) {
            map.easeTo({ ...target, duration: clamp(px * CALM_MS_PER_PX, 700, 2200), easing: easeInOutSine, essential: true });
        } else {
            map.flyTo({ ...target, curve: 1.42, speed: 0.9, maxDuration: 4000, essential: true });
        }
    }

    // Start of a leg. Returns 'local' | 'region' | 'wide' (whether the camera went out).
    travel(coords, from, to, ms, { miles, course, regionMiles, localMiles }) {
        const map = this.map;
        this._camToken++;
        clearTimeout(this._focusTimer);
        if (this.calm) { this._calmMove(coords[coords.length - 1]); return 'local'; }
        if (this._reduced) { map.jumpTo({ center: [to.lng, to.lat], zoom: LOCAL_ZOOM, pitch: this._pitch(45) }); return 'local'; }
        if (miles < localMiles) {
            map.easeTo({ center: coords[coords.length - 1], zoom: LOCAL_ZOOM, pitch: this._pitch(45),
                bearing: 0, duration: ms });
            return 'local';
        }
        const bounds = new ml.LngLatBounds();
        coords.forEach((c) => bounds.extend(c));
        const regional = miles < regionMiles;
        const bearing = 0;
        const cam = map.cameraForBounds(bounds, { padding: { top: 110, bottom: 90, left: 90, right: 90 }, bearing, maxZoom: LOCAL_ZOOM - 1.2 });
        if (!cam) return 'local';
        map.flyTo({
            center: cam.center, zoom: regional ? Math.min(cam.zoom, 7.3) : cam.zoom,
            pitch: this._pitch(regional ? 45 : 28), bearing,
            duration: ms, curve: regional ? 1.15 : 1.6, essential: true,
        });
        return regional ? 'region' : 'wide';
    }

    // End of a leg (cinematic only): dive in if the camera went out, then push in slowly.
    settle(lngLat, dwellMs, wentOut) {
        if (this.calm) return;                 // calm: the camera already holds its frame
        const map = this.map;
        const token = ++this._camToken;
        if (this._reduced) { map.jumpTo({ center: lngLat, zoom: LOCAL_ZOOM, pitch: this._pitch(45) }); return; }
        const orbit = (ms) => {
            if (token !== this._camToken || ms < 300) return;
            map.easeTo({ zoom: map.getZoom() + Math.min(PUSH_IN_ZOOM, ms / 1000 * PUSH_IN_PER_SEC), bearing: 0,
                duration: ms, easing: (t) => t });
        };
        if (!wentOut) { orbit(dwellMs); return; }
        const dive = clamp(dwellMs * 0.5, 700, 1500);
        const start = performance.now();
        map.flyTo({ center: lngLat, zoom: LOCAL_ZOOM, pitch: this._pitch(45), bearing: 0, duration: dive, curve: 1.2, essential: true });
        map.once('moveend', () => orbit(dwellMs - (performance.now() - start)));
    }

    // Jump to an event (list, chapter, scrub, keys). Debounced: while the user is
    // still stepping, nothing moves; then one move to where they stopped.
    focus(node, opts = {}) {
        this._camToken++;
        clearTimeout(this._focusTimer);
        if (this._reduced) { this._focusNow(node, opts); return; }
        this._focusTimer = setTimeout(() => this._focusNow(node, opts), CAMERA_DEBOUNCE_MS);
    }

    // With `from` (cinematic), frame the trip there first.
    _focusNow(node, { from, dwellMs = 4000 } = {}) {
        const map = this.map;
        if (!map) return;
        const token = ++this._camToken;
        if (this.calm) { this._calmMove([node.lng, node.lat]); return; }
        const target = { center: [node.lng, node.lat], zoom: LOCAL_ZOOM, pitch: this._pitch(45), bearing: 0, essential: true };
        if (this._reduced) { map.jumpTo(target); return; }
        const landed = () => {
            if (token !== this._camToken) return;
            map.easeTo({ zoom: map.getZoom() + Math.min(PUSH_IN_ZOOM, dwellMs / 1000 * PUSH_IN_PER_SEC), bearing: 0,
                duration: dwellMs, easing: (t) => t });
        };
        if (from && (Math.abs(from.lng - node.lng) + Math.abs(from.lat - node.lat)) > 0.6) {
            const b = new ml.LngLatBounds([from.lng, from.lat], [from.lng, from.lat]).extend([node.lng, node.lat]);
            map.fitBounds(b, { padding: 120, maxZoom: 9, pitch: this._pitch(35), bearing: 0, duration: 1400 });
            map.once('moveend', () => {
                if (token !== this._camToken) return;
                map.flyTo({ ...target, duration: 1200 });
                map.once('moveend', landed);
            });
            return;
        }
        const c = map.getCenter();
        const far = Math.abs(c.lng - node.lng) + Math.abs(c.lat - node.lat) > 1.2;
        map.flyTo({ ...target, duration: far ? 1400 : 700 });
        map.once('moveend', landed);
    }

    // Back out to see the whole journey, flat and north-up.
    overview(points) { this.fitAll(points, { animate: true }); }

    stopCamera() { this._camToken++; clearTimeout(this._focusTimer); if (this.map) this.map.stop(); }

    setCameraMode(mode) {
        this.cameraMode = mode === 'cinematic' ? 'cinematic' : 'calm';
        if (!this.map || !this.calm) return;
        // Switching to calm: settle straight into the cruise frame around the view centre.
        this._camToken++;
        this.map.easeTo({ zoom: this.cruiseZoom, pitch: this._pitch(CALM_PITCH), bearing: 0, duration: this._dur(900) });
    }

    resize() { if (this.map) this.map.resize(); }

    destroy() {
        this.htmlMarkers.forEach((m) => m.remove());
        this.htmlMarkers = [];
        if (this.popup) this.popup.remove();
        if (this.map) this.map.remove();
        this.map = null;
        this.playerMarker = null;
        this.homeMarker = null;
    }
}
