/* PR nominations grid: the sets behind a score, and how it scrolls.
   The pop-up starts from a plain link, so without this script a click opens the same thing as a page. */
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
