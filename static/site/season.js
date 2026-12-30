/* Power rankings: every season's graphic side by side, or one season's leaderboard.
   The address follows the open season. Without this script the switch and the arrows are plain links. */
(() => {
  const root = document.querySelector('.rk');
  if (!root) return;
  const $ = (selector, el = document) => el.querySelector(selector), $$ = (selector, el = document) => [...el.querySelectorAll(selector)];
  const calm = matchMedia('(prefers-reduced-motion: reduce)');
  const plainClick = event => event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey;
  const track = $('.rk-track'), items = $$('.rk-item'), pick = $('#rk-pick'), order = items.map(item => item.dataset.season);
  const item = id => items[order.indexOf(id)], list = () => root.dataset.mode === 'list';
  const address = id => item(id).dataset.url + (list() ? '?view=list' : '');
  let current = root.dataset.current;

  /* --- videos: with a still, nothing loads until the video is wanted --- */
  const play = (video, sound) => {
    if (!video.getAttribute('src')) video.src = video.dataset.video;
    video.controls = true;
    video.muted = !sound;
    video.parentElement.classList.add('playing');
    video.play().catch(() => {});
  };
  const stop = video => { video.pause(); video.controls = false; video.parentElement.classList.remove('playing'); };
  const playMiddle = () => { const video = $('.rk-item.on video'); if (video && video.paused && !calm.matches && !list()) play(video); };
  track.addEventListener('click', event => {
    const button = event.target.closest('.rk-play');
    if (!button || !plainClick(event)) return;
    event.preventDefault();
    const video = $('video', button.parentElement);
    play(video, true);
    video.focus();
  });
  const seen = new IntersectionObserver(entries => entries.forEach(entry => { if (!entry.isIntersecting && !document.fullscreenElement) stop(entry.target); }));
  $$('video', track).forEach(video => {
    seen.observe(video);
    if (!video.poster) video.addEventListener('loadedmetadata', () => { if (video.videoHeight) video.parentElement.style.setProperty('--ratio', video.videoWidth / video.videoHeight); });
  });

  /* --- the graphic as big as the screen allows --- */
  const big = $('#rk-full'), picture = $('img', big), actual = $('[data-actual]', big);
  const setActual = on => { big.classList.toggle('full', on); actual.setAttribute('aria-pressed', on); actual.textContent = on ? 'Fit to screen' : 'Full size'; };
  const offer = () => { if (!big.classList.contains('full')) actual.hidden = picture.naturalWidth <= picture.clientWidth + 1; };
  track.addEventListener('click', event => {
    const link = event.target.closest('[data-full]');
    if (!link || !plainClick(event)) return;
    event.preventDefault();
    const small = $('img', link);
    picture.alt = small.alt;
    for (const side of ['width', 'height']) picture.setAttribute(side, small.getAttribute(side));
    picture.src = link.href;
    setActual(false);
    big.showModal();
    offer();
    $('[data-close]', big).focus();
    big.addEventListener('close', () => link.focus({ preventScroll: true }), { once: true });
  });
  actual.addEventListener('click', () => setActual(!big.classList.contains('full')));
  picture.addEventListener('load', offer);
  addEventListener('resize', () => { if (big.open) offer(); });
  big.addEventListener('click', event => { if (event.target.closest('[data-close]') || event.target === big) big.close(); });

  /* --- leaderboards: the page comes with one, the others are asked for when they are opened --- */
  const asked = new Set([current]);
  const panel = id => $(`[data-panel="${id}"]`, root);
  const reveal = () => $$('[data-panel]', root).forEach(el => { el.hidden = el.dataset.panel !== current; });
  const ask = async id => {
    if (!id || asked.has(id)) return;
    asked.add(id);
    panel(id)?.remove();        // a try that failed
    root.insertAdjacentHTML('beforeend', `<div class="rk-soon" data-panel="${id}" hidden><p class="empty">Loading…</p></div>`);
    let html;
    try {
      const answer = await fetch(item(id).dataset.url, { headers: { 'HX-Request': 'true' } });
      if (!answer.ok) throw new Error(answer.status);
      html = await answer.text();
    } catch {
      asked.delete(id);       // coming back to it tries again
      html = `<div class="rk-soon" data-panel="${id}"><p class="empty">That didn’t load. <a href="${item(id).dataset.url}?view=list">Open it as a page</a>.</p></div>`;
    }
    panel(id).outerHTML = html;
    reveal();
  };
  const need = async () => {      // the open one first, then the ones next to it, so the arrows are quick
    const id = current, at = order.indexOf(id);
    const open = list() || item(id).hasAttribute('data-bare') ? ask(id) : null;
    reveal();
    await open;
    if (list() && id === current) { ask(order[at + 1]); ask(order[at - 1]); }
  };

  /* --- which season is open --- */
  const remember = () => {
    history.replaceState(history.state, '', address(current));
    document.title = `${item(current).dataset.name} power rankings | MI Melee Stats`;
    const at = order.indexOf(current);
    $$('[data-go]').forEach(arrow => { const next = order[at + Number(arrow.dataset.go)]; if (next) arrow.href = address(next); else arrow.removeAttribute('href'); });
    $$('[data-turn]').forEach(link => { link.href = item(current).dataset.url + (link.dataset.turn ? '?view=list' : ''); });
  };
  const settle = id => {
    if (id !== current) { current = id; pick.value = id; $('[data-status]').textContent = item(id).dataset.name; }
    items.forEach(el => {
      const on = el.dataset.season === id, video = $('video', el);
      el.classList.toggle('on', on);
      $$('a', el).forEach(link => { link.tabIndex = on ? 0 : -1; });
      if (video && !on) stop(video);
    });
    remember();
    need();
  };

  /* The strip scrolls and snaps by itself; whatever is in the middle is the open season. */
  const middle = el => el.offsetLeft + el.offsetWidth / 2 - track.clientWidth / 2;
  const slide = (id, now) => {
    const far = Math.abs(order.indexOf(id) - order.indexOf(current)) > 1;
    track.scrollTo({ left: middle(item(id)), behavior: now || far || calm.matches ? 'instant' : 'smooth' });
  };
  const move = id => { if (list()) settle(id); else slide(id); };
  let wait;
  track.addEventListener('scroll', () => {
    if (list()) return;
    const at = track.scrollLeft, near = items.reduce((a, b) => Math.abs(middle(b) - at) < Math.abs(middle(a) - at) ? b : a);
    if (!near.classList.contains('on')) settle(near.dataset.season);
    clearTimeout(wait);
    wait = setTimeout(playMiddle, 250);
  }, { passive: true });
  track.addEventListener('click', event => {
    const el = event.target.closest('.rk-item');
    if (!el || el.classList.contains('on')) return;
    event.preventDefault();
    event.stopPropagation();
    move(el.dataset.season);
  }, true);

  const step = by => { const next = order[order.indexOf(current) + by]; if (next) move(next); };
  $$('[data-go]').forEach(arrow => arrow.addEventListener('click', event => { if (plainClick(event)) { event.preventDefault(); step(Number(arrow.dataset.go)); } }));
  document.addEventListener('keydown', event => {
    if (big.open || !['ArrowLeft', 'ArrowRight'].includes(event.key) || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.target.closest('input, select, textarea, video')) return;
    event.preventDefault();
    step(event.key === 'ArrowLeft' ? -1 : 1);
  });
  pick.addEventListener('change', () => move(pick.value));
  $$('[data-turn]').forEach((link, _, all) => link.addEventListener('click', event => {
    if (!plainClick(event)) return;
    event.preventDefault();
    const open = current;
    root.dataset.mode = link.dataset.turn;
    all.forEach(other => { if (other === link) other.setAttribute('aria-current', 'true'); else other.removeAttribute('aria-current'); });
    if (list()) $$('video', track).forEach(stop); else slide(open, true);
    settle(open);
    playMiddle();
  }));

  pick.value = current;       // the browser may put back an old choice
  settle(current);
  slide(current, true);
  playMiddle();
  addEventListener('resize', () => { if (!list()) slide(current, true); });
})();
