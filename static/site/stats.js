/* Stats and records: small behaviours for its filters and charts. HTMX swaps the page's parts. */
(() => {
  /* A season and a year are two ways to say when: picking a season drops the year. */
  document.addEventListener('htmx:configRequest', event => {
    if (event.detail.elt.matches('.st-pick') && event.detail.parameters.season) delete event.detail.parameters.year;
  });

  /* Phones: slide the years so the chosen one is in view. */
  const showYear = () => document.querySelectorAll('.yrs [aria-current]').forEach(year => { const strip = year.parentElement; strip.scrollLeft = year.offsetLeft - (strip.clientWidth - year.offsetWidth) / 2; });
  showYear(); document.addEventListener('htmx:afterSettle', showYear);

  /* Rank by season: <div data-ranks="json-id"> reads {seasons: [name], lines: [{name, ranks: [3, null, 1]}]}.
     One player's line is lit, with the rank on every season. Pick it with <select data-ranks-pick="chart-id"> or point at a line. */
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const ranks = box => {
    const { seasons, lines } = JSON.parse(document.getElementById(box.dataset.ranks).textContent), pick = document.querySelector(`[data-ranks-pick="${box.id}"]`);
    const last = Math.max(...lines.flatMap(l => l.ranks.map(r => r || 1)));
    let lit = 0, width = 0;
    const draw = () => {
      const w = box.clientWidth, h = w < 600 ? 320 : 400, left = 34, right = 20, top = 20, bottom = 32, every = Math.ceil(seasons.length * 84 / (w - left - right));
      const x = i => left + 14 + i / (seasons.length - 1 || 1) * (w - left - right - 28), y = r => top + (r - 1) / (last - 1 || 1) * (h - top - bottom);
      const path = l => { let on = false; return l.ranks.map((r, i) => { const step = r ? `${on ? 'L' : 'M'}${x(i).toFixed(1)} ${y(r).toFixed(1)}` : ''; on = !!r; return step; }).join(''); };
      const marks = [1, ...Array.from({ length: Math.floor(last / 5) }, (_, i) => (i + 1) * 5)];
      const { name, ranks: own } = lines[lit];
      box.innerHTML = `<svg class="rk" width="${w}" height="${h}" role="img" aria-label="${esc(name)}: ${own.map((r, i) => r ? `${esc(seasons[i])} number ${r}` : '').filter(Boolean).join(', ')}">`
        + marks.map(r => `<line class="grid" x1="${left}" x2="${w - right}" y1="${y(r)}" y2="${y(r)}"/><text x="${left - 10}" y="${y(r) + 4}" text-anchor="end">${r}</text>`).join('')
        + seasons.map((s, i) => (seasons.length - 1 - i) % every ? '' : `<text x="${x(i)}" y="${h - 8}" text-anchor="${i === seasons.length - 1 ? 'end' : i ? 'middle' : 'start'}">${esc(s)}</text>`).join('')
        + lines.map((l, i) => i === lit ? '' : `<path d="${path(l)}" data-line="${i}"><title>${esc(l.name)}</title></path>`).join('')
        + `<path class="on" d="${path(lines[lit])}"/>` + own.map((r, i) => r ? `<circle cx="${x(i)}" cy="${y(r)}" r="13"/><text class="n" x="${x(i)}" y="${y(r) + 4}">${r}</text>` : '').join('') + '</svg>';
      if (pick) pick.value = lit;
    };
    if (pick) { pick.innerHTML = lines.map((l, i) => `<option value="${i}">${esc(l.name)}</option>`).join(''); pick.onchange = () => { lit = +pick.value; draw(); }; }
    box.onclick = event => { const line = event.target.closest('[data-line]'); if (line) { lit = +line.dataset.line; draw(); } };
    new ResizeObserver(() => { if (Math.abs(box.clientWidth - width) > 2) { width = box.clientWidth; draw(); } }).observe(box);
  };
  const charts = () => document.querySelectorAll('[data-ranks]').forEach(box => { if (!box.dataset.on) { box.dataset.on = 1; ranks(box); } });
  charts(); document.addEventListener('htmx:afterSettle', charts);
})();
