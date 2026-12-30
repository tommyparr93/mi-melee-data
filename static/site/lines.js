/* Several Elo lines on one chart. Plain SVG, no library. <div data-lines="json-id"> reads
   [{name, points: [[date, elo], ...]}, ...] from the <script type="application/json"> with that id.
   Two lines (Compare): solid and dashed, and the pointer reads both at once.
   More (a season): one line is lit, the rest are grey. Pick it with the <select data-lines-pick>
   that names the chart's id, or point at a line. */
(() => {
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const T = d => +new Date(d + 'T12:00');
  const nice = t => new Date(t).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });

  const chart = box => {
    const lines = JSON.parse(document.getElementById(box.dataset.lines).textContent).filter(l => l.points.length)
      .map(l => ({ name: l.name, points: l.points.map(p => [T(p[0]), p[1]]) }));
    if (!lines.length) { box.innerHTML = '<p class="empty">No rated sets to draw.</p>'; return; }
    const pair = lines.length < 3, pick = document.querySelector(`[data-lines-pick="${box.id}"]`);
    const times = [...new Set(lines.flatMap(l => l.points.map(p => p[0])))].sort((a, b) => a - b), values = lines.flatMap(l => l.points.map(p => p[1]));
    const value = (line, t) => { let last = null; for (const p of line.points) { if (p[0] > t) break; last = p[1]; } return last; };
    let lit = 0;
    const draw = () => {
      const w = box.clientWidth, h = w < 600 ? 230 : pair ? 270 : 340, left = 46, right = 14, top = 14, bottom = 28;
      const step = [25, 50, 100, 200, 250, 500, 1000].find(s => (Math.max(...values) - Math.min(...values)) / s <= 5) || 1000;
      const lo = Math.floor(Math.min(...values) / step) * step, hi = Math.max(lo + step, Math.ceil(Math.max(...values) / step) * step), from = times[0], to = times.at(-1);
      const x = t => left + (t - from) / (to - from || 1) * (w - left - right), y = v => top + (hi - v) / (hi - lo) * (h - top - bottom);
      let grid = '';
      for (let v = lo; v <= hi; v += step) grid += `<line class="grid" x1="${left}" x2="${w - right}" y1="${y(v)}" y2="${y(v)}"/><text x="${left - 8}" y="${y(v) + 4}" text-anchor="end">${v}</text>`;
      // Years when the chart covers a long time, months when it covers one season.
      const months = (to - from) / 2.63e9, every = Math.max(1, Math.ceil(months / (w / 80))), long = months > 24;
      const mark = new Date(from); mark.setDate(1); mark.setHours(12); mark.setMonth(long ? 12 : mark.getMonth() + 1);
      for (; +mark <= to; mark.setMonth(mark.getMonth() + (long ? 12 * Math.ceil(every / 12) : every))) if (x(+mark) > left + 14 && x(+mark) < w - right - 14) grid += `<text x="${x(+mark)}" y="${h - 8}" text-anchor="middle">${long ? mark.getFullYear() : mark.toLocaleDateString('en-US', { month: 'short' })}</text>`;
      const path = l => l.points.map((p, i) => `${i ? 'L' : 'M'}${x(p[0]).toFixed(1)} ${y(p[1]).toFixed(1)}`).join('');
      const words = pair ? lines.map(l => `${l.name} now ${l.points.at(-1)[1]}`).join(', ') : `${lines.length} players`;
      box.innerHTML = `<svg class="chart many" width="${w}" height="${h}" tabindex="0" role="img" aria-label="Elo over time. ${esc(words)}. Arrow keys step through the dates.">${grid}${lines.map((l, i) => `<path class="ln${pair ? (i ? ' b' : ' on') : ''}" d="${path(l)}"/>`).join('')}<g class="cur" visibility="hidden"><line y1="${top}" y2="${h - bottom}"/></g></svg><div class="tip" role="status" hidden></div>`;
      const svg = box.firstElementChild, cursor = svg.querySelector('.cur'), tip = box.lastElementChild, paths = [...svg.querySelectorAll('.ln')];
      const light = i => { lit = i; if (pair) return; paths.forEach((p, n) => p.classList.toggle('on', n === i)); cursor.before(paths[i]); if (pick) pick.value = i; };
      light(lit);
      let at = times.length - 1;
      const show = (i, px) => {
        at = i;
        const t = times[i], shown = pair ? lines : [lines[lit]], cx = x(t);
        cursor.setAttribute('visibility', 'visible'); cursor.firstElementChild.setAttribute('x1', cx); cursor.firstElementChild.setAttribute('x2', cx);
        tip.hidden = false;
        tip.innerHTML = shown.map(l => `<b>${value(l, t) ?? '–'}</b> ${esc(l.name)}`).join('<br>') + `<br><small>${nice(t)}</small>`;
        tip.style.left = Math.max(0, Math.min(w - tip.offsetWidth, (px ?? cx) - tip.offsetWidth / 2)) + 'px'; tip.style.top = '4px';
      };
      const hide = () => { cursor.setAttribute('visibility', 'hidden'); tip.hidden = true; };
      svg.onpointermove = e => {
        const r = svg.getBoundingClientRect(), px = e.clientX - r.left, py = e.clientY - r.top;
        const i = times.reduce((best, t, n) => Math.abs(x(t) - px) < Math.abs(x(times[best]) - px) ? n : best, 0);
        if (!pair) {
          const off = l => { const v = value(l, times[i]); return v === null ? 1e9 : Math.abs(y(v) - py); };
          const near = lines.reduce((best, l, n) => off(l) < off(lines[best]) ? n : best, lit);
          if (near !== lit && off(lines[near]) < 14) light(near);
        }
        show(i);
      };
      svg.onpointerleave = svg.onblur = hide; svg.onfocus = () => show(at);
      svg.onkeydown = e => { if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); show(Math.max(0, Math.min(times.length - 1, at + (e.key === 'ArrowLeft' ? -1 : 1)))); } };
      if (pick) pick.onchange = () => light(+pick.value);
    };
    if (pick) pick.innerHTML = lines.map((l, i) => `<option value="${i}">${esc(l.name)}</option>`).join('');
    let width = 0;
    new ResizeObserver(() => { if (Math.abs(box.clientWidth - width) > 2) { width = box.clientWidth; draw(); } }).observe(box);
  };

  const start = () => document.querySelectorAll('[data-lines]').forEach(box => { if (!box.dataset.on) { box.dataset.on = 1; chart(box); } });
  start();
  document.addEventListener('htmx:afterSettle', start);
})();
