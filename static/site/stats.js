/* Stats and records: small behaviours for its filters and charts. HTMX swaps the page's parts. */
(() => {
  /* A season and a year are two ways to say when: picking a season drops the year. */
  document.addEventListener('htmx:configRequest', event => {
    if (event.detail.elt.matches('.st-pick') && event.detail.parameters.season) delete event.detail.parameters.year;
  });

  /* On the Elo page the season and the year are two menus: choosing in one empties the other. */
  document.addEventListener('change', event => {
    const form = event.target.closest('[data-one-of]'), both = form ? form.dataset.oneOf.split(' ') : [];
    if (event.target.value && both.includes(event.target.name)) both.filter(name => name !== event.target.name).forEach(name => { form.elements[name].value = ''; });
  }, true);

  /* Phones: slide the years so the chosen one is in view. */
  const showYear = () => document.querySelectorAll('.yrs [aria-current]').forEach(year => { const strip = year.parentElement; strip.scrollLeft = year.offsetLeft - (strip.clientWidth - year.offsetWidth) / 2; });
  showYear(); document.addEventListener('htmx:afterSettle', showYear);

  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  /* Elo rank against PR rank: <div data-orders="json-id"> reads [{name, pr, elo}]. On the dashed line both agree. */
  const orders = box => {
    const rows = JSON.parse(document.getElementById(box.dataset.orders).textContent), last = Math.max(...rows.flatMap(r => [r.pr, r.elo]));
    let width = 0;
    const draw = () => {
      const w = box.clientWidth, left = 34, right = 16, top = 26, bottom = 40, h = top + bottom + (last - 1) * 22, mid = (w + left) / 2;
      const x = r => left + 12 + (r - 1) / (last - 1 || 1) * (w - left - right - 24), y = r => top + (r - 1) * 22;
      const marks = [1, ...Array.from({ length: Math.floor(last / 5) }, (_, i) => (i + 1) * 5)];
      box.innerHTML = `<svg class="od" width="${w}" height="${h}" role="img" aria-label="${rows.map(r => `${esc(r.name)}: PR ${r.pr}, Elo ${r.elo}`).join('. ')}"><text x="0" y="11">Elo rank</text><text x="${w - right}" y="${h - 2}" text-anchor="end">PR rank</text>`
        + marks.map(r => `<line x1="${left}" x2="${w - right}" y1="${y(r)}" y2="${y(r)}"/><text x="${left - 10}" y="${y(r) + 4}" text-anchor="end">${r}</text><text x="${x(r)}" y="${h - 20}" text-anchor="middle">${r}</text>`).join('')
        + `<line class="even" x1="${x(1)}" y1="${y(1)}" x2="${x(last)}" y2="${y(last)}"/>`
        + rows.map(r => { const back = x(r.pr) > mid; return `<circle cx="${x(r.pr)}" cy="${y(r.elo)}" r="5"/><text class="nm" x="${x(r.pr) + (back ? -10 : 10)}" y="${y(r.elo) + 4}" text-anchor="${back ? 'end' : 'start'}">${esc(r.name)}</text>`; }).join('') + '</svg>';
    };
    new ResizeObserver(() => { if (Math.abs(box.clientWidth - width) > 2) { width = box.clientWidth; draw(); } }).observe(box);
  };
  const charts = () => document.querySelectorAll('[data-orders]').forEach(box => { if (!box.dataset.on) { box.dataset.on = 1; orders(box); } });
  charts(); document.addEventListener('htmx:afterSettle', charts);
})();
