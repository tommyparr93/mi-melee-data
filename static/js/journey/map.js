// Journey map: MapLibre GL with either the self-hosted Protomaps basemap or the
// built-in fallback (US states, counties, lakes and world land from static/geo/).
//
// Everything the journey draws is a GeoJSON source plus data-driven layers:
//   j-route   faint dashed route (every leg, great-circle arcs)
//   j-done    legs already travelled (updated once per leg)
//   j-active  the leg in progress: the whole arc is loaded once, and a
//             line-gradient reveals it frame by frame (no per-frame setData)
//   j-venues  one dot per venue: size = events, colour = W/L balance, gold ring = won there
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

export class JourneyMap {
    constructor(container, cfg, { onVenueClick } = {}) {
        this.container = container;
        this.cfg = cfg;
        this.onVenueClick = onVenueClick;
        this.theme = 'light';
        this.mode = null;               // 'protomaps' | 'fallback'
        this.globe = false;
        this.map = null;
        this.header = null;
        this.data = { route: null, done: null, venues: null };
        this.htmlMarkers = [];          // venue count labels + state labels (fallback / no glyphs)
        this.currentVenue = null;
        this.leg = null;
        this.playerMarker = null;
        this.homeMarker = null;
        this.popup = null;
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
                minZoom: 1,
                keyboard: false,                 // arrow keys step through events instead
                scrollZoom: true, cooperativeGestures: false,
                attributionControl: false,
                fadeDuration: 150,
                canvasContextAttributes: { antialias: true },
            });
            this.map.addControl(new maplibre.NavigationControl({ showCompass: false }), 'top-left');
            this.map.addControl(new maplibre.AttributionControl({ compact: true }), 'bottom-left');
            this.map.on('style.load', () => this._onStyleLoad());
            this.map.on('zoom', () => this._onZoom());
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

    // Layers are re-added after every style change (theme, basemap switch).
    _onStyleLoad() {
        const map = this.map;
        if (this.globe) map.setProjection({ type: 'globe' });
        const c = COLORS[this.theme];
        const empty = { type: 'FeatureCollection', features: [] };
        map.addSource('j-route', { type: 'geojson', data: this.data.route || empty });
        map.addSource('j-done', { type: 'geojson', data: this.data.done || empty });
        map.addSource('j-active', { type: 'geojson', data: this.leg ? this.leg.feature : empty, lineMetrics: true });
        map.addSource('j-venues', { type: 'geojson', data: this.data.venues || empty });

        map.addLayer({ id: 'j-route', type: 'line', source: 'j-route', layout: { 'line-cap': 'round' },
            paint: { 'line-color': c.faint, 'line-width': 1.6, 'line-opacity': 0.55, 'line-dasharray': [2, 3] } });
        map.addLayer({ id: 'j-done-casing', type: 'line', source: 'j-done', layout: { 'line-cap': 'round', 'line-join': 'round' },
            paint: { 'line-color': '#ffffff', 'line-width': 6, 'line-opacity': this.theme === 'dark' ? 0.12 : 0.6 } });
        map.addLayer({ id: 'j-done', type: 'line', source: 'j-done', layout: { 'line-cap': 'round', 'line-join': 'round' },
            paint: { 'line-color': c.route, 'line-width': 3.5, 'line-opacity': 0.85 } });
        map.addLayer({ id: 'j-active', type: 'line', source: 'j-active', layout: { 'line-cap': 'round', 'line-join': 'round' },
            paint: { 'line-width': 4, 'line-gradient': this._gradient(this.leg ? this.leg.t : 0) } });

        const radius = (extra) => ['interpolate', ['linear'], ['zoom'],
            3, ['+', ['*', ['get', 'r'], 0.55], extra], 8, ['+', ['get', 'r'], extra]];
        map.addLayer({ id: 'j-venue-current', type: 'circle', source: 'j-venues', filter: ['==', ['get', 'key'], this.currentVenue || ''],
            paint: { 'circle-radius': radius(6), 'circle-color': c.current, 'circle-opacity': 0.18, 'circle-stroke-color': c.current, 'circle-stroke-width': 2 } });
        map.addLayer({ id: 'j-venue-dots', type: 'circle', source: 'j-venues',
            paint: {
                'circle-radius': radius(0),
                'circle-color': ['match', ['get', 'wl'], 'w', c.win, 'l', c.loss, c.even],
                'circle-opacity': 0.88,
                'circle-stroke-color': ['case', ['get', 'won'], c.gold, c.stroke],
                'circle-stroke-width': ['case', ['get', 'won'], 3, 1.5],
            } });
        if (this.hasGlyphs) {
            map.addLayer({ id: 'j-venue-count', type: 'symbol', source: 'j-venues', filter: ['>', ['get', 'count'], 1],
                layout: { 'text-field': ['to-string', ['get', 'count']], 'text-font': ['Noto Sans Medium'], 'text-size': 11,
                    'text-allow-overlap': true, 'text-ignore-placement': true },
                paint: { 'text-color': '#ffffff', 'text-halo-color': 'rgba(0,0,0,0.45)', 'text-halo-width': 1 } });
        }
        this._countiesAdded = false;
        this._onZoom();
        this._syncHtmlLabels();
        this._bindVenueEvents();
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
        map.on('click', 'j-venue-dots', (e) => {
            const f = e.features && e.features[0];
            if (f && this.onVenueClick) this.onVenueClick(f.properties.key);
        });
        map.on('mouseenter', 'j-venue-dots', (e) => {
            map.getCanvas().style.cursor = 'pointer';
            const f = e.features && e.features[0];
            if (!f) return;
            const p = f.properties;
            if (!this.popup) this.popup = new ml.Popup({ closeButton: false, closeOnClick: false, offset: 14, className: 'jv-pop' });
            this.popup.setLngLat(f.geometry.coordinates)
                .setHTML(`<b>${escapeHtml(p.place || 'Venue')}</b><br>${p.count} event${p.count > 1 ? 's' : ''} · <span class="text-success">${p.wins}</span>–<span class="text-danger">${p.losses}</span>${p.won ? ' · <span class="jv-gold">won here</span>' : ''}<br><small>${escapeHtml(p.last)}</small>`)
                .addTo(map);
        });
        map.on('mouseleave', 'j-venue-dots', () => {
            map.getCanvas().style.cursor = '';
            if (this.popup) this.popup.remove();
        });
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
                this.htmlMarkers.push(new ml.Marker({ element: el }).setLngLat(f.geometry.coordinates).addTo(this.map));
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
        const features = [];
        for (const g of groups.values()) {
            const count = g.events.length;
            const last = data[g.events[count - 1]];
            features.push({
                type: 'Feature',
                geometry: { type: 'Point', coordinates: [g.lng, g.lat] },
                properties: {
                    key: g.key, count, wins: g.wins, losses: g.losses, won: g.hasWin,
                    wl: g.wins > g.losses ? 'w' : (g.wins < g.losses ? 'l' : 'e'),
                    r: Math.min(6 + Math.sqrt(count) * 4, 22),
                    place: placeOf(g), last: count > 1 ? `Last: ${last.name}` : `${last.name} · ${fmtDate(last.date)}`,
                },
            });
        }
        // Big venues underneath small ones so every dot stays clickable.
        features.sort((a, b) => b.properties.count - a.properties.count);
        this.data.venues = { type: 'FeatureCollection', features };
        this._set('j-venues', this.data.venues);
        this._syncHtmlLabels();
    }

    setRoute(route) {
        this.route = route;
        this.data.route = { type: 'Feature', geometry: { type: 'MultiLineString', coordinates: route.legs.slice(1) }, properties: {} };
        this._set('j-route', this.data.route);
        this.setDone(0);
        this.endLeg();
        this.setHome(route.home);
    }

    // Solid line through route node `ri` (called once per leg, not per frame).
    setDone(ri) {
        const legs = this.route ? this.route.legs.slice(1, ri + 1) : [];
        this.data.done = { type: 'Feature', geometry: { type: 'MultiLineString', coordinates: legs }, properties: {} };
        this._set('j-done', this.data.done);
    }

    setCurrentVenue(key) {
        this.currentVenue = key;
        if (this.map && this.map.getLayer('j-venue-current')) this.map.setFilter('j-venue-current', ['==', ['get', 'key'], key || '']);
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

    // --- Active leg animation ---------------------------------------------------

    _gradient(t) {
        const c = COLORS[this.theme].route;
        const stop = Math.max(0.0001, Math.min(0.9999, t));
        return ['step', ['line-progress'], c, stop, 'rgba(0,0,0,0)'];
    }

    startLeg(ri) {
        const coords = this.route.legs[ri];
        this.leg = { ri, coords, progress: mercatorProgress(coords), t: 0,
            feature: { type: 'Feature', geometry: { type: 'LineString', coordinates: coords }, properties: {} } };
        this._set('j-active', this.leg.feature);
        if (this.map.getLayer('j-active')) this.map.setPaintProperty('j-active', 'line-gradient', this._gradient(0));
    }

    // t: eased 0..1 along the current leg. Moves the marker and reveals the line.
    updateLeg(t) {
        if (!this.leg) return;
        this.leg.t = t;
        this.placeMarker(pointAlong(this.leg.coords, this.leg.progress, t));
        if (this.map.getLayer('j-active')) this.map.setPaintProperty('j-active', 'line-gradient', this._gradient(t));
    }

    endLeg() {
        this.leg = null;
        this._set('j-active', { type: 'FeatureCollection', features: [] });
    }

    // --- Camera: "travel wide, arrive tight" ------------------------------------
    // While a long leg is travelled the camera frames both ends; once the marker
    // lands on an event it eases in to city level, so you only see the wide view
    // in transit, never while reading a stop.

    _dur(ms) { return this._reduced ? 0 : ms; }

    fitAll(points) {
        if (!this.map || !points.length) return;
        const b = new ml.LngLatBounds();
        points.forEach((p) => b.extend([p.lng, p.lat]));
        this.map.fitBounds(b, { padding: 60, maxZoom: LOCAL_ZOOM, duration: 0 });
    }

    // Start of a leg. Returns true when the camera went wide (so arrive() zooms back in).
    travel(coords, b, ms) {
        const map = this.map;
        const bounds = new ml.LngLatBounds();
        coords.forEach((c) => bounds.extend(c));
        const cam = map.cameraForBounds(bounds, { padding: { top: 90, bottom: 70, left: 70, right: 70 }, maxZoom: LOCAL_ZOOM });
        const wide = !!cam && cam.zoom < LOCAL_ZOOM - 0.5;
        if (wide) {
            map.flyTo({ center: cam.center, zoom: cam.zoom, duration: this._dur(ms), curve: 1.3, essential: true });
        } else if (Math.abs(map.getZoom() - LOCAL_ZOOM) > 0.5) {
            map.flyTo({ center: [b.lng, b.lat], zoom: LOCAL_ZOOM, duration: this._dur(ms), essential: true });
        } else {
            map.easeTo({ center: coords[coords.length - 1], duration: this._dur(ms), easing: (t) => t });
        }
        return wide;
    }

    arrive(lngLat, ms) {
        this.map.flyTo({ center: lngLat, zoom: LOCAL_ZOOM, duration: this._dur(ms), essential: true });
    }

    // Snap (jump, slider, list click): short pan when close, a flight otherwise.
    focus(node) {
        const map = this.map;
        const c = map.getCenter();
        const far = Math.abs(c.lng - node.lng) + Math.abs(c.lat - node.lat) > 1.2;
        const offZoom = Math.abs(map.getZoom() - LOCAL_ZOOM) > 0.5;
        if (!far && !offZoom) map.easeTo({ center: [node.lng, node.lat], duration: this._dur(450) });
        else map.flyTo({ center: [node.lng, node.lat], zoom: LOCAL_ZOOM, duration: this._dur(far ? 1300 : 700), essential: true });
    }

    stopCamera() { if (this.map) this.map.stop(); }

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
