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
let all = [], seasons = [];                                  // everything, as the server sent it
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
    if (peak && peak !== first) add('Highest Elo', peak, `${Math.round(peak.elo_after)} Elo`);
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
const LAND = '#f8faf9', WATER = '#cfdfe9', PARK = '#e8f0e9';
class SiteMap extends JourneyMap {
  /* The street map comes in strong greens and blues: calmer ones let the trips stand out. */
  _style() {
    const style = super._style(), drawn = this.mode === 'fallback';
    if (this.theme === 'dark') return style;
    const fills = drawn ? { bg: WATER, world: '#eef2f3', lakes: WATER, states: LAND } : { background: WATER, earth: LAND, water: WATER, landuse_park: PARK, landuse_urban_green: PARK };
    style.layers = style.layers.filter(l => l.id !== 'landcover').map(l => (fills[l.id] ? { ...l, paint: { ...l.paint, [l.type === 'background' ? 'background-color' : 'fill-color']: fills[l.id] } } : l));
    return style;
  }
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
    set('j-legs-done', 'line-opacity', ['case', state('done'), ['case', state('hl'), 1, .42], 0]);
    set('j-venue-dots', 'circle-color', balance);
    set('j-venue-dots', 'circle-stroke-color', ['case', state('current'), c.gold, state('hover'), c.gold, ['get', 'won'], c.gold, c.edge]);
    set('j-venue-dots', 'circle-stroke-width', ['case', state('current'), 3, state('hover'), 3, ['get', 'won'], 2, 1.5]);
    if (this.map.getLayer('j-venue-count')) {     // numbers that would touch: the busier place keeps its own
      this.map.setLayoutProperty('j-venue-count', 'text-allow-overlap', false);
      this.map.setLayoutProperty('j-venue-count', 'text-ignore-placement', false);
      this.map.setLayoutProperty('j-venue-count', 'symbol-sort-key', ['-', 0, ['get', 'count']]);
    }
    set('j-columns', 'fill-extrusion-color', ['case', state('current'), c.gold, state('hover'), c.gold, balance]);
  }
}
// Until the map is there (or when it can't load) the playback talks to this instead.
const noMap = new Proxy({}, { get: (_, name) => (name === 'travel' ? () => 'local' : () => {}) });
const view = { jmap: null, ready: false, globe: false, globeChosen: false,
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
    if (first) view.jmap.map.on('movestart', event => { if (event.originalEvent) unpress(); });
    view.ready = true; view.jmap.resize(); pad();
    return true;
  } catch (error) {
    clearTimeout(slow); console.warn('No map', error);
    view.jmap = null; view.ready = false; page.classList.add('no-map');
    say('<b>The map couldn’t load.</b><span>Everything else on the page works.</span>');
    return false;
  }
}

const unpress = () => $$('[data-zoom]').forEach(b => b.setAttribute('aria-pressed', false));    // moved away from either view
function zoomTo(which) {
  if (!view.ready) return;
  const list = which === 'mi' ? events.filter(e => e.state === 'MI') : events.concat(home ? [home] : []);
  if (run) run.pause();
  view.jmap.fitAll(list, { animate: !opening && !calm });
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
  _goTo(...to) { unpress(); super._goTo(...to); }
  play() { if (!this.playing) { clearFilters(); by = 'play'; } super.play(); }
  pause() { const was = this.playing; super.pause(); if (was) { by = ''; remember(); } }
}

/* --- where we are: everything on the page that follows the current event --- */
function show(i) {
  const e = events[i], place_ = e.placement ? `${ordinal(e.placement)} of ${num(e.entrant_count)}` : '';
  $('cur').innerHTML = `<b>${link(cfg.event_url, e.tournament_id, e.name, '')}</b><small>${esc([e.town, date(e.date), place_].filter(Boolean).join(', '))}</small>`;
  $('n').textContent = i + 1; $('total').textContent = events.length;
  const range = $('range'); range.value = i; range.setAttribute('aria-valuetext', `${e.name}, ${date(e.date)}`);
  facts(i); card(i); markMoment(e); markTrip(i);
  clearTimeout(show.wait); if (!run || !run.playing) show.wait = setTimeout(remember, 250);
}

function facts(i) {
  const s = stats, best = bestPrBefore(seasons, events[i].date), row = (k, v) => (v ? `<div><dt>${k}</dt><dd>${v}</dd></div>` : '');
  $('facts').innerHTML = row('Events', num(i + 1)) + row('Record', `${num(s.wins[i])}–${num(s.losses[i])} <small>${many(s.sets[i], 'set')}</small>`)
    + row('Events won', s.twins[i] && num(s.twins[i])) + row('Highest rank', best && `#${esc(best.rank)} <small>${esc(best.short)}</small>`)
    + row('Opponents', num(s.opponents[i])) + row('Towns', num(s.towns[i])) + row('Miles', num(run ? run.route.cum[run.route.stopRouteIdx[i]] + (home ? run.route.tripMiles[i] / 2 : 0) : 0))
    + row('Farthest', esc(s.far[i]));
  const elo = $('elo'); if (elo) { elo.hidden = s.elo[i] == null; elo.innerHTML = `${Math.round(s.elo[i] || 0)} <small class="muted">Elo</small>`; }
}

const opened = { sets: false, here: false };
function card(i) {
  const e = events[i], box = $('now'), miles = run ? legMiles(run.route, events, i) : 0, rank = prSeasonFor(seasons, e.date);
  const fact = (k, v) => (v ? `<div><dt>${k}</dt><dd>${v}</dd></div>` : '');
  const label = rank && (/^\d+$/.test(rank.rank) ? '#' + rank.rank : rank.rank);
  const beat = cfg.elo
    ? (e.upsets || []).map(u => `<li>Beat ${person(u.opp_id, u.opp)} with a ${Math.round(u.chance * 100)}% chance ${delta(u.delta)}</li>`)
      .concat(e.elo_outperformed ? `<li>Won ${e.elo_rated_wins} of ${many(e.elo_rated_sets, 'set')}. Elo expected ${e.elo_expected_wins.toFixed(1)}.</li>` : [])
    : (e.pr_wins || []).map(w => `<li>Beat ${person(w.opp_id, w.opp)}, #${w.rank} in ${esc(w.season)}</li>`);
  const others = run ? run.groups.get(locKey(e)).events : [i];
  box.hidden = false;
  box.innerHTML = `${art(e, '')}<div><h2>${link(cfg.event_url, e.tournament_id, e.name, '')}</h2><p>${esc(e.town)}, ${date(e.date)}</p></div>
    <dl class="now-f">${fact('Place', e.placement ? `${place(e.placement)} of ${num(e.entrant_count)}` : e.entrant_count ? many(e.entrant_count, 'player') : '')}${fact('Record', `${e.wins}–${e.losses}`)}
      ${cfg.elo && e.elo_after != null ? fact('Elo', `${Math.round(e.elo_before)} to ${Math.round(e.elo_after)}${delta(e.elo_delta)}`) : ''}
      ${rank ? fact('Ranked then', `${link(cfg.season_url, rank.season_id, label, '')}, ${esc(rank.short)}`) : ''}
      ${fact(home ? 'Round trip' : 'From the last event', i || home ? `${many(miles, 'mile')}` : '')}</dl>
    ${beat.length ? `<ul class="odds">${beat.join('')}</ul>` : ''}
    <details data-keep="sets"${opened.sets ? ' open' : ''}><summary>Sets (${e.sets.length})</summary>${e.sets.map(setRow).join('')}</details>
    ${others.length > 1 ? `<details data-keep="here"${opened.here ? ' open' : ''}><summary>All ${others.length} events at this place</summary>${herePart(others, i, FIRST_ROWS)}</details>` : ''}`;
  $$('details', box).forEach(d => d.addEventListener('toggle', () => { opened[d.dataset.keep] = d.open; }));
}
const person = (id, name) => (id ? link(cfg.player_url, id, name) : esc(name));
const setRow = s => `<div class="js ${s.result === 'W' ? 'won' : s.result === 'L' ? 'lost' : ''}"><span class="set-res">${s.result || '–'}</span><span>${person(s.opp_id, s.opp)}<small>${esc(s.round)}</small></span><span>${s.has_replay && s.replay_url ? `<a href="${esc(s.replay_url)}" aria-label="Watch the set against ${esc(s.opp)}">Watch</a>` : ''}</span><b>${s.ms == null || s.os == null ? '' : `${s.ms}–${s.os}`}</b></div>`;
const herePart = (list, i, most) => [...list].reverse().slice(0, most).map(k => `<button type="button" class="here" data-go="${k}"${k === i ? ' aria-current="true"' : ''}><span class="muted">${date(events[k].date)}</span><b>${esc(events[k].name)}</b><span>${events[k].wins}–${events[k].losses}</span></button>`).join('')
  + (list.length > most ? `<button type="button" class="showall" data-more-here>Show all ${list.length}</button>` : '');
$('now').addEventListener('click', event => {
  const go = event.target.closest('[data-go]');
  if (go) run.jumpToStop(+go.dataset.go);
  if (event.target.closest('[data-more-here]')) { const d = event.target.closest('details'); $$('.here, .showall', d).forEach(b => b.remove()); d.insertAdjacentHTML('beforeend', herePart(run.groups.get(locKey(events[run.lastStop])).events, run.lastStop, Infinity)); }
});

/* --- the trip log --- */
const tripRow = (e, i) => `<button type="button" class="trip" data-i="${i}">${art(e, '')}<span class="grow"><b>${esc(e.name)}</b><small>${day(e.date)}, ${esc(e.short)}</small></span><span class="r">${cfg.elo ? place(e.placement) : `${e.wins}–${e.losses}`}</span><span class="r">${cfg.elo ? delta(e.elo_delta) : place(e.placement)}</span></button>`;
function log() {
  const find = words.trim().toLowerCase(), rows = $('rows'), kept = [];
  events.forEach((e, i) => { if ((!town || e.key === town) && (!find || `${e.name} ${e.town}`.toLowerCase().includes(find))) kept.unshift(i); });
  const most = small() ? rowsShown : kept.length, count = {}; let last = null, html = '';
  kept.forEach(i => { count[events[i].year] = (count[events[i].year] || 0) + 1; });
  kept.slice(0, most).forEach(i => {
    const e = events[i];
    if (e.year !== last) { html += `<h3 class="yh">${e.year || 'No date'} <span>${many(count[e.year], 'event')}</span></h3>`; last = e.year; }
    html += tripRow(e, i);
  });
  if (kept.length > most) html += '<button type="button" class="showall" data-more-trips>Show more</button>';
  rows.innerHTML = html || '<p class="empty">No events match.</p>';
  if (run) markTrip(run.lastStop);
}
function markTrip(i) {
  const rows = $('rows'), old = rows.querySelector('[aria-current]'), row = rows.querySelector(`[data-i="${i}"]`);
  if (old) old.removeAttribute('aria-current');
  if (!row) return;
  row.setAttribute('aria-current', 'true');
  if (small() || by === 'row') return;    // on a phone the page itself is the log, so it stays where the reader is
  const at = row.offsetTop, h = rows.clientHeight;
  if (by === 'play' || at < rows.scrollTop + 40 || at + 60 > rows.scrollTop + h) rows.scrollTop = i === events.length - 1 ? 0 : at - h / 2 + 28;
}

/* --- big moments and towns --- */
function drawMoments() {
  const on = moments.filter(m => events.includes(m.e));
  $('moments').hidden = !on.length;
  $('ms').innerHTML = on.map(m => `<button type="button" class="m" data-m="${moments.indexOf(m)}">${m.tile ? `<span class="art art-none rank">${esc(m.tile)}</span>` : art(m.e, '')}<span class="grow"><b>${m.title}</b><span class="nm">${m.tile ? m.note : esc(m.e.name)}</span><span class="n2">${date(m.e.date)}${m.tile || !m.note ? '' : `, ${m.note}`}</span></span></button>`).join('');
}
function markMoment(e) {
  $$('.m', $('ms')).forEach(b => (moments[b.dataset.m].e === e ? b.setAttribute('aria-current', 'true') : b.removeAttribute('aria-current')));
  const hit = by === 'play' && moments.filter(m => m.e === e), toast = $('toast');
  if (!hit || !hit.length) { if (by !== 'play') toast.hidden = true; return; }
  toast.innerHTML = hit.map(m => `<b>${m.title}</b><span>${m.note}</span>`).join(''); toast.hidden = false;
  clearTimeout(markMoment.wait); markMoment.wait = setTimeout(() => { toast.hidden = true; }, 3800);
}
$('ms').addEventListener('click', event => {
  const b = event.target.closest('[data-m]'); if (!b) return;
  clearFilters();
  run.jumpToChapter(run.chapters.findIndex(c => c.i === events.indexOf(moments[b.dataset.m].e)));
  if (!small()) document.querySelector('.mapc').scrollIntoView({ block: 'start', behavior: calm ? 'auto' : 'smooth' });
});

function drawTowns() {
  const list = townsAll ? towns : towns.slice(0, FIRST_TOWNS), base = home || towns[0];
  $('tcard').hidden = !towns.length;
  $('from').textContent = home ? 'Miles from home' : towns[0] ? `Miles from ${towns[0].short}` : 'Miles away';
  $('tb').innerHTML = list.map(t => {
    const there = t.at.map(i => events[i]), best = Math.min(...there.map(e => e.placement || Infinity)), miles = haversineMiles(base, t);
    return `<tr data-k="${esc(t.key)}" aria-selected="${t.key === town}"><td><button type="button">${esc(t.short)}</button></td><td class="r"><b>${there.length}</b></td><td class="r">${there.reduce((n, e) => n + e.wins, 0)}–${there.reduce((n, e) => n + e.losses, 0)}</td><td class="r">${miles < 1 ? '–' : num(miles)}</td><td class="r hide-s">${place(best < Infinity ? best : 0)}</td><td class="r hide-s muted">${date(there.at(-1).date)}</td></tr>`;
  }).join('');
  $('tm').hidden = towns.length <= list.length; $('tm').textContent = `Show all ${towns.length}`;
}
$('tm').addEventListener('click', () => { townsAll = true; drawTowns(); });
$('tb').addEventListener('click', event => {
  const row = event.target.closest('tr'); if (!row) return;
  const key = row.dataset.k; pickTown(town === key ? '' : key);
  const again = $$('tr', $('tb')).find(r => r.dataset.k === key); if (event.detail === 0 && again) again.querySelector('button').focus();
});
/* A picked town narrows the log, and its trips light up on the map. */
function pickTown(key) {
  town = key; rowsShown = FIRST_ROWS; $('ft').value = key; by = ''; log(); drawTowns();
  if (run) run.pause();
  if (!view.ready) return;
  const t = towns.find(x => x.key === key), spot = t && events[t.at[0]];
  view.jmap.setHover(spot ? locKey(spot) : null, false); if (spot) view.jmap.focus(spot);
}
function clearFilters() {
  if (!town && !words) return;
  words = $('find').value = ''; town = $('ft').value = ''; if (view.ready) view.jmap.setHover(null, false); log(); drawTowns();
}

/* --- the play bar: a slider with the Elo line above it --- */
const line = { points: [], done: null };
function drawBar() {
  const last = events.length - 1, range = $('range'), marks = []; range.max = last; range.disabled = !last;
  events.forEach((e, i) => { if (!marks.length || marks.at(-1)[0] !== e.year) marks.push([e.year, last ? i / last : 1]); });
  $('years').innerHTML = marks.map(m => `<span style="--f:${m[1]}">${m[0]}</span>`).join('');
  tidyYears();
  line.points = []; $('line').innerHTML = '';
  if (!cfg.elo || last < 1) return;
  let now = (events.find(e => e.elo_before != null) || {}).elo_before; if (now == null) return;
  const v = events.map(e => (now = e.elo_after ?? now)), lo = Math.min(...v), hi = Math.max(...v);
  line.points = v.map((y, i) => [i / last * 100, 96 - (y - lo) / (hi - lo || 1) * 92]);
  const path = line.points.map((p, i) => `${i ? 'L' : 'M'}${p[0].toFixed(2)} ${p[1].toFixed(1)}`).join('');
  $('line').innerHTML = `<svg viewBox="0 0 100 100" preserveAspectRatio="none"><path class="rest" d="${path}"/><path class="done"/></svg>${line.points.map((p, i) => (events[i].elo_key_win ? `<i title="One of the hardest event wins" style="left:${p[0]}%;top:${p[1]}%"></i>` : '')).join('')}<i class="dot"></i>`;
}
function tidyYears() {    // drop the years that would touch
  let end = -99; const w = $('years').clientWidth;
  $$('span', $('years')).forEach(s => { const x = parseFloat(s.style.getPropertyValue('--f')) * w, fits = x - end > 42; s.style.visibility = fits ? '' : 'hidden'; if (fits) end = x; });
}
function slide(i, at = i) {
  const last = events.length - 1; $('range').style.setProperty('--f', last ? at / last : 1);
  if (!line.points.length) return;
  const a = Math.floor(at), b = Math.min(last, a + 1), p = line.points[a], q = line.points[b], x = p[0] + (q[0] - p[0]) * (at - a), y = p[1] + (q[1] - p[1]) * (at - a);
  $('line').querySelector('.done').setAttribute('d', line.points.slice(0, a + 1).map((c, k) => `${k ? 'L' : 'M'}${c[0].toFixed(2)} ${c[1].toFixed(1)}`).join('') + `L${x.toFixed(2)} ${y.toFixed(1)}`);
  const dot = $('line').querySelector('.dot'); dot.style.left = x + '%'; dot.style.top = y + '%';
}
$('range').addEventListener('input', event => { by = ''; run.jumpToStop(+event.target.value); });
$('line').addEventListener('pointerdown', event => { $('line').setPointerCapture(event.pointerId); drag(event); });
$('line').addEventListener('pointermove', event => { if ($('line').hasPointerCapture(event.pointerId)) drag(event); });
function drag(event) {
  const r = $('line').getBoundingClientRect(), i = Math.round(Math.min(1, Math.max(0, (event.clientX - r.left) / r.width)) * (events.length - 1));
  if (i !== run.lastStop) { by = ''; run.jumpToStop(i); }
}

/* --- controls beside the map --- */
$('rows').addEventListener('click', event => {
  if (event.target.closest('[data-more-trips]')) { const first = $$('.trip', $('rows')).length; rowsShown += FIRST_ROWS; log(); const next = $$('.trip', $('rows'))[first]; if (next) next.focus({ preventScroll: true }); return; }
  const row = event.target.closest('.trip'); if (row) { by = 'row'; run.jumpToStop(+row.dataset.i); }
});
// Up and down walk through the log, and the map follows.
$('rows').addEventListener('keydown', event => {
  if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
  const list = $$('.trip', $('rows')), next = list[list.indexOf(document.activeElement) + (event.key === 'ArrowDown' ? 1 : -1)];
  if (next) { event.preventDefault(); next.focus(); by = 'row'; run.jumpToStop(+next.dataset.i); }
});
// Pointing at a trip lights up its place and every trip to it.
let pointed = null;
const point = i => { if (i === pointed || !view.ready) return; pointed = i; const at = i ?? (town ? towns.find(t => t.key === town).at[0] : null); view.jmap.setHover(at == null ? null : locKey(events[at]), false); };
$('rows').addEventListener('mouseover', event => { const row = event.target.closest('.trip'); point(row ? +row.dataset.i : null); });
$('rows').addEventListener('mouseleave', () => point(null));

$('find').addEventListener('input', event => { words = event.target.value; rowsShown = FIRST_ROWS; log(); });
$('fy').addEventListener('change', event => { year = event.target.value; town = words = $('find').value = ''; open(null); });
$('ft').addEventListener('change', event => pickTown(event.target.value));
$$('[data-zoom]').forEach(b => b.addEventListener('click', () => zoomTo(b.dataset.zoom)));
['prev', 'next'].forEach(name => page.querySelector(`[data-j=${name}]`).addEventListener('click', () => { by = ''; }));
// The engine's keys (Space, arrows, [ ], O) must not take over a menu that has the focus.
document.body.addEventListener('keydown', event => { if (event.key === ' ' && event.target.closest('summary')) event.stopPropagation(); });

const pressCamera = () => $$('[data-camera]').forEach(b => b.setAttribute('aria-pressed', b.dataset.camera === view.camera));
$$('[data-camera]').forEach(b => b.addEventListener('click', () => { view.camera = b.dataset.camera; keep.set('camera', view.camera); pressCamera(); if (view.ready) view.jmap.setCameraMode(view.camera); }));
$('o-3d').addEventListener('change', event => { view.towers = event.target.checked; keep.set('threeD', view.towers); if (view.ready) view.jmap.set3D(view.towers); });
$('o-globe').addEventListener('change', event => { view.globe = event.target.checked; view.globeChosen = true; if (view.ready) view.jmap.setGlobe(view.globe); });
$('o-dark').addEventListener('change', event => { view.theme = event.target.checked ? 'dark' : 'light'; keep.set('theme', view.theme); if (view.ready) view.jmap.setTheme(view.theme); });
$('o-card').addEventListener('change', event => { page.classList.toggle('no-card', event.target.checked); pad(); });
function full(on) {
  document.documentElement.classList.toggle('full-map', on); $('o-full').setAttribute('aria-pressed', on); $('o-full').textContent = on ? 'Leave full screen' : 'Full screen';
  if (view.ready) { view.jmap.resize(); pad(); } tidyYears(); remember();
}
const isFull = () => document.documentElement.classList.contains('full-map');
$('o-full').addEventListener('click', () => { full(!isFull()); page.querySelector('.opt').open = false; });
document.addEventListener('keydown', event => { if (event.key === 'Escape' && isFull() && !page.querySelector('.opt[open]')) full(false); }, true);

/* --- the home zip: every event becomes a round trip from there --- */
function homeSay(text, bad) { $('home-s').textContent = text; $('home-s').classList.toggle('bad', !!bad); }
function showHome() { $('home-x').hidden = !home; if (home) { $('zip').value = home.zip || ''; homeSay((home.label || '').replace(/ \d+$/, '')); } }
function setHome(place_) { home = place_; session.set(home); if (!home) { $('zip').value = ''; homeSay(''); } showHome(); open(run ? run.lastStop : null); }
$('home').addEventListener('submit', async event => {
  event.preventDefault();
  const zip = $('zip').value.trim(); if (!zip) { homeSay('Enter a zip code first.', true); return; }
  homeSay('Looking it up…');
  try {
    const found = await (await fetch(`${cfg.zip_url}?zip=${encodeURIComponent(zip)}`)).json();
    if (found.ok) setHome({ lat: found.lat, lng: found.lng, label: found.label, zip: found.zip }); else homeSay(found.error || 'That zip code wasn’t found.', true);
  } catch (error) { homeSay('That didn’t work. Try again.', true); }
});
$('home-x').addEventListener('click', () => setHome(null));

/* --- open the history, or one year of it --- */
function remember() {    // the address always leads back to what is on screen
  if (!run) return;
  const to = new URL(cfg.page_url, location.href), at = run.lastStop;
  to.searchParams.set('player', cfg.player); if (year) to.searchParams.set('year', year);
  if (at !== events.length - 1) to.searchParams.set('at', events[at].tournament_id);
  if (isFull()) to.searchParams.set('layout', 'cinematic');
  history.replaceState(null, '', to);
}
function begin(at, jmap) { const speed = keep.get('speed', 2); if (run) run.destroy(); run = new Playback(jmap, speed); run.start(at); }
let turn = 0;
async function open(at) {
  const mine = ++turn;
  if (run) run.pause();
  events = year ? all.filter(e => e.year === year) : all; towns = townsOf(events); townsAll = false; rowsShown = FIRST_ROWS; by = '';
  stats = cumulativeStats(events); stats.towns = []; stats.far = [];
  const been = new Set(), base = home || towns[0]; let far = null;
  events.forEach((e, i) => { if (e.key) been.add(e.key); if (base && e.key && (!far || haversineMiles(base, e) > haversineMiles(base, far))) far = e; stats.towns[i] = been.size; stats.far[i] = far && haversineMiles(base, far) >= 1 ? far.short : ''; });
  $('ft').innerHTML = '<option value="">Every town</option>' + towns.map(t => `<option value="${esc(t.key)}">${esc(t.short)} (${t.at.length})</option>`).join('');
  $('zoom').hidden = !events.some(e => e.state !== 'MI') || !events.some(e => e.state === 'MI');
  drawMoments(); drawTowns(); drawBar(); log();
  at = at == null || at >= events.length ? events.length - 1 : at;
  begin(at, noMap);                               // the page works at once; the map joins when it has loaded
  if (await loadMap() && mine === turn) { const playing = run.playing; begin(run.lastStop, view.jmap); if (playing) run.play(); }
}
function empty(text) { const search = $('who').querySelector('.pickbox'); page.innerHTML = `<section class="card start"><h1>${text}</h1><p><a href="${esc(fillUrl(cfg.player_url, cfg.player))}">Player page</a></p></section>`; page.firstChild.append(search); page.style.display = 'block'; }

(async () => {
  page.classList.toggle('no-elo', !cfg.elo);
  $('o-3d').checked = view.towers; $('o-dark').checked = view.theme === 'dark'; pressCamera(); showHome();
  let data;
  try {
    const answer = await fetch(`${cfg.trips_url}?player=${cfg.player}`);
    if (!answer.ok) throw new Error(answer.status);
    data = await answer.json();
  } catch (error) { empty('This journey didn’t load. Reload the page to try again.'); return; }
  if (!data.journey.length) { empty('No events with a known place yet.'); return; }
  seasons = data.pr_seasons; all = prepare(data.journey); moments = momentsOf(all);
  const years = [...new Set(all.map(e => e.year).filter(Boolean))].reverse();
  $('fy').innerHTML += years.map(y => `<option value="${y}">${y} (${all.filter(e => e.year === y).length})</option>`).join('');
  if (years.includes(String(cfg.year))) year = $('fy').value = String(cfg.year);
  if (cfg.full) full(true);
  const list = year ? all.filter(e => e.year === year) : all, at = list.findIndex(e => e.tournament_id === cfg.at);
  open(at < 0 ? null : at);
  let wait; addEventListener('resize', () => { clearTimeout(wait); wait = setTimeout(() => { pad(); tidyYears(); }, 150); });
  matchMedia('(max-width: 960px)').addEventListener('change', log);
})();
