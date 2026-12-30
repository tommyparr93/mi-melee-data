/* Watch page: drives the replay viewer (an iframe on this site) through postMessage, as
   static/js/replays/watch.js does on the old look. Frames are Slippi frames: the first is -123 and
   the game clock starts at 0. The messages are listed in frontend/slippilab/src/embed/bridge.ts. */
(() => {
  const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
  const data = JSON.parse($('#watch-data').textContent), viewer = $('#viewer'), message = $('#viewer-message');
  const play = $('#btn-play'), seek = $('#seek'), auto = $('#auto-advance'), share = $('#btn-share'), FIRST = -123;
  const now = { ready: false, game: data.startGame, frame: FIRST, last: null, playing: false, dragging: false, scope: 'game', lit: -2, timer: null };

  const gameOf = n => data.games.find(g => g.number === n);
  const clock = frame => { const s = Math.floor(Math.max(frame, 0) / 60); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
  const hashFrame = () => { const m = /(?:^|[#&])f=(-?\d+)/.exec(location.hash); return m ? +m[1] : undefined; };
  const send = what => { if (now.ready && viewer.contentWindow) viewer.contentWindow.postMessage(what, location.origin); };
  let start = hashFrame();

  /* a message over the viewer: a title, an optional line, an optional button */
  const say = (title, text, button, act) => {
    message.textContent = '';
    message.append(Object.assign(document.createElement('b'), { textContent: title }));
    if (text) message.append(Object.assign(document.createElement('span'), { textContent: text }));
    if (button) { const b = Object.assign(document.createElement('button'), { type: 'button', className: 'btn', textContent: button }); b.addEventListener('click', act); message.append(b); }
    message.hidden = false;
  };
  const quiet = () => { message.hidden = true; };
  const stay = () => { clearTimeout(now.timer); now.timer = null; };

  const draw = () => {
    play.classList.toggle('playing', now.playing); play.setAttribute('aria-label', now.playing ? 'Pause' : 'Play');
    if (now.last != null) seek.max = now.last;
    if (!now.dragging) seek.value = now.frame;
    seek.setAttribute('aria-valuetext', clock(now.frame));
    $('#time').textContent = clock(now.frame); $('#end').textContent = now.last == null ? '' : clock(now.last);
    let lit = -1; gameOf(now.game).highlights.forEach((h, i) => { if (now.frame >= h.seek && now.frame <= h.end + 30) lit = i; });
    if (lit !== now.lit) { now.lit = lit; $$(`[data-highlights="${now.game}"] .hl`).forEach((b, i) => b.classList.toggle('on', i === lit)); }
  };
  const stats = () => {
    const key = now.scope === 'all' ? 'all' : String(now.game);
    $$('[data-stats]').forEach(e => { e.hidden = e.dataset.stats !== key; });
    $$('[data-scope]').forEach(b => b.setAttribute('aria-pressed', b.dataset.scope === now.scope));
  };
  const address = frame => { const url = new URL(location.href); url.searchParams.set('g', now.game); url.hash = frame == null ? '' : `f=${frame}`; history.replaceState(null, '', url); return url.toString(); };

  const pick = (n, frame) => {
    const g = gameOf(n); if (!g) return;
    stay(); quiet();
    Object.assign(now, { game: n, frame: frame ?? FIRST, last: g.lastFrame, lit: -2 });
    $$('tr[data-game]').forEach(r => { const on = +r.dataset.game === n; r.classList.toggle('on', on); r.querySelector('button').setAttribute('aria-pressed', on); });
    $$('[data-highlights]').forEach(e => { e.hidden = +e.dataset.highlights !== n; });
    $$('.marks').forEach(e => { e.hidden = +e.dataset.for !== n; });
    $('#hl-game').textContent = `game ${n}`; stats();
    const file = $('#dl-game'); if (file && g.downloadUrl) file.href = g.downloadUrl;
    address(frame); send({ type: 'load', url: g.url, frame, autoplay: true }); draw();
  };
  const go = (frame, run) => { stay(); quiet(); now.frame = frame; send({ type: 'seek', frame }); if (run) send({ type: 'play' }); draw(); };
  const toggle = () => { stay(); send({ type: now.playing ? 'pause' : 'play' }); };
  const jump = by => {
    const list = gameOf(now.game).highlights;
    // Going back from inside a highlight goes to the one before it.
    const to = by > 0 ? list.find(h => h.seek > now.frame + 5) : [...list].reverse().find(h => h.seek < now.frame - 60);
    if (to) go(to.seek, true);
  };
  const full = () => { if (viewer.requestFullscreen) viewer.requestFullscreen().catch(() => {}); };
  const ended = () => {
    const next = data.games[data.games.indexOf(gameOf(now.game)) + 1];
    if (!next || !auto.checked) return;
    say(`Game ${next.number} starts in 3 seconds`, next.stage, 'Stay on this game', () => { stay(); quiet(); });
    now.timer = setTimeout(() => { now.timer = null; pick(next.number); }, 3000);
  };

  addEventListener('message', e => {
    if (e.origin !== location.origin || e.source !== viewer.contentWindow || !e.data || e.data.source !== 'slippilab') return;
    const m = e.data;
    if (m.type === 'ready') { now.ready = true; quiet(); send({ type: 'speed', value: +$('[data-speed][aria-pressed=true]').dataset.speed }); pick(now.game, start); start = undefined; }
    if (m.type === 'loaded') { now.last = m.lastFrame; quiet(); draw(); }
    if (m.type === 'frame') { now.frame = m.frame; now.playing = m.playing; draw(); }
    if (m.type === 'ended') { now.playing = false; draw(); ended(); }
    if (m.type === 'error') say('The replay could not be shown.', String(m.message || ''));
    if (m.type === 'highlight') jump(m.delta);
  });
  // The viewer says when it is ready. If it never does, say so instead of leaving an empty box.
  setTimeout(() => { if (!now.ready) say('The replay viewer did not start.', '', 'Reload the page', () => location.reload()); }, 15000);

  play.addEventListener('click', toggle);
  $('#btn-prev').addEventListener('click', () => jump(-1)); $('#btn-next').addEventListener('click', () => jump(1)); $('#btn-full').addEventListener('click', full);
  $$('[data-step]').forEach(b => b.addEventListener('click', () => send({ type: 'step', delta: +b.dataset.step })));
  $$('[data-speed]').forEach(b => b.addEventListener('click', () => { $$('[data-speed]').forEach(x => x.setAttribute('aria-pressed', x === b)); send({ type: 'speed', value: +b.dataset.speed }); }));
  $$('tr[data-game]').forEach(r => r.addEventListener('click', () => pick(+r.dataset.game)));
  $$('[data-scope]').forEach(b => b.addEventListener('click', () => { now.scope = b.dataset.scope; stats(); }));
  $$('[data-seek]').forEach(b => b.addEventListener('click', () => {
    go(+b.dataset.seek, true);
    if ($('.stage').getBoundingClientRect().top < 0 || $('.stage').getBoundingClientRect().bottom > innerHeight) $('#watch').scrollIntoView({ block: 'start' });
  }));
  seek.addEventListener('pointerdown', () => { now.dragging = true; });
  ['pointerup', 'pointercancel'].forEach(n => seek.addEventListener(n, () => { now.dragging = false; }));
  seek.addEventListener('input', () => go(+seek.value));
  share.addEventListener('click', async () => {
    const link = address(now.frame), was = share.textContent;
    try { await navigator.clipboard.writeText(link); share.textContent = 'Copied'; setTimeout(() => { share.textContent = was; }, 1500); } catch { prompt('Copy this link', link); }
  });
  addEventListener('hashchange', () => { const f = hashFrame(); if (f !== undefined && f !== now.frame) go(f); });

  /* the viewer's own keys, for when the page has the focus */
  document.addEventListener('keydown', e => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest('input:not([type=range]):not([type=checkbox]), textarea, select, [contenteditable]')) return;
    const key = e.key.toLowerCase();
    if (key === ' ' && e.target.closest('button, a, summary, input')) return;
    if (key.startsWith('arrow') && e.target === seek) return;       // the slider moves itself
    const act = { ' ': toggle, k: toggle, arrowleft: () => go(Math.max(FIRST, now.frame - 120)), j: () => go(Math.max(FIRST, now.frame - 120)), arrowright: () => go(now.frame + 120), l: () => go(now.frame + 120),
      ',': () => send({ type: 'step', delta: -1 }), '.': () => send({ type: 'step', delta: 1 }), ';': () => jump(-1), "'": () => jump(1), f: full }[key];
    if (act) { e.preventDefault(); act(); }
  });
  draw();
})();
