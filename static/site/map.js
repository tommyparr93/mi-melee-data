/* The events map: names beside the dots, and a dot that lights up with its row. The dots are plain links. */
(() => {
  const maps = [...document.querySelectorAll('.mimap')];

  /* Name a place only where the name fits: right of its dot, left of it, or above. Bigger dots go first. */
  const label = svg => {
    svg.querySelectorAll('text').forEach(text => text.remove());
    const box = svg.viewBox.baseVal, unit = box.width / (svg.clientWidth || 1), zoom = +svg.dataset.zoom || 1;
    const size = Math.max(11, 13 * unit), used = [];     // map units, but never under 13px on the screen
    const dots = [...svg.querySelectorAll('.dot')].map(link => { const c = link.querySelector('circle'); return { link, c, x: +c.getAttribute('cx'), y: +c.getAttribute('cy') }; });
    dots.forEach(d => { d.r = +(d.c.dataset.r = d.c.dataset.r || d.c.getAttribute('r')) * (zoom > 1 ? 2 : 1); d.c.setAttribute('r', d.r); used.push([d.x - d.r, d.y - d.r, d.r * 2, d.r * 2]); });
    dots.forEach(d => {
      const w = d.link.dataset.label.length * size * .56, h = size * 1.15;
      for (const [side, x, y] of [['start', d.x + d.r + 5, d.y], ['end', d.x - d.r - 5, d.y], ['middle', d.x, d.y - d.r - size * .65]]) {
        const b = [side === 'start' ? x : side === 'end' ? x - w : x - w / 2, y - h / 2, w, h];
        if (b[0] < box.x || b[0] + w > box.x + box.width || used.some(u => b[0] < u[0] + u[2] && u[0] < b[0] + w && b[1] < u[1] + u[3] && u[1] < b[1] + h)) continue;
        used.push(b);
        const text = document.createElementNS('http://www.w3.org/2000/svg', 'text');
        Object.entries({ x, y: y + size * .35, 'text-anchor': side, 'font-size': size, 'aria-hidden': true }).forEach(([k, v]) => text.setAttribute(k, v));
        text.textContent = d.link.dataset.label; d.link.append(text); break;
      }
    });
  };
  let width = 0;
  if (maps[0]) new ResizeObserver(() => { if (Math.abs(maps[0].clientWidth - width) > 4) { width = maps[0].clientWidth; maps.forEach(label); } }).observe(maps[0]);

  /* Pointing at a row lights its dot, and the other way round. */
  const light = event => {
    const from = event.target.closest && event.target.closest('[data-place]');
    document.querySelectorAll('[data-place].lit').forEach(el => el.classList.remove('lit'));
    if (from) document.querySelectorAll(`[data-place="${from.dataset.place}"]`).forEach(el => el.classList.add('lit'));
  };
  document.addEventListener('pointerover', light); document.addEventListener('focusin', light);
})();
