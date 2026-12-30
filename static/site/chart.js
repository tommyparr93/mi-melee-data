/* The Elo line and the "last 12 months" calendar on the player page. Plain SVG, no library.
   Points come from <script type="application/json" id="..."> as
   [date, elo, event id, event name, change, hardest win?], oldest first. */
(() => {
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const day = s => new Date(s + 'T12:00');
  const nice = s => day(s).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
  const signed = n => (n > 0 ? '+' : n < 0 ? '−' : '') + Math.abs(n);
  const read = id => JSON.parse(document.getElementById(id).textContent);
  const go = id => { location.href = '/tournaments/' + id; };

  const line = (box, points) => {
    const t = points.map(p => +day(p[0])), v = points.map(p => p[1]);
    const draw = () => {
      const w = box.clientWidth, h = w < 600 ? 210 : 260, left = 46, right = 14, top = 14, bottom = 26;
      const step = [25, 50, 100, 200, 250, 500, 1000].find(s => (Math.max(...v) - Math.min(...v)) / s <= 4) || 1000;
      const lo = Math.floor(Math.min(...v) / step) * step, hi = Math.max(lo + step, Math.ceil(Math.max(...v) / step) * step);
      const x = a => left + (a - t[0]) / (t.at(-1) - t[0] || 1) * (w - left - right), y = a => top + (hi - a) / (hi - lo) * (h - top - bottom);
      let marks = '';
      for (let a = lo; a <= hi; a += step) marks += `<line class="grid" x1="${left}" x2="${w - right}" y1="${y(a)}" y2="${y(a)}"/><text x="${left - 8}" y="${y(a) + 4}" text-anchor="end">${a}</text>`;
      const first = new Date(t[0]).getFullYear(), last = new Date(t.at(-1)).getFullYear(), every = Math.max(1, Math.ceil((last - first) / (w / 90)));
      for (let year = first + 1; year <= last; year += every) {
        const at = x(+new Date(year, 0, 1));
        if (at > left + 10 && at < w - right - 14) marks += `<line class="grid" x1="${at}" x2="${at}" y1="${top}" y2="${h - bottom}"/><text x="${at}" y="${h - 8}" text-anchor="middle">${year}</text>`;
      }
      const path = points.map((p, i) => `${i ? 'L' : 'M'}${x(t[i]).toFixed(1)} ${y(v[i]).toFixed(1)}`).join('');
      box.innerHTML = `<svg class="chart" width="${w}" height="${h}" tabindex="0" role="img" aria-label="Elo over time: from ${v[0]} to ${v.at(-1)}, highest ${Math.max(...v)}. Arrow keys step through events.">${marks}
        <path class="area" d="${path}L${x(t.at(-1))} ${h - bottom}L${x(t[0])} ${h - bottom}Z"/><path class="line" d="${path}"/>
        ${points.map((p, i) => p[5] ? `<path class="key" d="M${x(t[i])} ${y(v[i]) - 5}l5 5l-5 5l-5-5z"/>` : '').join('')}
        <g class="cur" visibility="hidden"><line y1="${top}" y2="${h - bottom}"/><circle r="4"/></g></svg><div class="tip" role="status" hidden></div>`;
      const svg = box.firstElementChild, cursor = svg.querySelector('.cur'), tip = box.lastElementChild;
      let at = points.length - 1;
      const show = i => {
        at = i;
        const px = x(t[i]), py = y(v[i]), [date, elo, , name, change, key] = points[i];
        cursor.setAttribute('visibility', 'visible');
        const [rule, dot] = cursor.children;
        rule.setAttribute('x1', px); rule.setAttribute('x2', px); dot.setAttribute('cx', px); dot.setAttribute('cy', py);
        tip.hidden = false;
        tip.innerHTML = `<b>${elo}</b> (${signed(change)})<br>${esc(name)}<br><small>${nice(date)}${key ? '. One of the hardest event wins' : ''}</small>`;
        tip.style.left = Math.max(0, Math.min(w - tip.offsetWidth, px - tip.offsetWidth / 2)) + 'px';
        tip.style.top = Math.max(0, py - tip.offsetHeight - 12) + 'px';
      };
      const hide = () => { cursor.setAttribute('visibility', 'hidden'); tip.hidden = true; };
      const near = e => { const px = e.clientX - svg.getBoundingClientRect().left; return t.reduce((best, a, i) => Math.abs(x(a) - px) < Math.abs(x(t[best]) - px) ? i : best, 0); };
      svg.onpointermove = e => show(near(e)); svg.onpointerleave = hide; svg.onblur = hide; svg.onfocus = () => show(at);
      // A tap only shows the event. A mouse click opens it.
      svg.onclick = e => { if (e.pointerType === 'mouse') go(points[near(e)][2]); };
      svg.onkeydown = e => {
        if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); show(Math.max(0, Math.min(points.length - 1, at + (e.key === 'ArrowLeft' ? -1 : 1)))); }
        if (e.key === 'Enter') go(points[at][2]);
      };
    };
    let width = 0;
    new ResizeObserver(() => { if (Math.abs(box.clientWidth - width) > 2) { width = box.clientWidth; draw(); } }).observe(box);
  };

  /* One square per day: filled = gained Elo, hollow = lost Elo. */
  const year = (box, points) => {
    const DAY = 864e5, end = new Date(); end.setHours(12, 0, 0, 0);
    const iso = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    const from = iso(new Date(+end - 364 * DAY)), recent = points.filter(p => p[0] >= from), days = {};
    recent.forEach(p => { const d = days[p[0]] = days[p[0]] || { n: 0, change: 0 }; d.n++; d.change += p[4]; });
    const total = recent.reduce((sum, p) => sum + p[4], 0);
    const words = `<p><b>${recent.length} rated event${recent.length === 1 ? '' : 's'}</b> in the last 12 months${recent.length ? `, ${total ? (total > 0 ? 'up' : 'down') + ` <b>${Math.abs(total)}</b> Elo` : 'no change in Elo'}` : ''}.</p>`;
    if (!recent.length) { box.innerHTML = words; return; }
    const weeks = box.clientWidth < 860 ? Math.max(12, Math.floor((box.clientWidth - 36) / 14)) : 53, P = 14, weekday = (end.getDay() + 6) % 7;
    const cols = Math.min(weeks, 53); let out = '', month = -1;
    for (let w = 0; w < cols; w++) for (let k = 0; k < 7; k++) {
      const date = new Date(+end); date.setDate(end.getDate() - weekday - (cols - 1 - w) * 7 + k);
      if (date > end) break;
      if (!k && date.getMonth() !== month) { if (date.getDate() < 8 && w < cols - 2) out += `<text x="${w * P}" y="10">${date.toLocaleDateString('en-US', { month: 'short' })}</text>`; month = date.getMonth(); }
      const d = days[iso(date)], kind = d ? (d.change > 0 ? 'up' : d.change < 0 ? 'down' : 'flat') : '';
      out += `<rect class="${kind}" x="${w * P + 1}" y="${17 + k * P}" width="10" height="10" rx="2">${d ? `<title>${nice(iso(date))}: ${signed(d.change)} Elo${d.n > 1 ? `, ${d.n} events` : ''}</title>` : ''}</rect>`;
    }
    box.innerHTML = `<div>${words}<div class="key-l"><span><i></i>Gained Elo</span><span><i class="d"></i>Lost Elo</span></div></div><svg class="cal" width="${cols * P}" height="${17 + 7 * P}" role="img" aria-label="Days played: ${recent.length} rated events in the last 12 months">${out}</svg>`;
  };

  const start = root => {
    root.querySelectorAll('[data-chart]').forEach(box => { if (!box.dataset.on) { box.dataset.on = 1; line(box, read(box.dataset.chart)); } });
    root.querySelectorAll('[data-year]').forEach(box => { if (!box.dataset.on) { box.dataset.on = 1; year(box, read(box.dataset.year)); } });
  };
  start(document);
  document.addEventListener('htmx:afterSettle', () => start(document));
  document.addEventListener('htmx:historyRestore', () => start(document));
})();
