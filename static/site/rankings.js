/* Power rankings: the graphic that grows, the sets behind a score, and how the grid scrolls.
   Both pop-ups start from plain links, so without this script a click opens the same thing as a page. */
(() => {
  /* Opens a <dialog>. Escape closes it by itself; so do a click outside its content and [data-close]. */
  const open = (dialog, link) => {
    dialog.showModal();
    dialog.addEventListener('close', () => link.focus({ preventScroll: true }), { once: true });
  };
  document.querySelectorAll('dialog').forEach(dialog => {
    let outside = false;    // a drag that only ends outside is not a click there
    dialog.addEventListener('pointerdown', event => { outside = event.target === dialog; });
    dialog.addEventListener('click', event => {
      if (event.target.closest('[data-close]') || (event.target === dialog && outside)) dialog.close();
    });
  });
  const plainClick = event => event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey;

  /* The season's graphic grows from where it sits on the page. */
  const small = document.querySelector('[data-grow]'), big = small && document.getElementById(small.dataset.grow);
  if (big) {
    const picture = big.querySelector('img'), full = big.querySelector('[data-full]');
    const setFull = on => { big.classList.toggle('full', on); full.setAttribute('aria-pressed', on); full.textContent = on ? 'Fit to screen' : 'Full size'; };
    const offerFull = () => { if (!big.classList.contains('full')) full.hidden = picture.naturalWidth <= picture.clientWidth + 1; };
    small.addEventListener('click', event => {
      if (!plainClick(event)) return;
      event.preventDefault();
      setFull(false);
      open(big, small);
      offerFull();
      big.querySelector('[data-close]').focus();
      if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
      const from = small.firstElementChild.getBoundingClientRect(), to = picture.getBoundingClientRect();
      if (!to.width) return;
      const x = from.x + from.width / 2 - to.x - to.width / 2, y = from.y + from.height / 2 - to.y - to.height / 2;
      picture.animate([{ transform: `translate(${x}px, ${y}px) scale(${from.width / to.width})` }, { transform: 'none' }], { duration: 220, easing: 'ease-out' });
    });
    full.addEventListener('click', () => setFull(!big.classList.contains('full')));
    addEventListener('resize', () => { if (big.open) offerFull(); });
  }

  /* A score on the grid opens the sets behind it. */
  const pop = document.getElementById('sets');
  if (pop) {
    const body = pop.querySelector('.pop-b');
    let asked = 0;
    document.addEventListener('click', async event => {
      const link = event.target.closest('[data-sets]');
      if (!link || !plainClick(event)) return;
      event.preventDefault();
      const mine = ++asked;
      body.innerHTML = '<p class="empty">Loading…</p>';
      open(pop, link);
      let html;
      try {
        const answer = await fetch(link.href, { headers: { 'HX-Request': 'true' } });
        if (!answer.ok) throw new Error(answer.status);
        html = await answer.text();
      } catch {
        html = '<p class="empty">That didn’t load. <a href="">Open it as a page</a>.</p>';
      }
      if (mine !== asked) return;     // another score was clicked meanwhile
      body.innerHTML = html;
      const page = body.querySelector('a[href=""]');
      if (page) page.href = link.href;
      pop.scrollTop = 0;
    });
  }

  /* Where the whole grid fits across, the page scrolls and there is no box inside it. */
  const box = document.querySelector('.grid-b');
  if (box) {
    const table = box.firstElementChild;
    const fit = () => {
      const fits = table.offsetWidth <= box.clientWidth + 1;
      box.classList.toggle('fits', fits);
      if (fits) box.removeAttribute('tabindex'); else box.tabIndex = 0;
    };
    new ResizeObserver(fit).observe(box);
    fit();
  }
})();
