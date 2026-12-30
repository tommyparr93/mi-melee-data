// DOM rendering for the journey page. Every layout uses the same hooks:
// elements carry data-j="<name>", and all elements with a name are updated, so a
// layout may show the same value twice (e.g. the counter in cinematic mode).
import {
    bestPrBefore, escapeHtml, fillUrl, fmtDate, fmtDelta, fmtElo, fmtMiles, fmtMonth, fmtShort,
    locKey, ordinal, pct, placeOf, prSeasonFor, prTier,
} from './core.js';

export const $all = (name, root = document) => Array.from(root.querySelectorAll(`[data-j="${name}"]`));
export const $one = (name, root = document) => root.querySelector(`[data-j="${name}"]`);
export function setText(name, value) { $all(name).forEach((el) => { el.textContent = value; }); }
function setHtml(name, html) { $all(name).forEach((el) => { el.innerHTML = html; }); }
function show(name, on) { $all(name).forEach((el) => { el.hidden = !on; }); }
function pop(el) { el.classList.remove('pop'); void el.offsetWidth; el.classList.add('pop'); }
const deltaClass = (d) => (d == null || Math.round(d) === 0 ? 'even' : (d > 0 ? 'up' : 'down'));

// --- Header and years ------------------------------------------------------------

export function renderHeader(payload, cfg) {
    const p = payload.player;
    const n = payload.journey_count;
    const icon = p.char_icon ? `<img src="${escapeHtml(p.char_icon)}" alt="${escapeHtml(p.char_name || '')}" class="jv-char">` : '';
    const url = fillUrl(cfg.player_url, p.id);
    const sub = `${n} tournament${n === 1 ? '' : 's'} on the map` +
        (payload.selected_year ? ` in ${payload.selected_year} <span class="opacity-75">(of ${payload.total_journey_count} total)</span>` : '');
    setHtml('header', `${icon}<div class="jv-who"><h2 class="jv-name"><a href="${escapeHtml(url)}">${escapeHtml(p.name)}</a></h2>
        <div class="jv-sub">${sub}</div></div>`);
}

export function renderYears(payload, onPick) {
    const host = $one('years');
    if (!host) return;
    if (payload.years.length < 2) { host.innerHTML = ''; host.hidden = true; return; }
    host.hidden = false;
    const btn = (year, label, count) => `<button type="button" class="jv-year${(payload.selected_year || null) === year ? ' active' : ''}"
        data-year="${year || ''}" aria-pressed="${(payload.selected_year || null) === year}">${label} <small>${count}</small></button>`;
    host.innerHTML = '<span class="jv-year-label">Time frame</span>' + btn(null, 'All time', payload.total_journey_count) +
        payload.years.map((y) => btn(y.year, y.year, y.count)).join('');
    host.onclick = (e) => {
        const b = e.target.closest('.jv-year');
        if (b) onPick(b.dataset.year ? +b.dataset.year : null);
    };
}

// --- Stat cards --------------------------------------------------------------------

export class StatCards {
    constructor(payload, stats) {
        this.payload = payload;
        this.stats = stats;
        this.shownBestRank = null;
        this.shownTwins = 0;
        show('card-pr', false);
        show('card-twins', false);
        show('card-elo', !!payload.elo_enabled);
    }

    update(i, totalMiles) {
        const s = this.stats;
        const d = this.payload.journey[i];
        setText('total-miles', fmtMiles(totalMiles));
        setText('total-wins', s.wins[i]);
        setText('total-losses', s.losses[i]);
        setText('total-sets', s.sets[i].toLocaleString());
        setText('total-opponents', s.opponents[i].toLocaleString());
        setText('total-venues', s.venues[i].toLocaleString());

        // Tournament wins: hidden until the first win, pops each time it counts up.
        const tw = s.twins[i];
        $all('card-twins').forEach((card) => {
            card.hidden = tw === 0;
            if (tw > this.shownTwins) pop(card);
        });
        setText('total-twins', tw);
        $all('last-twin').forEach((el) => { el.textContent = s.lastTwin[i]; el.title = s.lastTwin[i]; });
        this.shownTwins = tw;

        // Highest PR from seasons that had finished before this event.
        const best = bestPrBefore(this.payload.pr_seasons || [], d.date);
        $all('card-pr').forEach((card) => {
            if (!best) { card.hidden = true; return; }
            const improved = this.shownBestRank !== null && +best.rank < this.shownBestRank;
            if (card.hidden || improved) pop(card);
            card.hidden = false;
            card.className = card.className.replace(/\btier-\w+/g, '').trim() + ' tier-' + prTier(best.rank);
        });
        if (best) {
            setText('best-pr', '#' + best.rank);
            $all('best-pr-season').forEach((el) => { el.textContent = best.short; el.title = best.name; });
        }
        this.shownBestRank = best ? +best.rank : null;

        // Elo after this event (or the last known rating) and this event's change.
        if (this.payload.elo_enabled) {
            setText('elo', fmtElo(s.elo[i]));
            $all('elo-delta').forEach((el) => {
                el.textContent = fmtDelta(s.eloDelta[i]);
                el.className = 'jv-delta ' + deltaClass(s.eloDelta[i]);
            });
        }
    }
}

// --- Info panel --------------------------------------------------------------------

export class InfoPanel {
    constructor(payload, cfg, groups, { onJump }) {
        this.payload = payload;
        this.cfg = cfg;
        this.groups = groups;
        this.onJump = onJump;
        this.setsOpen = InfoPanel.setsOpen;
        this.current = null;
        $all('sets-toggle').forEach((b) => { b.onclick = () => this.toggleSets(); });
        $all('venue-list').forEach((el) => {
            el.onclick = (e) => { const b = e.target.closest('[data-idx]'); if (b) this.onJump(+b.dataset.idx); };
        });
    }

    update(i, { legLabel, legMiles }) {
        const d = this.payload.journey[i];
        this.current = i;
        $all('info').forEach((el) => { el.classList.add('updating'); setTimeout(() => el.classList.remove('updating'), 320); });
        const turl = fillUrl(this.cfg.tournament_url, d.tournament_id);
        setHtml('info-name', turl ? `<a href="${escapeHtml(turl)}">${escapeHtml(d.name)}</a>` : escapeHtml(d.name));
        setText('info-date', fmtDate(d.date));
        $all('info-img').forEach((img) => {
            img.hidden = !d.image;
            if (d.image && img.getAttribute('src') !== d.image) img.src = d.image;
        });
        setText('info-location', placeOf(d) || '—');
        setText('info-wins', d.wins);
        setText('info-losses', d.losses);
        $all('info-placement').forEach((el) => { el.textContent = ordinal(d.placement); el.classList.toggle('is-first', d.placement === 1); });
        setText('info-entrants', d.entrant_count || '—');
        setText('info-leg-label', legLabel);
        setText('info-leg', fmtMiles(legMiles));

        const season = prSeasonFor(this.payload.pr_seasons || [], d.date);
        $all('info-pr').forEach((el) => {
            el.hidden = !season;
            if (!season) { el.innerHTML = ''; return; }
            const label = /^\d+$/.test(season.rank) ? '#' + season.rank : season.rank;
            const url = fillUrl(this.cfg.pr_season_url, season.season_id);
            el.innerHTML = `<a class="jv-pr-now tier-${prTier(season.rank)}" href="${escapeHtml(url)}">
                <span class="k">PR at the time</span><b>${escapeHtml(label)}</b><span>${escapeHtml(season.short)}</span></a>`;
        });

        if (this.payload.elo_enabled) {
            const has = d.elo_after != null;
            $all('info-elo').forEach((el) => {
                el.hidden = false;
                el.innerHTML = has
                    ? `<span class="k">Elo</span> ${fmtElo(d.elo_before)} → <b>${fmtElo(d.elo_after)}</b> <span class="jv-delta ${deltaClass(d.elo_delta)}">${fmtDelta(d.elo_delta)}</span>`
                    : '<span class="k">Elo</span> <span class="text-muted">no rated sets</span>';
            });
        } else {
            show('info-elo', false);
        }

        // Heavier lists on the next frame so the first animation frame isn't delayed.
        requestAnimationFrame(() => {
            if (this.current !== i) return;
            this.renderNotable(d);
            const g = this.groups.get(locKey(d));
            const many = g && g.events.length > 1;
            show('venue', many);
            if (many) {
                setHtml('venue-list', g.events.map((idx) => {
                    const e = this.payload.journey[idx];
                    return `<button type="button" class="jv-venue-pill${idx === i ? ' active' : ''}" data-idx="${idx}">
                        <span class="d">${escapeHtml(fmtDate(e.date))}</span><span class="n">${escapeHtml(e.name)}</span>
                        <span class="r"><span class="text-success">${e.wins}</span>–<span class="text-danger">${e.losses}</span></span></button>`;
                }).join(''));
            }
            this.renderSets(d);
        });
    }

    // "Beat the odds" (Elo on): sets won with a pre-set chance of 35% or less,
    // hardest first, plus a line when the player won at least one set more than
    // Elo expected at the event. Without Elo: wins over players who held a
    // numbered Michigan PR rank at the time. Hidden when there's nothing to show.
    renderNotable(d) {
        const link = (id, name) => (id && this.cfg.player_url
            ? `<a href="${escapeHtml(fillUrl(this.cfg.player_url, id))}">${escapeHtml(name)}</a>` : escapeHtml(name));
        let title;
        let html = '';
        if (this.payload.elo_enabled) {
            title = 'Beat the odds';
            const ups = d.upsets || [];
            html = ups.map((u) => `<div class="jv-upset"><span class="who">beat ${link(u.opp_id, u.opp)}</span>
                <span class="odds" title="Chance of winning this set before it was played">${pct(u.chance)} chance</span>
                <span class="jv-delta ${u.delta > 0 ? 'up' : 'even'}">${fmtDelta(u.delta)}</span></div>`).join('');
            if (d.elo_outperformed) {
                html += `<div class="jv-outperf">Won <b>${d.elo_rated_wins}</b> of ${d.elo_rated_sets} sets; Elo expected ${d.elo_expected_wins.toFixed(1)}</div>`;
            }
        } else {
            title = 'Wins over ranked players';
            html = (d.pr_wins || []).map((w) => `<div class="jv-upset"><span class="who">beat ${link(w.opp_id, w.opp)}</span>
                <span class="odds">#${w.rank} MI PR</span><span class="season">${escapeHtml(w.season)}</span></div>`).join('');
        }
        setText('info-notable-title', title);
        setHtml('info-notable', html || '<span class="text-muted small">None at this event</span>');
    }

    toggleSets() {
        this.setsOpen = InfoPanel.setsOpen = !this.setsOpen;
        if (this.current != null) this.renderSets(this.payload.journey[this.current]);
    }

    renderSets(d) {
        const sets = (d.sets || []).slice().sort((a, b) => a.set_id - b.set_id);
        setText('sets-count', sets.length);
        $all('sets-toggle').forEach((b) => b.setAttribute('aria-expanded', this.setsOpen ? 'true' : 'false'));
        $all('sets-list').forEach((list) => {
            list.hidden = !this.setsOpen;
            if (!this.setsOpen) return;
            if (!sets.length) { list.innerHTML = '<div class="text-muted small px-1 py-2">No set data recorded for this event.</div>'; return; }
            list.innerHTML = sets.map((s) => {
                const score = s.ms == null || s.os == null ? '—' : `${s.ms}–${s.os}`;
                const opp = s.opp_id && this.cfg.player_url
                    ? `<a href="${escapeHtml(fillUrl(this.cfg.player_url, s.opp_id))}">${escapeHtml(s.opp)}</a>` : escapeHtml(s.opp);
                const replay = this.payload.replays_enabled && s.has_replay && s.replay_url
                    ? `<a class="jv-replay" href="${escapeHtml(s.replay_url)}" title="Watch the replay" aria-label="Watch the replay against ${escapeHtml(s.opp)}">▶ Replay</a>` : '';
                return `<div class="jv-set ${s.won ? 'win' : 'loss'}">
                    <span class="res">${s.won ? 'W' : 'L'}</span>
                    <span class="mid"><span class="opp">${opp}</span>${s.round ? `<span class="round">${escapeHtml(s.round)}</span>` : ''}</span>
                    ${replay}<span class="score">${score}</span></div>`;
            }).join('');
        });
    }
}
InfoPanel.setsOpen = false;

// --- "Jump to a tournament" list ---------------------------------------------------

export class EventList {
    constructor(payload, { onJump, onHover, signal }) {
        this.payload = payload;
        this.list = $one('events-list');
        this.items = [];
        this.active = null;
        if (!this.list) return;
        const data = payload.journey;
        let html = '';
        let lastMonth = null;
        data.forEach((d, i) => {
            const month = d.date ? d.date.slice(0, 7) : 'none';
            if (month !== lastMonth) { html += `<div class="jv-month">${escapeHtml(fmtMonth(d.date))}</div>`; lastMonth = month; }
            let badge = '';
            if (d.placement === 1) badge = '<span class="jv-badge win">1st</span>';
            else if (d.placement === 2 || d.placement === 3) badge = `<span class="jv-badge podium">${ordinal(d.placement)}</span>`;
            else if (d.placement) badge = `<span class="jv-badge">${ordinal(d.placement)}</span>`;
            else badge = '<span class="jv-badge none"></span>';
            const elo = payload.elo_enabled
                ? `<span class="jv-delta ${deltaClass(d.elo_delta)}">${d.elo_delta != null ? fmtDelta(d.elo_delta) : ''}</span>` : '';
            const where = placeOf(d);
            html += `<button type="button" class="jv-item" data-idx="${i}" data-q="${escapeHtml((d.name + ' ' + where).toLowerCase())}">
                <span class="date">${escapeHtml(fmtShort(d.date))}</span>
                <span class="main">${d.image ? `<img class="thumb" src="${escapeHtml(d.image)}" alt="" loading="lazy">` : '<span class="thumb none"></span>'}<span class="txt"><span class="name">${escapeHtml(d.name)}</span><span class="where">${escapeHtml(where)}</span></span></span>
                <span class="rec"><span class="text-success">${d.wins}</span>–<span class="text-danger">${d.losses}</span></span>
                ${elo}${badge}</button>`;
        });
        this.list.classList.toggle('has-elo', !!payload.elo_enabled);
        this.list.innerHTML = html;
        this.list.querySelectorAll('.jv-item').forEach((el) => { this.items[+el.dataset.idx] = el; });
        this.list.addEventListener('click', (e) => { const it = e.target.closest('.jv-item'); if (it) onJump(+it.dataset.idx); }, { signal });
        // Hovering a row lights up its venue and trips on the map.
        if (onHover) {
            let over = null;
            this.list.addEventListener('mouseover', (e) => {
                const it = e.target.closest('.jv-item');
                const idx = it ? +it.dataset.idx : null;
                if (idx !== over) { over = idx; onHover(idx); }
            }, { signal });
            this.list.addEventListener('mouseleave', () => { over = null; onHover(null); }, { signal });
        }
        setText('events-count', data.length);
        const filter = $one('events-filter');
        if (filter) {
            filter.value = '';
            filter.addEventListener('input', () => {
                const q = filter.value.trim().toLowerCase();
                let shown = 0;
                this.items.forEach((el) => { const hit = !q || el.dataset.q.includes(q); el.hidden = !hit; if (hit) shown++; });
                this.list.querySelectorAll('.jv-month').forEach((m) => { m.hidden = !!q; });
                setText('events-count', q ? `${shown} of ${data.length}` : data.length);
            }, { signal });
        }
    }

    highlight(i) {
        if (!this.list) return;
        if (this.active) { this.active.classList.remove('active'); this.active.removeAttribute('aria-current'); }
        this.items.forEach((el, k) => el.classList.toggle('done', k < i));
        this.active = this.items[i];
        if (!this.active) return;
        this.active.classList.add('active');
        this.active.setAttribute('aria-current', 'true');
        // keep the active row in view inside the list without scrolling the page
        const top = this.active.offsetTop - this.list.clientHeight / 2 + this.active.clientHeight / 2;
        if (this.list.offsetParent) this.list.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
    }

    // Venue hovered on the map: mark every event there.
    highlightMany(indices) {
        if (!this.list) return;
        const on = new Set(indices);
        this.list.classList.toggle('has-hl', on.size > 0);
        this.items.forEach((el, k) => el.classList.toggle('hl', on.has(k)));
    }
}

// --- Story chapters: the chapter bar and the toast on the map ----------------------

const CHAPTER_ICON = { start: '●', trip: '➜', win: '★', big: '▦', upset: '⚡', peak: '▲', gain: '⬆' };

export class ChapterBar {
    constructor(chapters, { onPick, signal }) {
        this.chapters = chapters;
        this.hosts = $all('chapters');
        this.toastTimer = null;
        this.shown = null;
        this.hosts.forEach((host) => {
            host.hidden = chapters.length < 2;
            host.innerHTML = '<span class="jv-ch-label">Chapters</span>' + chapters.map((c, k) => `
                <button type="button" class="jv-ch" data-k="${k}" data-kind="${c.kinds[0]}" title="${escapeHtml(c.detail)}">
                    <span class="ic" aria-hidden="true">${CHAPTER_ICON[c.kinds[0]] || '●'}</span>
                    <span class="t">${escapeHtml(c.title)}</span></button>`).join('');
            host.addEventListener('click', (e) => { const b = e.target.closest('.jv-ch'); if (b) onPick(+b.dataset.k); }, { signal });
        });
    }

    // Mark passed/current chapters; show the toast when arriving at one.
    update(i, { announce, total }) {
        let current = -1;
        this.hosts.forEach((host) => host.querySelectorAll('.jv-ch').forEach((b) => {
            const c = this.chapters[+b.dataset.k];
            b.classList.toggle('passed', c.i < i);
            b.classList.toggle('active', c.i === i);
            if (c.i === i) current = +b.dataset.k;
        }));
        if (current >= 0) {
            this.hosts.forEach((host) => {
                const b = host.querySelector(`.jv-ch[data-k="${current}"]`);
                if (b && host.scrollWidth > host.clientWidth) host.scrollTo({ left: b.offsetLeft - 60, behavior: 'smooth' });
            });
        }
        if (!announce || current < 0 || current === this.shown) { if (current < 0) this.shown = null; return; }
        this.shown = current;
        const c = this.chapters[current];
        $all('toast').forEach((el) => {
            el.innerHTML = `<div class="k">Chapter ${current + 1} of ${total}</div>
                <div class="t"><span class="ic" aria-hidden="true">${CHAPTER_ICON[c.kinds[0]] || '●'}</span>${escapeHtml(c.title)}</div>
                <div class="d">${escapeHtml(c.detail)}</div>`;
            el.classList.remove('show');
            void el.offsetWidth;
            el.classList.add('show');
        });
        clearTimeout(this.toastTimer);
        this.toastTimer = setTimeout(() => $all('toast').forEach((el) => el.classList.remove('show')), 3800);
    }

    destroy() {
        clearTimeout(this.toastTimer);
        $all('toast').forEach((el) => el.classList.remove('show'));
    }
}
