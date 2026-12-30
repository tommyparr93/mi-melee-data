// Journey page entry point (loaded as <script type="module">).
//
// Page lifetime: the hero (player search, home base), layout switcher, map
// options and one JourneyMap. Journey lifetime: a JourneyController, replaced on
// every player / year / home-base change; its destroy() removes its timers,
// animation frame and listeners, so nothing leaks between journeys. The map is
// kept and only its data changes, unless the basemap has to switch.
import { JourneyMap } from './map.js';
import { haversineMiles } from './core.js';
import { JourneyController } from './controller.js';
import { $all, $one, renderHeader, renderYears } from './ui.js';

const cfg = JSON.parse(document.getElementById('journey-config').textContent);
const pageSignal = new AbortController().signal;      // page-lifetime listeners
const store = {
    get(k, d) { try { const v = localStorage.getItem('journey.' + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem('journey.' + k, JSON.stringify(v)); } catch (e) { /* private mode */ } },
};
const session = {
    get(k) { try { return JSON.parse(sessionStorage.getItem('journey.' + k)); } catch (e) { return null; } },
    set(k, v) { try { v == null ? sessionStorage.removeItem('journey.' + k) : sessionStorage.setItem('journey.' + k, JSON.stringify(v)); } catch (e) { /* ignore */ } },
};

const state = {
    player: null, year: null, payload: null,
    home: session.get('home'),                  // session-only home base
    speed: store.get('speed', 2),
    theme: store.get('theme', 'light'),
    globe: false, globeChosen: false,
    threeD: store.get('threeD', true),
    camera: store.get('camera', 'calm'),
    controller: null, jmap: null, layout: null,
    loadToken: 0, fetchAbort: null,
};

const hero = document.getElementById('jv-hero');
const stage = $one('stage');

// --- Layout ----------------------------------------------------------------------

async function initLayout() {
    const mod = await import(`./layouts/${cfg.layout}.js`);
    state.layout = mod.init({ signal: pageSignal }) || {};
}

function applyPadding() {
    if (state.jmap && state.jmap.map && state.layout && state.layout.mapPadding) {
        state.jmap.map.setPadding(state.layout.mapPadding());
    }
}

function updateLayoutLinks() {
    document.querySelectorAll('[data-layout-link]').forEach((a) => {
        const u = new URL(cfg.page_url, location.href);
        if (state.player) u.searchParams.set('player', state.player);
        if (state.year) u.searchParams.set('year', state.year);
        u.searchParams.set('layout', a.dataset.layoutLink);
        a.href = u.pathname + u.search;
    });
}

// --- Loading a journey -------------------------------------------------------------

function setStatus(kind, html) {
    $all('empty').forEach((el) => { el.hidden = kind !== 'empty'; if (kind === 'empty') el.innerHTML = html; });
    $all('loading').forEach((el) => { el.hidden = kind !== 'loading'; });
}

async function load(player, year) {
    const token = ++state.loadToken;
    if (state.fetchAbort) state.fetchAbort.abort();
    state.fetchAbort = new AbortController();
    state.player = player;
    state.year = year || null;
    state.payload = null;           // a home base set while this loads must not restart the previous journey
    hero.classList.remove('is-landing');
    document.body.classList.add('jv-has-player');
    updateLayoutLinks();
    const share = new URL(cfg.page_url, location.href);
    share.searchParams.set('player', player);
    if (year) share.searchParams.set('year', year);
    if (cfg.layout_explicit) share.searchParams.set('layout', cfg.layout);
    try { history.replaceState(null, '', share.pathname + share.search); } catch (e) { /* ignore */ }

    if (state.controller) { state.controller.destroy(); state.controller = null; }
    $all('app').forEach((el) => { el.hidden = false; });
    setStatus('loading');

    let payload;
    try {
        const url = new URL(cfg.api_url, location.href);
        url.searchParams.set('player', player);
        if (year) url.searchParams.set('year', year);
        const r = await fetch(url, { signal: state.fetchAbort.signal, headers: { Accept: 'application/json' } });
        payload = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(payload.error || `The journey could not be loaded (${r.status}).`);
    } catch (e) {
        if (e.name === 'AbortError' || token !== state.loadToken) return;
        $all('header').forEach((el) => { el.innerHTML = ''; });
        stage.hidden = true;
        setStatus('empty', `<p class="fs-5 mb-1">${e.message === 'Player not found.' ? 'Player not found.' : 'Something went wrong.'}</p>
            <small>${e.message === 'Player not found.' ? 'Try searching for another player.' : e.message}</small>`);
        return;
    }
    if (token !== state.loadToken) return;
    state.payload = payload;
    renderHeader(payload, cfg);
    renderYears(payload, (y) => load(state.player, y));

    if (!payload.journey_count) {
        stage.hidden = true;
        setStatus('empty', `<p class="fs-5 mb-1">No mapped tournaments found for this player${payload.selected_year ? ' in ' + payload.selected_year : ''}.</p>
            <small>Tournaments need to be geocoded (lat/lng) and not online to appear on the journey map.</small>`);
        return;
    }
    stage.hidden = false;
    await startJourney(token);
}

async function startJourney(token) {
    const payload = state.payload;
    const points = payload.journey.concat(state.home ? [state.home] : []);
    if (!state.jmap) {
        state.jmap = new JourneyMap($one('map'), cfg, {
            onVenueClick: venueClick,
            onVenueHover: (key) => { if (state.controller) state.controller.venueHovered(key); },
        });
        state.jmap.threeD = state.threeD;
        state.jmap.cameraMode = state.camera;
    }
    const mode = await state.jmap.chooseMode(points);
    if (token !== state.loadToken) return;
    // Journeys that cross an ocean start on the globe, unless the visitor chose.
    if (!state.globeChosen) {
        state.globe = points.some((p) => points.some((q) => haversineMiles(p, q) > 3000));
        showMapOptions();
    }
    state.jmap.globe = state.globe;
    if (state.jmap.map) state.jmap.setGlobe(state.globe);
    await state.jmap.ensure(mode, state.theme);
    if (token !== state.loadToken) return;
    state.jmap.resize();
    applyPadding();
    setStatus('ready');
    document.body.dataset.basemap = mode;
    if (state.controller) state.controller.destroy();
    state.controller = new JourneyController({
        payload, cfg, jmap: state.jmap, layout: state.layout, home: state.home, speed: state.speed,
        onSpeed: (s) => { state.speed = s; store.set('speed', s); },
    });
    applyPadding();                 // the chapter bar now exists and takes room at the top
    state.controller.start();
}

// Clicking a venue: go to its first event, or to the next one there if you're on it.
function venueClick(key) {
    const c = state.controller;
    if (!c) return;
    const g = c.groups.get(key);
    if (!g) return;
    const at = g.events.indexOf(c.lastStop);
    c.jumpToStop(at >= 0 ? g.events[(at + 1) % g.events.length] : g.events[0]);
}

// --- Player search (HTMX dropdown calls selectPlayer) ------------------------------

window.selectPlayer = function (num, id, name) {
    document.getElementById('jv-search').value = name;
    document.getElementById('jv-search-dropdown').innerHTML = '';
    load(id, null);
};
document.addEventListener('click', (e) => {
    const dd = document.getElementById('jv-search-dropdown');
    if (dd && !e.target.closest('.jv-search-wrap')) dd.innerHTML = '';
}, { signal: pageSignal });

// --- Home base (session only) ------------------------------------------------------

function setHomeStatus(msg, kind) {
    const el = document.getElementById('jv-home-status');
    el.textContent = msg;
    el.className = 'jv-home-status' + (kind ? ' ' + kind : '');
}
function showHome() {
    document.getElementById('jv-home-clear').hidden = !state.home;
    if (state.home) {
        const short = (state.home.label || '').split(',').slice(0, 2).join(',').trim() || 'Zip ' + state.home.zip;
        setHomeStatus('Home: ' + short, 'ok');
        document.getElementById('jv-home-zip').value = state.home.zip || '';
    }
}
function homeChanged() {
    session.set('home', state.home);
    showHome();
    if (state.payload && state.payload.journey_count) startJourney(++state.loadToken);
}
async function applyHomeZip() {
    const zip = (document.getElementById('jv-home-zip').value || '').trim();
    if (!zip) { setHomeStatus('Enter a zip code first.', 'err'); return; }
    setHomeStatus('Locating ' + zip + '…');
    try {
        const r = await fetch(cfg.geocode_url + '?zip=' + encodeURIComponent(zip));
        const d = await r.json();
        if (!d.ok) { setHomeStatus(d.error || 'Could not find that zip.', 'err'); return; }
        state.home = { lat: d.lat, lng: d.lng, label: d.label, zip: d.zip };
        homeChanged();
    } catch (e) {
        setHomeStatus('Network error while geocoding. Try again.', 'err');
    }
}
document.getElementById('jv-home-set').addEventListener('click', applyHomeZip, { signal: pageSignal });
document.getElementById('jv-home-zip').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); applyHomeZip(); }
}, { signal: pageSignal });
document.getElementById('jv-home-clear').addEventListener('click', () => {
    state.home = null;
    document.getElementById('jv-home-zip').value = '';
    setHomeStatus('');
    homeChanged();
}, { signal: pageSignal });

// --- Map options -------------------------------------------------------------------

function showMapOptions() {
    document.querySelectorAll('[data-theme]').forEach((b) => {
        b.classList.toggle('active', b.dataset.theme === state.theme);
        b.setAttribute('aria-pressed', b.dataset.theme === state.theme);
    });
    document.querySelectorAll('[data-j="globe"]').forEach((b) => {
        b.classList.toggle('active', state.globe);
        b.setAttribute('aria-pressed', state.globe);
    });
    document.querySelectorAll('[data-camera]').forEach((b) => {
        b.classList.toggle('active', b.dataset.camera === state.camera);
        b.setAttribute('aria-pressed', b.dataset.camera === state.camera);
    });
    document.querySelectorAll('[data-j="threed"]').forEach((b) => {
        b.classList.toggle('active', state.threeD);
        b.setAttribute('aria-checked', state.threeD);
    });
}
document.querySelectorAll('[data-theme]').forEach((b) => b.addEventListener('click', async () => {
    state.theme = b.dataset.theme;
    store.set('theme', state.theme);
    showMapOptions();
    if (state.jmap) await state.jmap.setTheme(state.theme);
}, { signal: pageSignal }));
document.querySelectorAll('[data-j="globe"]').forEach((b) => b.addEventListener('click', () => {
    state.globe = !state.globe;
    state.globeChosen = true;
    showMapOptions();
    if (state.jmap) state.jmap.setGlobe(state.globe);
}, { signal: pageSignal }));
document.querySelectorAll('[data-camera]').forEach((b) => b.addEventListener('click', () => {
    state.camera = b.dataset.camera;
    store.set('camera', state.camera);
    showMapOptions();
    if (state.jmap) state.jmap.setCameraMode(state.camera);
}, { signal: pageSignal }));
document.querySelectorAll('[data-j="threed"]').forEach((b) => b.addEventListener('click', () => {
    state.threeD = !state.threeD;
    store.set('threeD', state.threeD);
    showMapOptions();
    if (state.jmap) state.jmap.set3D(state.threeD);
}, { signal: pageSignal }));

let resizeTimer = null;
window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(applyPadding, 120);
}, { signal: pageSignal });

// --- Start -------------------------------------------------------------------------

(async function main() {
    showHome();
    showMapOptions();
    updateLayoutLinks();
    await initLayout();
    if (cfg.initial_player) {
        const name = document.getElementById('jv-search').dataset.initialName;
        if (name) document.getElementById('jv-search').value = name;
        load(cfg.initial_player, cfg.initial_year);
    }
}());

// Exposed for debugging in the console and for tests driving the page.
window.journeyV2 = { state, load };
