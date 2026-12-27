/* Elo chart style options (design preview for /elo/chart-styles/).
 *
 * All three options borrow the journey page's look: a 2px blue line over a soft
 * area fill, sparse recessive grid, month ticks and points that show what each
 * event did to the rating. They differ in how time and change are shown:
 *
 *   A  journeyEvents  one step per event (evenly spaced, like the journey scrubber)
 *   B  journeyDates   real dates on the x axis, so breaks in activity show
 *   C  journeyStrip   A, plus a per-event change strip underneath (its own axis)
 *
 * Gain / loss are green / red like the rest of the site, but that pair fails the
 * red-green colour-blindness check, so points also carry shape:
 * ▲ gain, ▼ loss, ◆ tournament win, ● no change. Bars in C carry direction.
 *
 * EloChartStyles.render(kind, canvas, events, {compact, strip})
 *   events: [{name, date (ISO), before, after, delta, sets, place}]
 */
(function () {
  'use strict';
  var INK = {
    line: '#2563eb', fill: 'rgba(37,99,235,0.08)', fillCompact: 'rgba(37,99,235,0.12)',
    grid: 'rgba(100,116,139,0.14)', tick: '#64748b', text: '#334155',
    up: '#16a34a', down: '#dc2626', even: '#94a3b8', gold: '#d99a00', goldRing: '#7c5800',
  };
  var DAY = 86400000;

  function fresh(canvas) { var old = window.Chart.getChart(canvas); if (old) old.destroy(); }
  function ms(iso) { return Date.parse(iso + 'T00:00:00Z'); }
  function fmtDate(iso) {
    return new Date(ms(iso)).toLocaleDateString(undefined, {year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC'});
  }
  function fmtMonth(t) {
    var d = new Date(t);
    return d.toLocaleDateString(undefined, {month: 'short', timeZone: 'UTC'}) + ' \u2019' + String(d.getUTCFullYear()).slice(2);
  }
  function signed(v) { var r = Math.round(v); return (r > 0 ? '+' : r < 0 ? '−' : '±') + Math.abs(r); }
  function ordinal(n) { var s = ['th', 'st', 'nd', 'rd'], v = n % 100; return n + (s[(v - 20) % 10] || s[v] || s[0]); }

  function outcome(e) {
    if (!e) return 'even';
    if (e.place === 1) return 'win';
    if (e.delta > 0.5) return 'up';
    if (e.delta < -0.5) return 'down';
    return 'even';
  }
  var SHAPE = {up: 'triangle', down: 'triangle', win: 'rectRot', even: 'circle'};
  var COLOR = {up: INK.up, down: INK.down, win: INK.gold, even: INK.even};

  // Points: a start point (rating before the first event), then the rating after each event.
  function points(events, xOf) {
    var pts = [];
    if (events.length) pts.push({x: xOf(events[0], -1), y: events[0].before, i: -1});
    events.forEach(function (e, i) { pts.push({x: xOf(e, i), y: e.after, i: i}); });
    return pts;
  }

  function peakIndex(events) {
    var best = -1;
    events.forEach(function (e, i) { if (best < 0 || e.after > events[best].after) best = i; });
    return best;
  }

  var tooltip = function (events) {
    return {
      enabled: true, displayColors: false, backgroundColor: 'rgba(15,23,42,0.92)', padding: 10, cornerRadius: 8,
      titleFont: {weight: '600'}, bodyFont: {size: 12},
      filter: function (item) { return item.raw && item.raw.i >= 0; },
      callbacks: {
        title: function (items) { var e = events[items[0].raw.i]; return e ? e.name : ''; },
        label: function (item) {
          var e = events[item.raw.i];
          var lines = [fmtDate(e.date), 'Elo ' + Math.round(e.after) + '  (' + signed(e.delta) + ')'];
          var extra = e.sets + (e.sets === 1 ? ' set' : ' sets');
          if (e.place) extra += ' · ' + (e.place === 1 ? 'Won' : ordinal(e.place));
          lines.push(extra);
          return lines;
        },
      },
    };
  };

  // White-ringed hover marker (the journey's "current event" ring) and a direct
  // "Peak" label in text ink, drawn over the datasets.
  function overlay(events, opts) {
    return {
      id: 'eloStyleOverlay',
      afterDatasetsDraw: function (chart) {
        var ctx = chart.ctx, meta = chart.getDatasetMeta(0);
        ctx.save();
        if (!opts.compact) {
          var pk = peakIndex(events), el = meta.data[pk + 1];
          if (el) {
            var label = 'Peak ' + Math.round(events[pk].after);
            ctx.font = '600 11px system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';
            var w = ctx.measureText(label).width;
            var x = Math.min(Math.max(el.x, chart.chartArea.left + w / 2 + 2), chart.chartArea.right - w / 2 - 2);
            ctx.fillStyle = INK.text;
            ctx.textAlign = 'center';
            ctx.fillText(label, x, Math.max(el.y - 12, chart.chartArea.top + 10));
          }
        }
        var active = chart.getActiveElements()[0];
        if (active && active.datasetIndex === 0 && !opts.compact) {
          ctx.fillStyle = '#fff';
          ctx.strokeStyle = INK.line;
          ctx.lineWidth = 3;
          ctx.beginPath();
          ctx.arc(active.element.x, active.element.y, 6, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
        }
        if (opts.compact) {  // end dot on sparklines
          var last = meta.data[meta.data.length - 1];
          if (last) {
            ctx.fillStyle = INK.line;
            ctx.strokeStyle = '#fff';
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.arc(last.x, last.y, 3.5, 0, Math.PI * 2);
            ctx.fill();
            ctx.stroke();
          }
        }
        ctx.restore();
      },
    };
  }

  function lineDataset(pts, events, opts) {
    var many = events.length > 120;
    function kind(c) { return c.raw && c.raw.i >= 0 ? outcome(events[c.raw.i]) : 'even'; }
    return {
      data: pts, parsing: false, borderColor: INK.line, borderWidth: 2, tension: 0,
      fill: {target: 'origin', above: opts.compact ? INK.fillCompact : INK.fill},
      pointStyle: function (c) { return SHAPE[kind(c)]; },
      pointRotation: function (c) { return kind(c) === 'down' ? 180 : 0; },
      pointRadius: function (c) {
        if (opts.compact || !c.raw || c.raw.i < 0) return 0;
        var k = kind(c);
        if (many && k !== 'win') return 0;   // very long careers: only mark wins
        return k === 'win' ? 4 : k === 'even' ? 2.5 : 4.5;
      },
      pointHoverRadius: 0,  // the overlay draws the hover ring
      pointHitRadius: opts.compact ? 0 : 8,
      pointBackgroundColor: function (c) { return COLOR[kind(c)]; },
      pointBorderColor: function (c) { return kind(c) === 'win' ? INK.goldRing : '#fff'; },
      pointBorderWidth: function (c) { return kind(c) === 'win' ? 1.5 : 1; },
    };
  }

  function yScale(opts, pts) {
    var ys = (pts || []).map(function (p) { return p.y; }).filter(function (v) { return v != null; });
    var lo = Math.min.apply(null, ys), hi = Math.max.apply(null, ys), pad = Math.max((hi - lo) * 0.06, 20);
    // A tidy step giving about four gridlines, with the range snapped to it.
    var step = [25, 50, 100, 200, 250, 500, 1000].find(function (st) { return (hi - lo + 2 * pad) / st <= 5; }) || 1000;
    return {
      min: ys.length ? Math.floor((lo - pad) / step) * step : undefined,
      max: ys.length ? Math.ceil((hi + pad) / step) * step : undefined,
      display: !opts.compact, grid: {color: INK.grid}, border: {display: false},
      ticks: {color: INK.tick, font: {size: 11}, stepSize: step, callback: function (v) { return Math.round(v); }},
    };
  }

  function baseOptions(events, opts, xScale, pts) {
    var o = {
      animation: false, responsive: true, maintainAspectRatio: false, normalized: true,
      interaction: {mode: 'nearest', axis: 'x', intersect: false},
      layout: {padding: opts.compact ? 3 : {top: 18, right: 10, left: 2}},
      scales: {x: xScale, y: yScale(opts, pts)},
      plugins: {legend: {display: false}, tooltip: opts.compact ? {enabled: false} : tooltip(events)},
    };
    if (opts.compact) o.events = [];  // no hover on sparklines
    return o;
  }

  // A: one step per event --------------------------------------------------------
  function journeyEvents(canvas, events, opts) {
    fresh(canvas);
    var pts = points(events, function (e, i) { return i < 0 ? -0.5 : i; });
    var x = {
      type: 'linear', min: -0.5, max: events.length - 0.5, display: !opts.compact,
      grid: {display: false}, border: {display: false},
      ticks: {
        color: INK.tick, font: {size: 11}, maxRotation: 0, autoSkip: true, maxTicksLimit: 8, precision: 0,
        callback: function (v) { return Number.isInteger(v) && events[v] ? fmtMonth(ms(events[v].date)) : ''; },
      },
    };
    return new window.Chart(canvas, {
      type: 'line', data: {datasets: [lineDataset(pts, events, opts)]},
      options: baseOptions(events, opts, x, pts), plugins: [overlay(events, opts)],
    });
  }

  // B: real dates -----------------------------------------------------------------
  function journeyDates(canvas, events, opts) {
    fresh(canvas);
    var pts = points(events, function (e, i) { return i < 0 ? ms(events[0].date) - 14 * DAY : ms(e.date); });
    var lo = pts.length ? pts[0].x : 0, hi = pts.length ? pts[pts.length - 1].x : 1;
    var x = {
      type: 'linear', min: lo, max: hi + 7 * DAY, display: !opts.compact, border: {display: false},
      // Two years or more: a tick and a faint line at each new year, labelled
      // with the year. Shorter spans: quarterly ticks labelled "Apr ’25".
      afterBuildTicks: function (scale) {
        var yearly = (hi - lo) > 700 * DAY, ticks = [], d = new Date(lo), t;
        if (yearly) {
          for (var y = d.getUTCFullYear() + 1; Date.UTC(y, 0, 1) <= hi; y++) ticks.push({value: Date.UTC(y, 0, 1)});
        } else {
          t = Date.UTC(d.getUTCFullYear(), Math.floor(d.getUTCMonth() / 3) * 3 + 3, 1);
          while (t <= hi) { ticks.push({value: t}); var n = new Date(t); t = Date.UTC(n.getUTCFullYear(), n.getUTCMonth() + 3, 1); }
        }
        scale.ticks = ticks;
      },
      grid: {
        drawTicks: false,
        color: function (c) { return c.tick && new Date(c.tick.value).getUTCMonth() === 0 ? 'rgba(100,116,139,0.28)' : 'transparent'; },
      },
      ticks: {
        color: INK.tick, font: {size: 11}, maxRotation: 0, autoSkip: false, padding: 6,
        callback: function (v) {
          var d = new Date(v);
          return (hi - lo) > 700 * DAY ? String(d.getUTCFullYear()) : fmtMonth(v);
        },
      },
    };
    return new window.Chart(canvas, {
      type: 'line', data: {datasets: [lineDataset(pts, events, opts)]},
      options: baseOptions(events, opts, x, pts), plugins: [overlay(events, opts)],
    });
  }

  // C: A plus a change strip (two charts, one axis each; hover is linked) -------
  function journeyStrip(canvas, events, opts) {
    var main = journeyEvents(canvas, events, opts);
    var stripCanvas = opts.strip;
    if (!stripCanvas) return main;
    fresh(stripCanvas);
    var deltas = events.map(function (e, i) { return {x: i, y: e.delta, i: i}; });
    var maxAbs = deltas.reduce(function (m, d) { return Math.max(m, Math.abs(d.y)); }, 1);
    var strip = new window.Chart(stripCanvas, {
      type: 'bar',
      data: {datasets: [{
        data: deltas, parsing: false,
        backgroundColor: function (c) { return c.raw && c.raw.y >= 0 ? INK.up : INK.down; },
        borderRadius: opts.compact ? 1 : 3, borderSkipped: false,
        barPercentage: 1, categoryPercentage: events.length > 80 ? 1 : 0.8,
        grouped: false,
      }]},
      options: {
        animation: false, responsive: true, maintainAspectRatio: false,
        layout: {padding: opts.compact ? {left: 3, right: 3} : {left: 2, right: 10}},
        interaction: {mode: 'nearest', axis: 'x', intersect: false},
        events: opts.compact ? [] : ['mousemove', 'mouseout', 'click', 'touchstart', 'touchmove'],
        scales: {
          x: {type: 'linear', min: -0.5, max: events.length - 0.5, display: false, offset: false},
          y: {
            display: !opts.compact, min: -maxAbs, max: maxAbs, border: {display: false},
            grid: {color: function (c) { return c.tick && c.tick.value === 0 ? 'rgba(100,116,139,0.45)' : 'transparent'; }},
            ticks: {color: INK.tick, font: {size: 10}, maxTicksLimit: 3, callback: function (v) { return v === 0 ? '0' : signed(v); }},
            afterFit: function (s) { s.width = main.scales.y.width; },  // line up with the chart above
          },
        },
        plugins: {legend: {display: false}, tooltip: opts.compact ? {enabled: false} : tooltip(events)},
        onHover: function (evt, els) {
          if (opts.compact) return;
          var i = els.length ? els[0].index : -1;
          main.setActiveElements(i >= 0 ? [{datasetIndex: 0, index: i + 1}] : []);
          main.update('none');
        },
      },
    });
    main.options.onHover = function (evt, els) {
      var i = els.length ? els[0].index - 1 : -1;
      strip.setActiveElements(i >= 0 ? [{datasetIndex: 0, index: i}] : []);
      strip.update('none');
    };
    return main;
  }

  // Baseline: the current player-tab chart, unchanged.
  function current(canvas, events, opts) {
    var pts = events.map(function (e) { return {t: e.date, y: e.after, name: e.name, d: e.delta, n: e.sets}; });
    return window.EloCharts.ratingLine(canvas, {points: pts, peak: peakIndex(events)}, opts);
  }

  // Small charts with a long history: one point per month (the rating at the end
  // of the month; the change is the month's total), so sparklines read as a trend.
  function monthly(events) {
    var out = [], key = null;
    events.forEach(function (e) {
      var k = e.date.slice(0, 7);
      if (k !== key) { out.push({name: e.name, date: e.date, before: e.before, after: e.after, delta: 0, sets: 0, place: null}); key = k; }
      var m = out[out.length - 1];
      m.after = e.after; m.delta = m.after - m.before; m.sets += e.sets; m.date = e.date;
    });
    return out;
  }

  var KINDS = {current: current, A: journeyEvents, B: journeyDates, C: journeyStrip};
  window.EloChartStyles = {
    render: function (kind, canvas, events, opts) {
      opts = opts || {};
      if (opts.compact && kind !== 'current' && events.length > 60) events = monthly(events);
      return KINDS[kind](canvas, events, opts);
    },
    outcome: outcome,
  };
})();
