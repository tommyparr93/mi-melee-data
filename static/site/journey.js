/* The Journey page: one player's events on a map, with playback.
   The engine in static/js/journey/ (shared with the old page) draws the map and runs the playback.
   This file draws everything around it and keeps it all at the same event. */
import { JourneyMap } from '../js/journey/map.js';
import { JourneyController } from '../js/journey/controller.js';
import { bestPrBefore, cumulativeStats, escapeHtml as esc, fillUrl, haversineMiles, legMiles, locKey, ordinal, prSeasonFor } from '../js/journey/core.js';

const $ = id => document.getElementById(id);
const $$ = (selector, el = document) => [...el.querySelectorAll(selector)];
const cfg = JSON.parse($('journey-config').textContent);
const page = $('jl'), FIRST_ROWS = 20, FIRST_TOWNS = 6;
const small = () => matchMedia('(max-width: 960px)').matches, over = () => !matchMedia('(max-width: 1180px)').matches;
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;

/* Choices kept in this browser, under the same names as the old page. */
const keep = {
  get(k, d) { try { const v = localStorage.getItem('journey.' + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem('journey.' + k, JSON.stringify(v)); } catch (e) { /* private window */ } },
};
const session = {   // the home zip is forgotten when the tab closes
  get() { try { return JSON.parse(sessionStorage.getItem('journey.home')); } catch (e) { return null; } },
  set(v) { try { v ? sessionStorage.setItem('journey.home', JSON.stringify(v)) : sessionStorage.removeItem('journey.home'); } catch (e) { /* private window */ } },
};

/* --- words --- */
const num = n => Math.round(n).toLocaleString('en-US');
const many = (n, word) => `${num(n)} ${word}${n === 1 ? '' : 's'}`;
const date = iso => (iso ? new Date(iso + 'T12:00').toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' }) : 'No date');
const day = iso => (iso ? new Date(iso + 'T12:00').toLocaleDateString('en-US', { month: 'short', day: 'numeric' }) : 'No date');
const link = (url, id, text, cls = 'name') => `<a class="${cls}" href="${esc(fillUrl(url, id))}">${esc(text)}</a>`;
const place = n => (n ? `<span class="place" data-place="${n}">${ordinal(n)}</span>` : '<span class="muted">–</span>');
const art = (e, size) => (e.image ? `<img class="art ${size}" src="${esc(e.image)}" alt="" loading="lazy">` : `<span class="art art-none ${size}" aria-hidden="true">${esc(e.initials)}</span>`);
const delta = d => {    // the same pill as the server's |delta
  if (d == null) return '';
  const n = Math.round(d), [kind, arrow, word] = n > 0 ? ['up', '▲', 'gained'] : n < 0 ? ['down', '▼', 'lost'] : ['flat', '', 'no change'];
  return `<span class="delta ${kind}"><i aria-hidden="true">${arrow}</i><span class="sr">${word} </span><b>${Math.abs(n)}</b></span>`;
};

/* --- the player's history --- */
let all = [], seasons = [], hasReplays = false;             // everything, as the server sent it
let events = [], towns = [], moments = [], stats = null;    // what is on the map now (one year, or all)
let year = '', town = '', words = '', home = session.get(), rowsShown = FIRST_ROWS, townsAll = false;
let run = null, by = '', opening = false;                   // the playback, and what moved it last

function prepare(list) {
  list.forEach(e => {
    e.year = (e.date || '').slice(0, 4);
    if (!e.city) {      // borrow the name of a town this player has been to right there
      const near = list.find(x => x.city && !x.lent && Math.abs(x.lat - e.lat) + Math.abs(x.lng - e.lng) < .08);
      if (near) { e.city = near.city; e.state = e.state || near.state; e.lent = true; }
    }
    // Region codes in Europe and Asia read like US states (Zaragoza, AR), so only the town is shown there.
    const code = e.lng < -30 ? e.state : '';
    e.town = e.city ? e.city + (code ? ', ' + code : '') : 'Town not recorded' + (code ? ', ' + code : '');
    e.key = e.city ? e.town : '';
    e.short = e.city && e.state === 'MI' ? e.city : e.town;
  });
  return list;
}

function townsOf(list) {
  const found = new Map();
  list.forEach((e, i) => {
    if (!e.key) return;
    if (!found.has(e.key)) found.set(e.key, { key: e.key, short: e.short, lat: e.lat, lng: e.lng, out: e.state !== 'MI', at: [] });
    found.get(e.key).at.push(i);
  });
  return [...found.values()].sort((a, b) => b.at.length - a.at.length);
}

/* Moments worth a picture, from the whole history. Each points at one event. */
function momentsOf(list) {
  const out = [], add = (title, e, note, tile) => e && out.push({ title, e, note, tile });
  const best = (rows, value) => rows.reduce((a, e) => (value(e) != null && (!a || value(e) > value(a)) ? e : a), null);
  const base = townsOf(list)[0], first = list[0];
  add('First event', first, first.placement ? `${ordinal(first.placement)} of ${num(first.entrant_count)}` : '');
  const away = list.findIndex(e => e.state && base && e.state !== 'MI' && !base.out);
  if (away > 0) add('First trip out of Michigan', list[away], esc(list[away].town));
  const win = list.find(e => e.placement === 1);
  add('First event win', win, win && many(win.entrant_count, 'player'));
  const far = base && best(list, e => haversineMiles(base, e));
  if (far && haversineMiles(base, far) > 60) add('Farthest trip', far, `${num(haversineMiles(base, far))} miles from ${esc(base.short)}`);
  const big = best(list, e => e.entrant_count);
  if (big && big.entrant_count >= 32) add('Biggest event', big, `${big.placement ? ordinal(big.placement) + ' of ' : ''}${many(big.entrant_count, 'player')}`);
  if (cfg.elo) {
    const upset = best(list.filter(e => (e.upsets || []).length), e => 1 - e.upsets[0].chance);
    if (upset) add('Biggest upset', upset, `Beat ${esc(upset.upsets[0].opp)} with a ${Math.round(upset.upsets[0].chance * 100)}% chance`);
    const peak = best(list, e => e.elo_after);
    if (peak && peak !== first) add('Highest Elo', peak, `${num(peak.elo_after)} Elo`);
    const gain = best(list.slice(10), e => (e.elo_delta > 0 ? e.elo_delta : null));    // ratings jump about in the first ten events
    if (gain) add('Best day', gain, `${delta(gain.elo_delta)} Elo`);
  }
  const ranked = seasons.filter(s => /^[1-9]\d*$/.test(s.rank) && s.start && s.end);
  const during = s => list.filter(e => e.date >= s.start && e.date <= s.end).at(-1);
  const top = ranked.reduce((a, s) => (!a || +s.rank < +a.rank ? s : a), null);
  if (ranked[0]) add('First power ranking', during(ranked[0]), esc(ranked[0].short), '#' + ranked[0].rank);
  if (top && top !== ranked[0] && +top.rank < +ranked[0].rank) add('Highest power ranking', during(top), esc(top.short), '#' + top.rank);
  return out;
}

/* --- the map: the shared engine in this site's colours --- */
const PAINT = {
  light: { trip: '#0f6a9c', faint: '#526470', win: '#0b6a4b', loss: '#a33f2c', even: '#526470', gold: '#d99a00', edge: '#ffffff' },
  dark: { trip: '#6cb8e6', faint: '#94a3b8', win: '#2fb183', loss: '#ee7b64', even: '#94a3b8', gold: '#fbbf24', edge: '#0b1220' },
};
class SiteMap extends JourneyMap {
  _onStyleLoad() {
    super._onStyleLoad();
    const c = PAINT[this.theme], state = k => ['boolean', ['feature-state', k], false];
    const balance = ['match', ['get', 'wl'], 'w', c.win, 'l', c.loss, c.even];
    const set = (layer, name, value) => this.map.getLayer(layer) && this.map.setPaintProperty(layer, name, value);
    const change = ['interpolate', ['linear'], ['coalesce', ['get', 'delta'], 0], -40, c.loss, -4, c.trip, 4, c.trip, 40, c.win];
    set('j-heat', 'heatmap-opacity', 0);    // the dots already show where they play
    set('j-legs-all', 'line-color', ['case', state('hl'), c.gold, c.faint]);
    set('j-legs-done', 'line-color', ['case', state('hl'), c.gold, ['get', 'toHome'], c.faint, change]);
    set('j-legs-done', 'line-width', ['interpolate', ['linear'], ['zoom'], 3, ['case', state('hl'), 3.5, 1.4], 10, ['case', state('hl'), 5, 2.6]]);
    set('j-legs-done', 'line-opacity', ['case', state('done'), ['case', state('hl'), 1, .55], 0]);
    set('j-venue-dots', 'circle-color', balance);
    set('j-venue-dots', 'circle-stroke-color', ['case', state('current'), c.gold, state('hover'), c.gold, ['get', 'won'], c.gold, c.edge]);
    set('j-columns', 'fill-extrusion-color', ['case', state('current'), c.gold, state('hover'), c.gold, balance]);
  }
}
// Until the map is there (or when it can't load) the playback talks to this instead.
const noMap = new Proxy({}, { get: (_, name) => (name === 'travel' ? () => 'local' : () => {}) });
const view = { jmap: null, ready: false, zooming: false, globe: false, globeChosen: false,
  theme: keep.get('theme', 'light'), towers: keep.get('threeD', false), camera: keep.get('camera', 'calm') };

/* The player's card lies over the map, so the camera keeps to the part beside it. */
function pad() {
  if (!view.ready) return;
  const card = $('who'), covered = over() && card.getClientRects().length ? card.offsetWidth + 24 : 0;
  view.jmap.map.setPadding({ top: 0, bottom: 0, right: 0, left: covered });
}
const say = (text, chip) => { const note = $('map-note'); note.hidden = !text; note.innerHTML = text || ''; note.classList.toggle('chip', !!chip); };

async function loadMap() {
  const points = events.concat(home ? [home] : []), first = !view.jmap;
  if (first) {
    view.jmap = new SiteMap($('map'), cfg, { onVenueClick: venueClick, onVenueHover: venueHover });
    view.jmap.threeD = view.towers; view.jmap.cameraMode = view.camera;
  }
  const slow = first && setTimeout(() => say('<b>The map is slow to load.</b><span>Everything else on the page works.</span>'), 9000);
  try {
    const mode = await view.jmap.chooseMode(points);
    if (!view.globeChosen) view.globe = points.some(p => haversineMiles(points[0], p) > 3000);    // trips over an ocean
    view.jmap.globe = view.globe; $('o-globe').checked = view.globe;
    if (view.jmap.map) view.jmap.setGlobe(view.globe);
    await view.jmap.ensure(mode, view.theme);
    clearTimeout(slow); page.classList.remove('no-map');
    say(cfg.map.mode === 'protomaps' && !view.jmap.header ? 'The street map couldn’t load. This is a plain one.' : '', true);
    if (first) view.jmap.map.on('movestart', () => { if (!view.zooming) $$('[data-zoom]').forEach(b => b.setAttribute('aria-pressed', false)); });
    view.ready = true; view.jmap.resize(); pad();
    return true;
  } catch (error) {
    clearTimeout(slow); console.warn('No map', error);
    view.jmap = null; view.ready = false; page.classList.add('no-map');
    say('<b>The map couldn’t load.</b><span>Everything else on the page works.</span>');
    return false;
  }
}

function zoomTo(which) {
  if (!view.ready) return;
  const list = which === 'mi' ? events.filter(e => e.state === 'MI') : events.concat(home ? [home] : []);
  if (run) run.pause();
  view.zooming = true; view.jmap.fitAll(list, { animate: !opening && !calm }); view.zooming = false;
  $$('[data-zoom]').forEach(b => b.setAttribute('aria-pressed', b.dataset.zoom === which));
}
// Clicking a town's dot opens an event there, and the next one on the next click.
function venueClick(key) {
  const spot = run && run.groups.get(key); if (!spot) return;
  const at = spot.events.indexOf(run.lastStop);
  run.jumpToStop(spot.events[(at + 1) % spot.events.length]);
}
function venueHover(key) {
  const spot = key && run ? run.groups.get(key) : null, on = new Set(spot ? spot.events.map(String) : []);
  $$('.trip', $('rows')).forEach(row => row.classList.toggle('lit', on.has(row.dataset.i)));
}

/* --- playback: the shared one, but it opens at the last event with every trip drawn --- */
class Playback extends JourneyController {
  constructor(jmap, speed) {
    super({ payload: { journey: events, elo_enabled: cfg.elo, pr_seasons: seasons }, cfg, jmap, home, speed,
      layout: { onEvent: i => { if (!opening) show(i); } }, onSpeed: s => keep.set('speed', s) });
    this.chapters = moments.map(m => ({ i: events.indexOf(m.e), kinds: [m.title === 'Farthest trip' ? 'trip' : ''], m })).filter(c => c.i >= 0).sort((a, b) => a.i - b.i);
    this.chapterAt = new Map(this.chapters.map((c, k) => [c.i, k]));
    this.timelines = [{ setIndex: slide, setProgress: (i, part) => slide(i, Math.max(0, i - 1 + part)), destroy() {} }];
  }
  start(at) {
    opening = true; super.start();
    const last = at === events.length - 1, spot = last ? this.route.nodes.length - 1 : this.route.stopRouteIdx[at], node = this.route.nodes[spot];
    this.routePos = spot; this.jmap.setDone(spot); this.jmap.placeMarker([node.lng, node.lat]);
    this._arrive(this.route.stopRouteIdx[at], { quiet: true });
    zoomTo('all'); opening = false; show(at);
  }
  play() { if (!this.playing) { clearFilters(); by = 'play'; } super.play(); }
  pause() { const was = this.playing; super.pause(); if (was) { by = ''; remember(); } }
}
