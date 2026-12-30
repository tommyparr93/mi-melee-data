/* Elo charts in the journey page's style (Chart.js 4).
 *
 *   EloTimeline.player(canvas, events, {mode, compact})
 *       One player's rating after each event. events (oldest first):
 *       [{name, date, before, after, delta, sets, place, won, key}]
 *       mode 'events' (A): one step per event, like the journey scrubber.
 *       mode 'dates'  (B): real dates, so time away shows as a gap.
 *   EloTimeline.season(canvas, players, {mode, focus, onFocus, start, end})
 *       Several players across a PR season. players:
 *       [{id, name, label, start, events: [{date, name, after, delta}]}]
 *       Every line is grey except the focused player, drawn in blue with the
 *       area fill; hover or pick a name to change focus. (More than a handful of
 *       coloured lines can't be told apart, so focus replaces colour.)
 *   EloTimeline.toggle(host, storageKey, defaultMode, onChange)
 *       "Per event | Timeline" switch; the choice is remembered in the browser.
 *
 * Points show what an event did: ▲ gain, ▼ loss, ● no change, and ◆ for the
 * player's hardest event wins (the server marks at most 10 with `key`).
 * Gain/loss are green/red like the rest of the site; that pair fails the
 * red-green colour-blindness check, so shape carries the meaning too.
 */
(function () {
  'use strict';
  var INK = {
    line: '#2563eb', fill: 'rgba(37,99,235,0.08)', fillCompact: 'rgba(37,99,235,0.12)',
    grid: 'rgba(100,116,139,0.14)', year: 'rgba(100,116,139,0.28)', tick: '#64748b', text: '#334155',
    up: '#16a34a', down: '#dc2626', even: '#94a3b8', gold: '#d99a00', goldRing: '#7c5800',
    other: 'rgba(100,116,139,0.32)',
  };
  var DAY = 86400000;
  var FONT = 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';

  function fresh(canvas) { var old = window.Chart.getChart(canvas); if (old) old.destroy(); }
  function ms(iso) { return Date.parse(iso + 'T00:00:00Z'); }
  function fmtDate(iso) {
    return new Date(ms(iso)).toLocaleDateString(undefined, {year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC'});
  }
  function fmtMonth(t) {
    var d = new Date(t);
    return d.toLocaleDateString(undefined, {month: 'short', timeZone: 'UTC'}) + ' ’' + String(d.getUTCFullYear()).slice(2);
  }
  function signed(v) { var r = Math.round(v); return (r > 0 ? '+' : r < 0 ? '−' : '±') + Math.abs(r); }
  function ordinal(n) { var s = ['th', 'st', 'nd', 'rd'], v = n % 100; return n + (s[(v - 20) % 10] || s[v] || s[0]); }

  function outcome(e) {
    if (!e) return 'even';
    if (e.key) return 'key';
    if (e.delta > 0.5) return 'up';
    if (e.delta < -0.5) return 'down';
    return 'even';
  }
  var SHAPE = {up: 'triangle', down: 'triangle', key: 'rectRot', even: 'circle'};
  var COLOR = {up: INK.up, down: INK.down, key: INK.gold, even: INK.even};

  // Small charts with a long history: one point per month.
  function monthly(events) {
    var out = [], key = null;
    events.forEach(function (e) {
      var k = e.date.slice(0, 7);
      if (k !== key) { out.push({name: e.name, date: e.date, before: e.before, after: e.after, delta: 0, sets: 0}); key = k; }
      var m = out[out.length - 1];
      m.after = e.after; m.delta = m.after - m.before; m.sets += e.sets || 0; m.date = e.date;
    });
    return out;
  }

  // --- axes --------------------------------------------------------------------
  function yScale(ys, show) {
    ys = ys.filter(function (v) { return v != null; });
    var lo = Math.min.apply(null, ys), hi = Math.max.apply(null, ys), pad = Math.max((hi - lo) * 0.06, 20);
    var step = [25, 50, 100, 200, 250, 500, 1000].find(function (st) { return (hi - lo + 2 * pad) / st <= 5; }) || 1000;
    return {
      display: show, min: ys.length ? Math.floor((lo - pad) / step) * step : undefined,
      max: ys.length ? Math.ceil((hi + pad) / step) * step : undefined,
      grid: {color: INK.grid}, border: {display: false},
      ticks: {color: INK.tick, font: {size: 11}, stepSize: step, callback: function (v) { return Math.round(v); }},
    };
  }

  function indexScale(n, labelOf, show) {
    return {
      type: 'linear', min: -0.5, max: n - 0.5, display: show, grid: {display: false}, border: {display: false},
      ticks: {color: INK.tick, font: {size: 11}, maxRotation: 0, autoSkip: true, maxTicksLimit: 8, precision: 0,
              callback: function (v) { return Number.isInteger(v) ? labelOf(v) : ''; }},
    };
  }

  // Two years or more: a tick and faint line at each new year. Shorter: months.
  function dateScale(lo, hi, show) {
    var span = hi - lo, yearly = span > 700 * DAY, every = span > 300 * DAY ? 3 : 1;
    return {
      type: 'linear', min: lo, max: hi, display: show, border: {display: false},
      afterBuildTicks: function (scale) {
        var ticks = [], d = new Date(lo), t;
        if (yearly) {
          for (var y = d.getUTCFullYear() + 1; Date.UTC(y, 0, 1) <= hi; y++) ticks.push({value: Date.UTC(y, 0, 1)});
        } else {
          t = Date.UTC(d.getUTCFullYear(), Math.floor(d.getUTCMonth() / every) * every + every, 1);
          while (t <= hi) { ticks.push({value: t}); var n = new Date(t); t = Date.UTC(n.getUTCFullYear(), n.getUTCMonth() + every, 1); }
        }
        scale.ticks = ticks;
      },
      grid: {drawTicks: false, color: function (c) {
        return c.tick && new Date(c.tick.value).getUTCMonth() === 0 ? INK.year : 'transparent';
      }},
      ticks: {color: INK.tick, font: {size: 11}, maxRotation: 0, autoSkip: false, padding: 6,
              callback: function (v) { return yearly ? String(new Date(v).getUTCFullYear()) : fmtMonth(v); }},
    };
  }

  var tooltipBase = {
    enabled: true, displayColors: false, backgroundColor: 'rgba(15,23,42,0.92)', padding: 10, cornerRadius: 8,
    titleFont: {weight: '600'}, bodyFont: {size: 12},
  };

  function ring(ctx, x, y) {
    ctx.fillStyle = '#fff';
    ctx.strokeStyle = INK.line;
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.arc(x, y, 6, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
  }

  // --- one player ----------------------------------------------------------------
  function player(canvas, events, opts) {
    opts = opts || {};
    fresh(canvas);
    var compact = !!opts.compact, dates = opts.mode === 'dates';
    if (compact && events.length > 60) events = monthly(events);
    if (!events.length) return null;
    var xOf = dates
      ? function (e, i) { return i < 0 ? ms(events[0].date) - 14 * DAY : ms(e.date); }
      : function (e, i) { return i < 0 ? -0.5 : i; };
    var pts = [{x: xOf(events[0], -1), y: events[0].before, i: -1}];
    events.forEach(function (e, i) { pts.push({x: xOf(e, i), y: e.after, i: i}); });
    var peak = 0;
    events.forEach(function (e, i) { if (e.after > events[peak].after) peak = i; });
    var many = events.length > 120;
    function kind(c) { return c.raw && c.raw.i >= 0 ? outcome(events[c.raw.i]) : 'even'; }

    var x = dates ? dateScale(pts[0].x, pts[pts.length - 1].x + 7 * DAY, !compact)
                  : indexScale(events.length, function (v) { return events[v] ? fmtMonth(ms(events[v].date)) : ''; }, !compact);
    var options = {
      animation: false, responsive: true, maintainAspectRatio: false, normalized: true,
      interaction: {mode: 'nearest', axis: 'x', intersect: false},
      layout: {padding: compact ? 3 : {top: 18, right: 10, left: 2}},
      scales: {x: x, y: yScale(pts.map(function (p) { return p.y; }), !compact)},
      plugins: {
        legend: {display: false},
        tooltip: compact ? {enabled: false} : Object.assign({}, tooltipBase, {
          filter: function (item) { return item.raw && item.raw.i >= 0; },
          callbacks: {
            title: function (items) { var e = events[items[0].raw.i]; return e ? e.name : ''; },
            label: function (item) {
              var e = events[item.raw.i];
              var lines = [fmtDate(e.date), 'Elo ' + Math.round(e.after) + '  (' + signed(e.delta) + ')'];
              var extra = e.sets ? e.sets + (e.sets === 1 ? ' set' : ' sets') : '';
              if (e.place) extra += (extra ? ' · ' : '') + (e.place === 1 ? 'Won' : ordinal(e.place));
              if (extra) lines.push(extra);
              if (e.key) lines.push('One of their hardest wins');
              return lines;
            },
          },
        }),
      },
    };
    if (compact) options.events = [];

    var overlay = {
      id: 'eloOverlay',
      afterDatasetsDraw: function (chart) {
        var ctx = chart.ctx, meta = chart.getDatasetMeta(0);
        ctx.save();
        if (!compact) {
          var el = meta.data[peak + 1];
          if (el) {
            var label = 'Peak ' + Math.round(events[peak].after);
            ctx.font = '600 11px ' + FONT;
            var w = ctx.measureText(label).width, a = chart.chartArea;
            ctx.fillStyle = INK.text;
            ctx.textAlign = 'center';
            ctx.fillText(label, Math.min(Math.max(el.x, a.left + w / 2 + 2), a.right - w / 2 - 2), Math.max(el.y - 12, a.top + 10));
          }
          var act = chart.getActiveElements()[0];
          if (act) ring(ctx, act.element.x, act.element.y);
        } else {
          var last = meta.data[meta.data.length - 1];
          if (last) {
            ctx.fillStyle = INK.line; ctx.strokeStyle = '#fff'; ctx.lineWidth = 2;
            ctx.beginPath(); ctx.arc(last.x, last.y, 3.5, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
          }
        }
        ctx.restore();
      },
    };

    return new window.Chart(canvas, {
      type: 'line',
      data: {datasets: [{
        data: pts, parsing: false, borderColor: INK.line, borderWidth: 2, tension: 0,
        fill: {target: 'origin', above: compact ? INK.fillCompact : INK.fill},
        pointStyle: function (c) { return SHAPE[kind(c)]; },
        pointRotation: function (c) { return kind(c) === 'down' ? 180 : 0; },
        pointRadius: function (c) {
          if (compact || !c.raw || c.raw.i < 0) return 0;
          var k = kind(c);
          if (many && k !== 'key') return 0;  // very long careers: only the key wins
          return k === 'key' ? 5 : k === 'even' ? 2.5 : 4.5;
        },
        pointHoverRadius: 0, pointHitRadius: compact ? 0 : 8,
        pointBackgroundColor: function (c) { return COLOR[kind(c)]; },
        pointBorderColor: function (c) { return kind(c) === 'key' ? INK.goldRing : '#fff'; },
        pointBorderWidth: function (c) { return kind(c) === 'key' ? 1.5 : 1; },
      }]},
      options: options,
      plugins: [overlay],
    });
  }

  // --- several players across a season ------------------------------------------
  function season(canvas, players, opts) {
    opts = opts || {};
    fresh(canvas);
    var dates = opts.mode !== 'events';
    var focus = opts.focus != null ? opts.focus : (players[0] && players[0].id);
    var lo = opts.start ? ms(opts.start) : null, hi = opts.end ? ms(opts.end) : null;
    var all = [];
    var datasets = players.map(function (p) {
      var pts = [];
      if (p.start != null) pts.push({x: dates ? (lo != null ? lo : ms(p.events[0].date) - 7 * DAY) : 0, y: p.start, e: null});
      p.events.forEach(function (e, i) { pts.push({x: dates ? ms(e.date) : i + 1, y: e.after, e: e}); });
      pts.forEach(function (q) { all.push(q); });
      return {
        label: p.name, pid: p.id, data: pts, parsing: false, tension: 0, pointRadius: 0, pointHoverRadius: 0,
        pointHitRadius: 6, borderWidth: 1.5, borderColor: INK.other, fill: false, order: 2,
      };
    });
    if (!all.length) return null;
    var xs = all.map(function (q) { return q.x; });
    var xmin = dates ? (lo != null ? lo : Math.min.apply(null, xs)) : 0;
    var xmax = dates ? Math.max(hi != null ? Math.min(hi, Date.now()) : 0, Math.max.apply(null, xs)) : Math.max.apply(null, xs);

    function style(chart) {
      chart.data.datasets.forEach(function (ds) {
        var on = ds.pid === focus;
        ds.borderColor = on ? INK.line : INK.other;
        ds.borderWidth = on ? 2.5 : 1.5;
        ds.fill = on ? {target: 'origin', above: INK.fill} : false;
        ds.order = on ? 0 : 2;
      });
    }

    var labels = {
      id: 'eloSeasonLabels',
      afterDatasetsDraw: function (chart) {
        var ctx = chart.ctx, a = chart.chartArea;
        ctx.save();
        chart.data.datasets.forEach(function (ds, di) {
          if (ds.pid !== focus) return;
          var meta = chart.getDatasetMeta(di), last = meta.data[meta.data.length - 1];
          if (!last) return;
          var p = players.filter(function (pl) { return pl.id === ds.pid; })[0];
          ctx.font = '600 12px ' + FONT;
          ctx.fillStyle = INK.text;
          ctx.textAlign = 'right';
          ctx.fillText((p.label || p.name) + '  ' + Math.round(ds.data[ds.data.length - 1].y), Math.min(last.x, a.right) - 6, Math.max(last.y - 10, a.top + 12));
          ctx.fillStyle = INK.line; ctx.strokeStyle = '#fff'; ctx.lineWidth = 2;
          ctx.beginPath(); ctx.arc(last.x, last.y, 4, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
        });
        var act = chart.getActiveElements()[0];
        if (act) ring(ctx, act.element.x, act.element.y);
        ctx.restore();
      },
    };

    var chart = new window.Chart(canvas, {
      type: 'line',
      data: {datasets: datasets},
      options: {
        animation: false, responsive: true, maintainAspectRatio: false, normalized: true,
        interaction: {mode: 'nearest', intersect: false},
        layout: {padding: {top: 18, right: 10, left: 2}},
        scales: {
          x: dates ? dateScale(xmin, xmax, true)
                   : {type: 'linear', min: 0, max: xmax, border: {display: false}, grid: {display: false},
                      title: {display: true, text: 'Events played this season', color: INK.tick, font: {size: 11}},
                      ticks: {color: INK.tick, font: {size: 11}, precision: 0, maxTicksLimit: 10}},
          y: yScale(all.map(function (q) { return q.y; }), true),
        },
        plugins: {
          legend: {display: false},
          tooltip: Object.assign({}, tooltipBase, {
            filter: function (item) { return !!item.raw.e; },
            callbacks: {
              title: function (items) { return items[0].dataset.label; },
              label: function (item) {
                var e = item.raw.e;
                return [e.name, fmtDate(e.date), 'Elo ' + Math.round(e.after) + '  (' + signed(e.delta) + ')'];
              },
            },
          }),
        },
        onHover: function (evt, els) {
          if (!els.length) return;
          var pid = chart.data.datasets[els[0].datasetIndex].pid;
          if (pid !== focus) { focus = pid; style(chart); chart.update('none'); if (opts.onFocus) opts.onFocus(pid); }
        },
      },
      plugins: [labels],
    });
    style(chart);
    chart.update('none');
    chart.setFocus = function (pid) { focus = pid; style(chart); chart.update('none'); };
    return chart;
  }

  // --- A/B switch --------------------------------------------------------------
  function toggle(host, storageKey, defaultMode, onChange) {
    var mode = defaultMode;
    try { mode = localStorage.getItem(storageKey) || defaultMode; } catch (e) { /* private mode */ }
    host.innerHTML =
      '<div class="btn-group btn-group-sm elo-mode" role="group" aria-label="Chart x axis">' +
      '<button type="button" class="btn" data-mode="events" title="Every event gets equal room">Per event</button>' +
      '<button type="button" class="btn" data-mode="dates" title="Real dates: time away shows as a gap">Timeline</button></div>';
    function paint() {
      host.querySelectorAll('button').forEach(function (b) {
        var on = b.dataset.mode === mode;
        b.className = 'btn ' + (on ? 'btn-primary' : 'btn-outline-secondary');
        b.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
    }
    host.addEventListener('click', function (ev) {
      var b = ev.target.closest('button[data-mode]');
      if (!b || b.dataset.mode === mode) return;
      mode = b.dataset.mode;
      try { localStorage.setItem(storageKey, mode); } catch (e) { /* ignore */ }
      paint();
      onChange(mode);
    });
    paint();
    onChange(mode);
  }

  window.EloTimeline = {player: player, season: season, toggle: toggle, outcome: outcome};
})();
