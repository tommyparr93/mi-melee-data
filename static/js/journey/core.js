// Journey core: pure data logic shared by every layout. No DOM, no map.
//
// `data` is the API's `journey` list (one entry per mapped event, oldest first).
// Everything here is computed once per load so the animation loop only reads arrays.

// Milliseconds per leg at each speed. A leg is 65% travel and 35% dwell at the event.
export const SPEED_MS = { 1: 2600, 2: 1400, 3: 700 };
export const TRAVEL_RATIO = 0.65;
export const HOME_DWELL_RATIO = 0.16;      // brief touch when passing back through home
// City-level zoom for "arrive tight". MapLibre zooms are one lower than Leaflet's
// for the same view (512px tiles), so this matches the old page's Leaflet zoom 10.
export const LOCAL_ZOOM = 9;

const EARTH_MILES = 3958.8;
const toRad = (d) => d * Math.PI / 180;
const toDeg = (r) => r * 180 / Math.PI;

export function haversineMiles(a, b) {
    const dLat = toRad(b.lat - a.lat);
    const dLng = toRad(b.lng - a.lng);
    const x = Math.sin(dLat / 2) ** 2 + Math.sin(dLng / 2) ** 2 * Math.cos(toRad(a.lat)) * Math.cos(toRad(b.lat));
    return 2 * EARTH_MILES * Math.asin(Math.sqrt(Math.min(1, x)));
}

// Points along the great circle from a to b as [lng, lat], with longitudes kept
// continuous (e.g. 170 -> 190 rather than 170 -> -170) so lines crossing the
// antimeridian draw the short way round.
export function greatCircle(a, b) {
    const miles = haversineMiles(a, b);
    if (miles < 40) return [[a.lng, a.lat], [b.lng, b.lat]];
    const steps = Math.max(8, Math.min(96, Math.round(miles / 25)));
    const [φ1, λ1, φ2, λ2] = [toRad(a.lat), toRad(a.lng), toRad(b.lat), toRad(b.lng)];
    const d = miles / EARTH_MILES;
    const out = [];
    let prevLng = null;
    for (let i = 0; i <= steps; i++) {
        const f = i / steps;
        const A = Math.sin((1 - f) * d) / Math.sin(d);
        const B = Math.sin(f * d) / Math.sin(d);
        const x = A * Math.cos(φ1) * Math.cos(λ1) + B * Math.cos(φ2) * Math.cos(λ2);
        const y = A * Math.cos(φ1) * Math.sin(λ1) + B * Math.cos(φ2) * Math.sin(λ2);
        const z = A * Math.sin(φ1) + B * Math.sin(φ2);
        let lng = toDeg(Math.atan2(y, x));
        const lat = toDeg(Math.atan2(z, Math.sqrt(x * x + y * y)));
        if (prevLng !== null) {
            while (lng - prevLng > 180) lng -= 360;
            while (lng - prevLng < -180) lng += 360;
        } else {
            lng = a.lng;
        }
        out.push([lng, lat]);
        prevLng = lng;
    }
    return out;
}

// Cumulative Web Mercator length along a polyline, normalised to 0..1. MapLibre's
// line-progress is measured the same way, so the marker and the drawn line agree.
export function mercatorProgress(coords) {
    const merc = ([lng, lat]) => [lng / 360, Math.log(Math.tan(Math.PI / 4 + toRad(Math.max(-85, Math.min(85, lat))) / 2)) / (2 * Math.PI)];
    const pts = coords.map(merc);
    const cum = [0];
    for (let i = 1; i < pts.length; i++) {
        cum.push(cum[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]));
    }
    const total = cum[cum.length - 1] || 1;
    return cum.map((c) => c / total);
}

// Position at fraction t (0..1) along a polyline with precomputed progress.
export function pointAlong(coords, progress, t) {
    if (t <= 0) return coords[0];
    if (t >= 1) return coords[coords.length - 1];
    let i = 1;
    while (i < progress.length - 1 && progress[i] < t) i++;
    const span = progress[i] - progress[i - 1] || 1;
    const f = (t - progress[i - 1]) / span;
    const [x0, y0] = coords[i - 1];
    const [x1, y1] = coords[i];
    return [x0 + (x1 - x0) * f, y0 + (y1 - y0) * f];
}

export const locKey = (d) => `${d.lat.toFixed(4)},${d.lng.toFixed(4)}`;

// One group per venue (same coordinates), in order of first visit.
export function groupVenues(data) {
    const groups = new Map();
    data.forEach((d, i) => {
        const key = locKey(d);
        let g = groups.get(key);
        if (!g) {
            g = { key, lat: d.lat, lng: d.lng, city: d.city, state: d.state, events: [], wins: 0, losses: 0, hasWin: false };
            groups.set(key, g);
        }
        g.events.push(i);
        g.wins += d.wins || 0;
        g.losses += d.losses || 0;
        if (d.placement === 1) g.hasWin = true;
    });
    return groups;
}

// Running totals by event index: sets, record, tournament wins, opponents, venues, Elo.
export function cumulativeStats(data) {
    const n = data.length;
    const out = {
        sets: new Array(n), wins: new Array(n), losses: new Array(n), twins: new Array(n),
        lastTwin: new Array(n), opponents: new Array(n), venues: new Array(n),
        elo: new Array(n), eloDelta: new Array(n),
    };
    let sets = 0, wins = 0, losses = 0, twins = 0, lastTwin = '', elo = null;
    const opps = new Set();
    const venues = new Set();
    data.forEach((d, i) => {
        sets += (d.wins || 0) + (d.losses || 0);
        wins += d.wins || 0;
        losses += d.losses || 0;
        if (d.placement === 1) { twins += 1; lastTwin = d.name; }
        (d.opponent_ids || []).forEach((id) => opps.add(id));
        venues.add(locKey(d));
        if (d.elo_after != null) elo = d.elo_after;
        out.sets[i] = sets; out.wins[i] = wins; out.losses[i] = losses;
        out.twins[i] = twins; out.lastTwin[i] = lastTwin;
        out.opponents[i] = opps.size; out.venues[i] = venues.size;
        out.elo[i] = elo;
        out.eloDelta[i] = d.elo_delta;
    });
    return out;
}

// The path the marker walks. Without a home base it is the events in order.
// With one it becomes home -> event -> home -> event ... so every event is a round trip.
export function buildRoute(data, home) {
    const homeMode = !!(home && Number.isFinite(home.lat) && Number.isFinite(home.lng));
    const nodes = [];
    if (homeMode) {
        data.forEach((d, i) => {
            nodes.push({ lat: home.lat, lng: home.lng, kind: 'home', stopIdx: null });
            nodes.push({ lat: d.lat, lng: d.lng, kind: 'stop', stopIdx: i });
        });
        nodes.push({ lat: home.lat, lng: home.lng, kind: 'home', stopIdx: null });
    } else {
        data.forEach((d, i) => nodes.push({ lat: d.lat, lng: d.lng, kind: 'stop', stopIdx: i }));
    }
    const cum = [0];
    const legs = [null];                  // legs[i]: arc from node i-1 to node i
    for (let i = 1; i < nodes.length; i++) {
        cum.push(cum[i - 1] + haversineMiles(nodes[i - 1], nodes[i]));
        legs.push(greatCircle(nodes[i - 1], nodes[i]));
    }
    const stopRouteIdx = [];
    nodes.forEach((n, ri) => { if (n.kind === 'stop') stopRouteIdx[n.stopIdx] = ri; });
    const tripMiles = homeMode ? data.map((d) => haversineMiles(home, d) * 2) : [];
    return { nodes, cum, legs, stopRouteIdx, tripMiles, homeMode, home: homeMode ? home : null };
}

// Miles for "Leg Distance" (or "Round Trip" with a home base) at an event.
export function legMiles(route, data, i) {
    if (route.homeMode) return route.tripMiles[i];
    return i === 0 ? 0 : haversineMiles(data[i - 1], data[i]);
}

// --- PR history -------------------------------------------------------------------

export function prTier(rank) {
    if (rank === '1') return 'gold';
    if (rank === '2') return 'silver';
    if (rank === '3') return 'bronze';
    return /^\d+$/.test(rank) ? 'ranked' : 'mention';
}

// The PR season a date falls in (the "PR at the time" chip).
export function prSeasonFor(seasons, iso) {
    if (!iso) return null;
    return seasons.find((s) => s.start && s.end && iso >= s.start && iso <= s.end) || null;
}

// Best numbered PR from seasons that had already finished before this date
// (ties go to the most recent season).
export function bestPrBefore(seasons, iso) {
    if (!iso) return null;
    let best = null;
    for (const s of seasons) {
        if (!/^\d+$/.test(s.rank) || !s.end || s.end >= iso) continue;
        if (!best || +s.rank <= +best.rank) best = s;
    }
    return best;
}

// --- Formatting -------------------------------------------------------------------

export function escapeHtml(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
}
const dateOf = (iso) => new Date(iso + 'T12:00:00');
export const fmtDate = (iso) => (iso ? dateOf(iso).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' }) : '—');
export const fmtShort = (iso) => (iso ? dateOf(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) : '');
export const fmtMonth = (iso) => (iso ? dateOf(iso).toLocaleDateString(undefined, { month: 'long', year: 'numeric' }) : 'Undated');
export const fmtMonthShort = (iso) => (iso ? dateOf(iso).toLocaleDateString(undefined, { month: 'short', year: '2-digit' }) : '');
export function ordinal(n) {
    if (n == null) return '—';
    const s = ['th', 'st', 'nd', 'rd'];
    const v = n % 100;
    return n + (s[(v - 20) % 10] || s[v] || s[0]);
}
export const fmtMiles = (n) => Math.round(n || 0).toLocaleString();
export const fmtElo = (n) => (n == null ? '—' : Math.round(n).toLocaleString());
export function fmtDelta(n) {
    if (n == null) return '';
    const r = Math.round(n);
    if (r === 0) return '±0';
    return (r > 0 ? '+' : '−') + Math.abs(r);
}
export const placeOf = (d) => (d.city || '') + (d.state ? (d.city ? ', ' : '') + d.state : '');
export const easeInOutCubic = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
export const fillUrl = (template, id) => (template ? template.replace('{id}', id) : null);
