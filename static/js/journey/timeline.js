// Timeline scrubber. With Elo on it is an Elo-over-time chart (Chart.js) that you
// drag or click to move through events; the current event is marked by a playhead
// and the part of the journey still to come is dimmed. With Elo off (or no rated
// sets) it falls back to a plain range slider. Both share one small interface:
//   setIndex(i)            the current event (moves playhead / slider)
//   setProgress(i, frac)   smooth playhead while a leg is travelled
//   destroy()
import { fmtDate, fmtDelta, fmtElo, fmtMonthShort, fmtShort } from './core.js';

const INK = { line: '#2563eb', grid: 'rgba(100,116,139,0.14)', tick: '#64748b', up: '#16a34a', down: '#dc2626', even: '#94a3b8', gold: '#d99a00' };

function dateLabel(d) { return d && d.date ? `${fmtShort(d.date)} ${d.date.slice(0, 4)}` : ''; }

function setLabels(host, data, i) {
    const q = (k) => host.querySelector(`[data-scrub="${k}"]`);
    if (q('start')) q('start').textContent = dateLabel(data[0]);
    if (q('end')) q('end').textContent = dateLabel(data[data.length - 1]);
    if (q('now')) q('now').textContent = data[i] && data[i].date ? fmtDate(data[i].date) : '';
}

export function createTimeline(host, opts) {
    const hasElo = opts.eloOn && opts.data.some((d) => d.elo_after != null);
    return hasElo && window.Chart ? eloTimeline(host, opts) : sliderTimeline(host, opts);
}

// ---------------------------------------------------------------------------

function sliderTimeline(host, { data, onPreview, onCommit, signal }) {
    host.classList.remove('jv-tl-chart');
    host.innerHTML = `
        <input type="range" class="jv-slider" min="0" max="${data.length - 1}" value="0" step="1"
               aria-label="Scrub through the tournaments">
        <div class="jv-scrub-labels"><span data-scrub="start"></span><span data-scrub="now"></span><span data-scrub="end"></span></div>`;
    const slider = host.querySelector('input');
    setLabels(host, data, 0);
    slider.addEventListener('input', () => { setLabels(host, data, +slider.value); onPreview(+slider.value); }, { signal });
    slider.addEventListener('change', () => onCommit(+slider.value), { signal });
    return {
        setIndex(i) { if (+slider.value !== i) slider.value = i; setLabels(host, data, i); },
        setProgress() {},
        destroy() { host.innerHTML = ''; },
    };
}

// ---------------------------------------------------------------------------

function eloTimeline(host, { data, compact, onPreview, onCommit, signal }) {
    host.classList.add('jv-tl-chart');
    host.innerHTML = `
        <div class="jv-elo-wrap${compact ? ' compact' : ''}" tabindex="0" role="slider"
             aria-label="Elo over time. Drag or use the arrow keys to move through the tournaments"
             aria-valuemin="1" aria-valuemax="${data.length}" aria-valuenow="1">
            <canvas></canvas>
        </div>
        ${compact ? '' : '<div class="jv-scrub-labels"><span data-scrub="start"></span><span data-scrub="now"></span><span data-scrub="end"></span></div>'}`;
    const wrap = host.querySelector('.jv-elo-wrap');
    const canvas = host.querySelector('canvas');

    // One point per event: the rating after it (carried forward through unrated
    // events), plus a starting point just before the first event.
    const points = [];
    let last = null;
    const firstRated = data.find((d) => d.elo_before != null);
    if (firstRated) points.push({ x: -0.5, y: firstRated.elo_before, i: -1 });
    data.forEach((d, i) => {
        if (d.elo_after != null) last = d.elo_after;
        points.push({ x: i, y: last, i });
    });
    const eventPoints = points.filter((p) => p.i >= 0);

    let current = 0;
    let playhead = 0;         // fractional x of the playhead
    let preview = null;       // index under the pointer while dragging

    // Same point language as the Elo charts: ▲ gain, ▼ loss, ● no change, and
    // ◆ gold only for the career's hardest event wins (elo_key_win, at most 10).
    // Shape as well as colour, because green/red alone fails colour-blind readers.
    const kind = (ctx) => {
        const p = ctx.raw;
        if (!p || p.i < 0) return 'even';
        const d = data[p.i];
        if (d.elo_key_win) return 'key';
        if (d.elo_delta == null || Math.round(d.elo_delta) === 0) return 'even';
        return d.elo_delta > 0 ? 'up' : 'down';
    };
    const KIND_COLOR = { key: INK.gold, up: INK.up, down: INK.down, even: INK.even };
    const pointColor = (ctx) => KIND_COLOR[kind(ctx)];

    // Playhead, future dimming and the current-event ring, drawn over the chart.
    const overlay = {
        id: 'jvPlayhead',
        afterDatasetsDraw(chart) {
            const { ctx, chartArea: a, scales: { x, y } } = chart;
            const px = x.getPixelForValue(preview != null ? preview : playhead);
            ctx.save();
            ctx.fillStyle = compact ? 'rgba(15,23,42,0.5)' : 'rgba(248,250,252,0.62)';
            if (px < a.right) ctx.fillRect(Math.max(px, a.left), a.top, a.right - Math.max(px, a.left), a.bottom - a.top);
            ctx.strokeStyle = compact ? '#93c5fd' : INK.line;
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.moveTo(px, a.top);
            ctx.lineTo(px, a.bottom);
            ctx.stroke();
            const idx = preview != null ? preview : current;
            const p = eventPoints[idx];
            if (p && p.y != null) {
                const cy = y.getPixelForValue(p.y);
                const cx = x.getPixelForValue(idx);
                ctx.fillStyle = '#fff';
                ctx.strokeStyle = INK.line;
                ctx.lineWidth = 3;
                ctx.beginPath();
                ctx.arc(cx, cy, compact ? 4.5 : 6, 0, Math.PI * 2);
                ctx.fill();
                ctx.stroke();
            }
            ctx.restore();
        },
    };

    const chart = new window.Chart(canvas, {
        type: 'line',
        data: {
            datasets: [{
                data: points, parsing: false, spanGaps: true,
                borderColor: compact ? '#93c5fd' : INK.line, borderWidth: 2, tension: 0, stepped: false,
                pointStyle: (ctx) => ({ key: 'rectRot', up: 'triangle', down: 'triangle', even: 'circle' })[kind(ctx)],
                pointRotation: (ctx) => (kind(ctx) === 'down' ? 180 : 0),
                pointRadius: (ctx) => {
                    if (!ctx.raw || ctx.raw.i < 0 || compact) return 0;
                    const k = kind(ctx);
                    if (data.length > 160 && k !== 'key') return 0;   // long journeys: key wins only
                    return k === 'key' ? 5 : k === 'even' ? 2.5 : 4;
                },
                pointHoverRadius: compact ? 0 : 5,
                pointBackgroundColor: pointColor,
                pointBorderColor: (ctx) => (kind(ctx) === 'key' ? '#7c5800' : '#fff'),
                pointBorderWidth: (ctx) => (kind(ctx) === 'key' ? 1.5 : 1),
                fill: { target: 'origin', above: compact ? 'rgba(147,197,253,0.12)' : 'rgba(37,99,235,0.07)' },
            }],
        },
        options: {
            animation: false, responsive: true, maintainAspectRatio: false, normalized: true,
            interaction: { mode: 'nearest', axis: 'x', intersect: false },
            layout: { padding: compact ? 4 : { top: 6, right: 8 } },
            scales: {
                x: {
                    type: 'linear', min: -0.5, max: data.length - 0.5, display: !compact,
                    grid: { display: false },
                    ticks: {
                        color: INK.tick, font: { size: 11 }, maxRotation: 0, autoSkip: true, maxTicksLimit: 8, precision: 0,
                        callback: (v) => (Number.isInteger(v) && data[v] ? fmtMonthShort(data[v].date) : ''),
                    },
                },
                y: {
                    display: !compact, grace: '8%',
                    grid: { color: INK.grid }, border: { display: false },
                    ticks: { color: INK.tick, font: { size: 11 }, maxTicksLimit: 4, callback: (v) => Math.round(v) },
                },
            },
            plugins: {
                legend: { display: false },
                tooltip: {
                    enabled: !compact, displayColors: false, filter: (item) => item.raw.i >= 0,
                    callbacks: {
                        title: (items) => { const d = data[items[0].raw.i]; return d ? d.name : ''; },
                        label: (item) => {
                            const d = data[item.raw.i];
                            const delta = d.elo_delta != null ? ` (${fmtDelta(d.elo_delta)})` : ' (no rated sets)';
                            return [`${fmtDate(d.date)}`, `Elo ${fmtElo(item.raw.y)}${delta}`];
                        },
                    },
                },
            },
        },
        plugins: [overlay],
    });

    // --- Scrubbing: pointer drag/click, Home/End keys --------------------------
    const indexAt = (clientX) => {
        const rect = canvas.getBoundingClientRect();
        const v = chart.scales.x.getValueForPixel(clientX - rect.left);
        return Math.max(0, Math.min(data.length - 1, Math.round(v)));
    };
    let dragging = false;
    const move = (e) => {
        const i = indexAt(e.clientX);
        if (i !== preview) {
            preview = i;
            setLabels(host, data, i);
            onPreview(i);
            chart.draw();
        }
    };
    canvas.addEventListener('pointerdown', (e) => {
        if (e.button !== 0) return;
        dragging = true;
        canvas.setPointerCapture(e.pointerId);
        move(e);
    }, { signal });
    canvas.addEventListener('pointermove', (e) => { if (dragging) move(e); }, { signal });
    const end = (e) => {
        if (!dragging) return;
        dragging = false;
        const i = indexAt(e.clientX);
        preview = null;
        onCommit(i);
    };
    canvas.addEventListener('pointerup', end, { signal });
    canvas.addEventListener('pointercancel', () => { dragging = false; preview = null; chart.draw(); }, { signal });
    wrap.addEventListener('keydown', (e) => {
        if (e.key === 'Home') { e.preventDefault(); onCommit(0); }
        if (e.key === 'End') { e.preventDefault(); onCommit(data.length - 1); }
    }, { signal });

    setLabels(host, data, 0);
    return {
        setIndex(i) {
            current = i;
            playhead = i;
            const d = data[i];
            wrap.setAttribute('aria-valuenow', i + 1);
            wrap.setAttribute('aria-valuetext', `${d.name}, ${fmtDate(d.date)}${d.elo_after != null ? ', Elo ' + fmtElo(d.elo_after) : ''}`);
            setLabels(host, data, i);
            chart.draw();
        },
        // Between events while travelling: slide the playhead from i-1 to i.
        setProgress(i, frac) {
            const next = Math.max(-0.5, i - 1 + frac);
            if (Math.abs(next - playhead) < 0.004) return;
            playhead = next;
            chart.draw();
        },
        destroy() { chart.destroy(); host.innerHTML = ''; host.classList.remove('jv-tl-chart'); },
    };
}
