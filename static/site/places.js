/* Places over time at one series, on the player page. Plain SVG, no library, same look as chart.js.
   <div data-places="json-id"> reads [[date, place, event id, event name, players], ...], oldest first.
   1st is at the top. The step from 1st to 2nd is as big as from 9th to 17th, like in a bracket. */
(() => {
  const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const time = s => +new Date(s + 'T12:00');
  const nice = s => new Date(s + 'T12:00').toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
  const ordinal = n => n + (n % 100 > 10 && n % 100 < 14 ? 'th' : ['th', 'st', 'nd', 'rd'][n % 10] || 'th');

  /* Open that event in the list below, showing the rest of the list first if it is in there. */
  const open = (box, id) => {
    const list = box.parentElement, button = list.querySelector(`[aria-controls="ev-${id}"]`);
    if (!button) return;
    if (button.closest('[hidden]')) list.querySelector('[data-show]').click();
    if (button.getAttribute('aria-expanded') !== 'true') button.click();
    button.focus({ preventScroll: true });
    button.closest('.run').scrollIntoView({ block: 'center', behavior: 'smooth' });
  };

  const chart = (box, points) => {
    const t = points.map(p => time(p[0])), deepest = Math.max(4, ...points.map(p => p[1]));
    const draw = () => {
      const w = box.clientWidth, h = 170, left = 40, right = 12, top = 14, bottom = 26, size = points.length > w / 9 ? 3.2 : 4.5, tall = size * 1.6;
      const x = a => left + (a - t[0]) / (t.at(-1) - t[0] || 1) * (w - left - right);
      const y = place => top + Math.log2(place) / Math.log2(deepest) * (h - top - bottom);
      let marks = '', last = -99;
      for (const place of [1, 2, 3, 5, 9, 17, 33, 65, 129, 257, 513]) {
        if (place > deepest || y(place) - last < 19) continue;
        last = y(place);
        marks += `<line class="grid" x1="${left}" x2="${w - right}" y1="${last}" y2="${last}"/><text x="${left - 8}" y="${last + 4}" text-anchor="end">${ordinal(place)}</text>`;
      }
      const first = new Date(t[0]).getFullYear(), end = new Date(t.at(-1)).getFullYear(), every = Math.max(1, Math.ceil((end - first) / (w / 70)));
      for (let year = first + 1; year <= end; year += every) {
        const at = x(+new Date(year, 0, 1));
        if (at > left + 10 && at < w - right - 14) marks += `<line class="grid" x1="${at}" x2="${at}" y1="${top}" y2="${h - bottom}"/><text x="${at}" y="${h - 8}" text-anchor="middle">${year}</text>`;
      }
      const wins = points.filter(p => p[1] === 1).length, best = Math.min(...points.map(p => p[1]));
      box.innerHTML = `<svg class="chart" width="${w}" height="${h}" tabindex="0" role="img" aria-label="Places at ${esc(box.dataset.name)}: ${points.length} events, ${wins ? `won ${wins}` : `best ${ordinal(best)}`}. Arrow keys step through them, Enter opens one.">${marks}
        <path class="line" d="${points.map((p, i) => `${i ? 'L' : 'M'}${x(t[i]).toFixed(1)} ${y(p[1]).toFixed(1)}`).join('')}"/>
        ${points.map((p, i) => p[1] === 1 ? `<path class="dot win" d="M${x(t[i]).toFixed(1)} ${y(1) - tall}l${tall} ${tall}l${-tall} ${tall}l${-tall} ${-tall}z"/>` : `<circle class="dot" cx="${x(t[i]).toFixed(1)}" cy="${y(p[1]).toFixed(1)}" r="${size}"/>`).join('')}</svg><div class="tip" role="status" hidden></div>`;
      const svg = box.firstElementChild, tip = box.lastElementChild, dots = [...svg.querySelectorAll('.dot')];
      let at = points.length - 1;
      const show = i => {
        at = i;
        const [date, place, , name, players] = points[i], px = x(t[i]), py = y(place);
        dots.forEach((dot, n) => dot.classList.toggle('on', n === i));
        tip.hidden = false;
        tip.innerHTML = `<b>${ordinal(place)}</b>${players ? ` of ${players}` : ''}<br>${esc(name)}<br><small>${nice(date)}</small>`;
        tip.style.left = Math.max(0, Math.min(w - tip.offsetWidth, px - tip.offsetWidth / 2)) + 'px';
        tip.style.top = (py > tip.offsetHeight ? py - tip.offsetHeight + 2 : py + 28) + 'px';
      };
      const hide = () => { tip.hidden = true; dots.forEach(dot => dot.classList.remove('on')); };
      const near = e => { const px = e.clientX - svg.getBoundingClientRect().left; return t.reduce((best, a, i) => Math.abs(x(a) - px) < Math.abs(x(t[best]) - px) ? i : best, 0); };
      svg.onpointermove = svg.onpointerdown = e => show(near(e)); svg.onpointerleave = hide; svg.onblur = hide; svg.onfocus = () => show(at);
      // A tap only shows the event. A mouse click opens it.
      svg.onclick = e => { if (e.pointerType === 'mouse') open(box, points[near(e)][2]); };
      svg.onkeydown = e => {
        if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') { e.preventDefault(); show(Math.max(0, Math.min(points.length - 1, at + (e.key === 'ArrowLeft' ? -1 : 1)))); }
        if (e.key === 'Enter') { e.preventDefault(); open(box, points[at][2]); }     // or the same key press would close it again
      };
    };
    let width = 0;
    new ResizeObserver(() => { if (box.clientWidth && Math.abs(box.clientWidth - width) > 2) { width = box.clientWidth; draw(); } }).observe(box);
  };

  const start = () => document.querySelectorAll('[data-places]').forEach(box => {
    if (box.dataset.on) return;
    box.dataset.on = 1; chart(box, JSON.parse(document.getElementById(box.dataset.places).textContent));
  });
  document.addEventListener('htmx:afterSettle', start);
})();
