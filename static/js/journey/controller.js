// One journey being played: route, playback, animation loop and controls.
// A new controller is made for every load (player, year or home base change) and
// destroy() removes everything it added: timers, animation frame, listeners
// (all registered with one AbortController), chart and map layers' state.
import {
    HOME_DWELL_RATIO, SPEED_MS, TRAVEL_RATIO, buildRoute, cumulativeStats, easeInOutCubic, groupVenues, legMiles, locKey,
} from './core.js';
import { $all, EventList, InfoPanel, StatCards, setText } from './ui.js';
import { createTimeline } from './timeline.js';

export class JourneyController {
    constructor({ payload, cfg, jmap, layout, home, speed, onSpeed }) {
        this.payload = payload;
        this.data = payload.journey;
        this.cfg = cfg;
        this.jmap = jmap;
        this.layout = layout;
        this.speed = speed || 2;
        this.onSpeed = onSpeed;
        this.abort = new AbortController();
        this.timer = null;
        this.raf = null;
        this.playing = false;
        this.routePos = 0;
        this.lastStop = 0;
        this.destroyed = false;

        this.groups = groupVenues(this.data);
        this.stats = cumulativeStats(this.data);
        this.route = buildRoute(this.data, home);

        const signal = this.abort.signal;
        const jump = (i) => this.jumpToStop(i);
        this.cards = new StatCards(payload, this.stats);
        this.panel = new InfoPanel(payload, cfg, this.groups, { onJump: jump });
        this.list = new EventList(payload, { onJump: jump, signal });
        this.timelines = $all('timeline').map((host) => createTimeline(host, {
            data: this.data, eloOn: payload.elo_enabled, compact: host.dataset.compact === '1', signal,
            onPreview: (i) => setText('index', i + 1),
            onCommit: jump,
        }));
        setText('total', this.data.length);
        this._bindControls(signal);
    }

    start() {
        const j = this.jmap;
        j.setJourney(this.data, this.groups);
        j.setRoute(this.route);
        j.fitAll(this.data.concat(this.route.home ? [this.route.home] : []));
        const first = this.route.nodes[0];
        j.placeMarker([first.lng, first.lat]);
        this._arrive(this.route.stopRouteIdx[0]);
        this.routePos = this.route.homeMode ? 0 : this.route.stopRouteIdx[0];
    }

    // --- Controls -------------------------------------------------------------------

    _bindControls(signal) {
        const on = (name, fn) => $all(name).forEach((el) => el.addEventListener('click', fn, { signal }));
        on('prev', () => this.jumpToStop(this.lastStop - 1));
        on('next', () => this.jumpToStop(this.lastStop + 1));
        on('play', () => (this.playing ? this.pause() : this.play()));
        document.querySelectorAll('[data-speed]').forEach((b) => {
            b.addEventListener('click', () => this.setSpeed(+b.dataset.speed), { signal });
        });
        this._showSpeed();
        this._showPlaying();

        // Keyboard: Space play/pause, Left/Right previous/next event.
        document.addEventListener('keydown', (e) => {
            if (e.ctrlKey || e.metaKey || e.altKey) return;
            const t = e.target;
            const tag = t && t.tagName;
            if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (t && t.isContentEditable)) return;
            if (e.key === ' ') {
                if (tag === 'BUTTON' || tag === 'A') return;      // a focused button handles Space itself
                e.preventDefault();
                this.playing ? this.pause() : this.play();
            } else if (e.key === 'ArrowRight') { e.preventDefault(); this.jumpToStop(this.lastStop + 1); }
            else if (e.key === 'ArrowLeft') { e.preventDefault(); this.jumpToStop(this.lastStop - 1); }
        }, { signal });
    }

    setSpeed(s) {
        this.speed = s;
        if (this.onSpeed) this.onSpeed(s);
        this._showSpeed();
        if (this.playing) { this.pause(); this.play(); }
    }

    _showSpeed() {
        document.querySelectorAll('[data-speed]').forEach((b) => {
            const active = +b.dataset.speed === this.speed;
            b.classList.toggle('active', active);
            b.setAttribute('aria-pressed', active);
        });
    }

    _showPlaying() {
        $all('play').forEach((b) => {
            b.innerHTML = this.playing
                ? '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>'
                : '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.5v13a1 1 0 0 0 1.5.86l10.5-6.5a1 1 0 0 0 0-1.72L9.5 4.64A1 1 0 0 0 8 5.5z"/></svg>';
            b.setAttribute('aria-label', this.playing ? 'Pause (Space)' : 'Play (Space)');
            b.title = this.playing ? 'Pause (Space)' : 'Play (Space)';
            b.classList.toggle('is-playing', this.playing);
        });
    }

    // --- Playback -------------------------------------------------------------------

    play() {
        if (this.playing || this.destroyed) return;
        if (this.routePos >= this.route.nodes.length - 1) this._goTo(0, false);   // replay from the start
        this.playing = true;
        this._showPlaying();
        this._advance();
    }

    pause() {
        this.playing = false;
        clearTimeout(this.timer);
        this.timer = null;
        this._showPlaying();
    }

    _advance() {
        if (!this.playing) return;
        if (this.routePos >= this.route.nodes.length - 1) { this.pause(); return; }
        const cycle = SPEED_MS[this.speed];
        const travel = cycle * TRAVEL_RATIO;
        const next = this.route.nodes[this.routePos + 1];
        const dwell = next.kind === 'home' ? cycle * HOME_DWELL_RATIO : cycle * (1 - TRAVEL_RATIO);
        this._goTo(this.routePos + 1, true, { travel, dwell });
        this.timer = setTimeout(() => this._advance(), travel + dwell);
    }

    // Snap straight to an event (list, venue, slider, prev/next, keys).
    jumpToStop(i) {
        this.pause();
        if (i < 0 || i >= this.data.length) return;
        this._goTo(this.route.stopRouteIdx[i], false);
    }

    _goTo(ri, animate, timing) {
        if (ri < 0 || ri >= this.route.nodes.length) return;
        const prev = this.routePos;
        this.routePos = ri;
        cancelAnimationFrame(this.raf);
        this.raf = null;
        if (animate && ri - prev === 1) {
            this._arrive(ri);                  // panel shows the destination for the whole leg
            this._animateLeg(prev, ri, timing.travel, timing.dwell);
        } else {
            const n = this.route.nodes[ri];
            this.jmap.endLeg();
            this.jmap.setDone(ri);
            this.jmap.placeMarker([n.lng, n.lat]);
            this.jmap.focus(n);
            this._arrive(ri);
        }
    }

    _animateLeg(fromRi, toRi, travelMs, dwellMs) {
        const j = this.jmap;
        const to = this.route.nodes[toRi];
        const coords = this.route.legs[toRi];
        j.setDone(fromRi);
        j.startLeg(toRi);
        const wide = j.travel(coords, to, travelMs);
        const stopIdx = to.kind === 'stop' ? to.stopIdx : null;
        let start = null;        // set on the first frame so a late first paint doesn't skip ahead
        const frame = (now) => {
            if (this.destroyed) return;
            if (start === null) start = now;
            const t = Math.min(1, (now - start) / travelMs);
            const eased = easeInOutCubic(t);
            j.updateLeg(eased);
            if (stopIdx !== null) this.timelines.forEach((tl) => tl.setProgress(stopIdx, eased));
            if (t < 1) {
                this.raf = requestAnimationFrame(frame);
                return;
            }
            this.raf = null;
            j.setDone(toRi);
            j.endLeg();
            j.placeMarker(coords[coords.length - 1]);
            if (wide && to.kind === 'stop') j.arrive(coords[coords.length - 1], Math.max(250, Math.min(700, dwellMs * 0.9)));
        };
        this.raf = requestAnimationFrame(frame);
    }

    // Update every panel for the event at route node ri (home nodes keep the last event).
    _arrive(ri) {
        const n = this.route.nodes[ri];
        if (n.kind !== 'stop') return;
        const i = n.stopIdx;
        this.lastStop = i;
        this.cards.update(i, this.route.cum[ri]);
        this.panel.update(i, {
            legLabel: this.route.homeMode ? 'Round Trip' : 'Leg Distance',
            legMiles: legMiles(this.route, this.data, i),
        });
        this.list.highlight(i);
        this.timelines.forEach((tl) => tl.setIndex(i));
        this.jmap.setCurrentVenue(locKey(this.data[i]));
        setText('index', i + 1);
        $all('prev').forEach((b) => { b.disabled = i === 0; });
        $all('next').forEach((b) => { b.disabled = i === this.data.length - 1; });
        if (this.layout && this.layout.onEvent) this.layout.onEvent(i);
    }

    destroy() {
        this.destroyed = true;
        this.pause();
        cancelAnimationFrame(this.raf);
        this.raf = null;
        this.abort.abort();
        this.timelines.forEach((tl) => tl.destroy());
        this.timelines = [];
        if (this.jmap) { this.jmap.stopCamera(); this.jmap.endLeg(); }
    }
}
