/* Elo charts (Chart.js 4). Loaded on demand by main/templates/main/elo/_chart_loader.html.
 *
 * EloCharts.ratingLine(canvas, {points: [{t, y, name, d, n}], peak: index|null}, {compact})
 * EloCharts.histogram(canvas, [{lo, hi, count}])
 * EloCharts.rankScatter(canvas, [{x: eloRank, y: prRank, name, rating}])
 *
 * One hue for a single series (the site's primary blue), recessive grid, a
 * hover tooltip on every chart. Charts on a canvas that is drawn again (HTMX
 * swaps, re-expanded rows) are destroyed first.
 */
(function () {
  'use strict';
  var BLUE = '#0d6efd';
  var PEAK = '#b45309';   // amber-brown: distinct from the line and from red/green deltas
  var GRID = 'rgba(0,0,0,0.06)';
  var MUTED = '#6c757d';
  var DAY = 86400000;

  function fresh(canvas) {
    var old = window.Chart.getChart(canvas);
    if (old) old.destroy();
  }

  function fmtDate(ms) {
    var d = new Date(ms);
    return d.toLocaleDateString(undefined, {year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC'});
  }

  function signed(v) {
    var r = Math.round(v);
    return (r > 0 ? '+' : r < 0 ? '−' : '±') + Math.abs(r);
  }

  function ratingLine(canvas, data, opts) {
    opts = opts || {};
    fresh(canvas);
    var pts = (data.points || []).map(function (p) {
      return {x: Date.parse(p.t + 'T00:00:00Z'), y: p.y, name: p.name, d: p.d, n: p.n};
    });
    var peak = (data.peak !== null && data.peak !== undefined && pts[data.peak]) ? [pts[data.peak]] : [];
    var many = pts.length > 60;
    return new window.Chart(canvas, {
      type: 'line',
      data: {
        datasets: [
          {
            label: 'Rating after event', data: pts, borderColor: BLUE, backgroundColor: BLUE,
            borderWidth: 2, tension: 0, pointRadius: many ? 0 : 3, pointHoverRadius: 5, pointHitRadius: 8,
          },
          {
            label: 'Peak', data: peak, type: 'scatter', pointStyle: 'triangle', pointRadius: 7,
            pointHoverRadius: 8, backgroundColor: PEAK, borderColor: '#fff', borderWidth: 2,
          },
        ],
      },
      options: {
        responsive: true, maintainAspectRatio: false, animation: false,
        interaction: {mode: 'nearest', intersect: false, axis: 'x'},
        plugins: {
          legend: {display: false},  // one series; the peak triangle is named in the card title
          tooltip: {
            callbacks: {
              title: function (items) { return items.length ? items[0].raw.name : ''; },
              label: function (ctx) {
                var p = ctx.raw;
                var lines = [fmtDate(p.x), 'Rating ' + Math.round(p.y) + ' (' + signed(p.d) + ')'];
                if (p.n) lines.push(p.n + (p.n === 1 ? ' set' : ' sets'));
                if (ctx.datasetIndex === 1) lines.unshift('Peak');
                return lines;
              },
            },
          },
        },
        scales: {
          x: {
            type: 'linear', grid: {display: false}, border: {display: false},
            // Fit the data; a single event gets a month either side so its point isn't on the edge.
            min: pts.length ? pts[0].x - (pts.length === 1 ? 30 * DAY : 0) : undefined,
            max: pts.length ? pts[pts.length - 1].x + (pts.length === 1 ? 30 * DAY : 0) : undefined,
            ticks: {
              color: MUTED, maxTicksLimit: opts.compact ? 5 : 8,
              callback: function (v) {
                var d = new Date(v);
                return d.toLocaleDateString(undefined, {year: 'numeric', month: 'short', timeZone: 'UTC'});
              },
            },
          },
          y: {grid: {color: GRID}, border: {display: false}, ticks: {color: MUTED, maxTicksLimit: 6}},
        },
      },
    });
  }

  function histogram(canvas, bins) {
    fresh(canvas);
    return new window.Chart(canvas, {
      type: 'bar',
      data: {
        labels: bins.map(function (b) { return String(b.lo); }),
        datasets: [{
          label: 'Players', data: bins.map(function (b) { return b.count; }),
          backgroundColor: BLUE, borderRadius: {topLeft: 4, topRight: 4}, borderSkipped: 'bottom',
          categoryPercentage: 0.92, barPercentage: 1.0,
        }],
      },
      options: {
        responsive: true, maintainAspectRatio: false, animation: false,
        plugins: {
          legend: {display: false},
          tooltip: {
            callbacks: {
              title: function (items) { var b = bins[items[0].dataIndex]; return b.lo + '–' + (b.hi - 1); },
              label: function (ctx) { return ctx.raw + (ctx.raw === 1 ? ' player' : ' players'); },
            },
          },
        },
        scales: {
          x: {grid: {display: false}, border: {display: false}, ticks: {color: MUTED, maxRotation: 0, autoSkip: true},
              title: {display: true, text: 'Elo (each bar is a 100-point band)', color: MUTED}},
          y: {beginAtZero: true, grid: {color: GRID}, border: {display: false}, ticks: {color: MUTED, precision: 0},
              title: {display: true, text: 'Players', color: MUTED}},
        },
      },
    });
  }

  function rankScatter(canvas, pts) {
    fresh(canvas);
    var n = pts.reduce(function (m, p) { return Math.max(m, p.x, p.y); }, 1);
    // Padding of one rank each side keeps edge dots off the axes; label only real ranks.
    function rankTick(v) { return (v >= 1 && v <= n && Number.isInteger(v)) ? v : ''; }
    return new window.Chart(canvas, {
      type: 'scatter',
      data: {
        datasets: [
          {
            label: 'Player', data: pts, backgroundColor: BLUE, borderColor: '#fff', borderWidth: 2,
            pointRadius: 6, pointHoverRadius: 8, pointHitRadius: 6,
          },
          {
            label: 'Same rank', data: [{x: 1, y: 1}, {x: n, y: n}], type: 'line', borderColor: '#adb5bd',
            borderDash: [4, 4], borderWidth: 1.5, pointRadius: 0, pointHitRadius: 0,
          },
        ],
      },
      options: {
        responsive: true, maintainAspectRatio: false, animation: false,
        plugins: {
          legend: {position: 'top', align: 'end', labels: {boxWidth: 10, usePointStyle: true}},
          tooltip: {
            filter: function (item) { return item.datasetIndex === 0; },
            callbacks: {
              title: function (items) { return items.length ? items[0].raw.name : ''; },
              label: function (ctx) {
                var p = ctx.raw;
                return ['PR #' + p.y + ', Elo #' + p.x, 'Rating ' + Math.round(p.rating)];
              },
            },
          },
        },
        scales: {
          x: {min: 0, max: n + 1, grid: {color: GRID}, border: {display: false},
              ticks: {stepSize: 1, color: MUTED, callback: rankTick},
              title: {display: true, text: 'Elo rank (among these players)', color: MUTED}},
          y: {min: 0, max: n + 1, reverse: true, grid: {color: GRID}, border: {display: false},
              ticks: {stepSize: 1, color: MUTED, callback: rankTick},
              title: {display: true, text: 'PR rank', color: MUTED}},
        },
      },
    });
  }

  window.EloCharts = {ratingLine: ratingLine, histogram: histogram, rankScatter: rankScatter};
})();
