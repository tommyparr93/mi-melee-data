// Watch page: drives the embedded Slippi Lab viewer (an iframe on this site)
// through postMessage. Frame numbers are slippi-js frames (first frame -123,
// the game timer starts at 0). See frontend/slippilab/src/embed/bridge.ts.
(function () {
  'use strict';
  var dataEl = document.getElementById('watch-data');
  var iframe = document.getElementById('viewer');
  if (!dataEl || !iframe) { return; }
  var data = JSON.parse(dataEl.textContent);
  var ORIGIN = location.origin;
  var FIRST = -123;

  var state = {
    ready: false,
    game: data.startGame,
    frame: FIRST,
    lastFrame: null,
    playing: false,
    dragging: false,
    scope: 'game',
    currentHl: -1,
    advanceTimer: null,
  };
  var initialFrame = parseHashFrame();

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };
  var playBtn = $('#btn-play');
  var seek = $('#seek');
  var timeEl = $('#time');
  var message = $('#viewer-message');
  var autoAdvance = $('#auto-advance');
  var dlGame = $('#dl-game');

  function parseHashFrame() {
    var m = /(?:^|[#&])f=(-?\d+)/.exec(location.hash);
    return m ? parseInt(m[1], 10) : undefined;
  }

  function game(n) {
    for (var i = 0; i < data.games.length; i++) {
      if (data.games[i].number === n) { return data.games[i]; }
    }
    return null;
  }

  function clock(frame) {
    var s = Math.floor(Math.max(frame, 0) / 60);
    return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
  }

  function send(msg) {
    if (state.ready && iframe.contentWindow) {
      iframe.contentWindow.postMessage(msg, ORIGIN);
    }
  }

  function showMessage(html) {
    message.innerHTML = html;
    message.classList.remove('d-none');
  }

  function hideMessage() {
    message.classList.add('d-none');
    message.textContent = '';
  }

  function escapeHtml(text) {
    var div = document.createElement('div');
    div.textContent = text;
    return div.innerHTML;
  }

  // --- games ---------------------------------------------------------------
  function selectGame(n, frame) {
    var g = game(n);
    if (!g) { return; }
    cancelAdvance();
    state.game = n;
    state.frame = typeof frame === 'number' ? frame : FIRST;
    state.lastFrame = g.lastFrame;
    state.currentHl = -1;
    $$('.game-tabs [data-game]').forEach(function (b) {
      var on = parseInt(b.dataset.game, 10) === n;
      b.classList.toggle('active', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    $$('[data-highlights]').forEach(function (el) {
      el.classList.toggle('d-none', parseInt(el.dataset.highlights, 10) !== n);
    });
    showStats();
    if (dlGame && g.downloadUrl) { dlGame.href = g.downloadUrl; }
    var url = new URL(location.href);
    url.searchParams.set('g', n);
    url.hash = typeof frame === 'number' ? 'f=' + frame : '';
    history.replaceState(null, '', url);
    hideMessage();
    send({ type: 'load', url: g.url, frame: frame, autoplay: true });
    updateUI();
  }

  function showStats() {
    var key = state.scope === 'all' ? 'all' : String(state.game);
    $$('[data-stats]').forEach(function (el) {
      el.classList.toggle('d-none', el.dataset.stats !== key);
    });
    $$('[data-scope]').forEach(function (b) {
      b.classList.toggle('active', b.dataset.scope === state.scope);
    });
  }

  function nextGame() {
    var idx = data.games.indexOf(game(state.game));
    return data.games[idx + 1] || null;
  }

  function cancelAdvance() {
    if (state.advanceTimer) {
      clearTimeout(state.advanceTimer);
      state.advanceTimer = null;
    }
  }

  function onEnded() {
    var next = nextGame();
    if (!next || !autoAdvance || !autoAdvance.checked) { return; }
    showMessage('<div>Game ' + next.number + ' (' + escapeHtml(next.stage) + ') starts in 3 seconds.<br>' +
      '<button type="button" class="btn btn-sm btn-outline-secondary mt-2" id="cancel-advance">Stay on this game</button></div>');
    $('#cancel-advance').addEventListener('click', function () { cancelAdvance(); hideMessage(); });
    state.advanceTimer = setTimeout(function () { state.advanceTimer = null; selectGame(next.number); }, 3000);
  }

  // --- highlights ------------------------------------------------------------
  function highlights() {
    return (game(state.game) || {}).highlights || [];
  }

  function markCurrentHighlight() {
    var list = highlights();
    var idx = -1;
    for (var i = 0; i < list.length; i++) {
      if (state.frame >= list[i].seek && state.frame <= list[i].end + 30) { idx = i; }
    }
    if (idx === state.currentHl) { return; }
    state.currentHl = idx;
    var ol = $('[data-highlights="' + state.game + '"]');
    if (!ol) { return; }
    $$('button', ol).forEach(function (b) {
      b.classList.toggle('current', parseInt(b.dataset.index, 10) === idx);
    });
    var btn = idx >= 0 ? $('button[data-index="' + idx + '"]', ol) : null;
    if (btn) {
      // Scroll only the list, never the page.
      var top = btn.offsetTop - ol.offsetTop;
      if (top < ol.scrollTop || top > ol.scrollTop + ol.clientHeight - btn.offsetHeight) {
        ol.scrollTop = top - ol.clientHeight / 3;
      }
    }
  }

  function jumpHighlight(delta) {
    var list = highlights();
    if (!list.length) { return; }
    var target = null;
    if (delta > 0) {
      for (var i = 0; i < list.length; i++) { if (list[i].seek > state.frame + 5) { target = list[i]; break; } }
    } else {
      // Going back from inside a highlight goes to the one before it.
      for (var j = list.length - 1; j >= 0; j--) { if (list[j].seek < state.frame - 60) { target = list[j]; break; } }
    }
    if (target) { seekTo(target.seek, true); }
  }

  // --- playback ----------------------------------------------------------------
  function seekTo(frame, play) {
    cancelAdvance();
    hideMessage();
    state.frame = frame;
    send({ type: 'seek', frame: frame });
    if (play) { send({ type: 'play' }); }
    updateUI();
  }

  function togglePlay() {
    cancelAdvance();
    send({ type: state.playing ? 'pause' : 'play' });
  }

  function step(delta) {
    send({ type: 'step', delta: delta });
  }

  function setSpeed(value) {
    $$('[data-speed]').forEach(function (b) { b.classList.toggle('active', parseFloat(b.dataset.speed) === value); });
    send({ type: 'speed', value: value });
  }

  function updateUI() {
    playBtn.innerHTML = state.playing ? '&#10074;&#10074;' : '&#9654;&#xFE0E;';
    playBtn.setAttribute('aria-label', state.playing ? 'Pause' : 'Play');
    if (state.lastFrame !== null && state.lastFrame !== undefined) { seek.max = state.lastFrame; }
    if (!state.dragging) { seek.value = state.frame; }
    timeEl.textContent = clock(state.frame) + (state.lastFrame ? ' / ' + clock(state.lastFrame) : '');
    markCurrentHighlight();
  }

  function shareLink() {
    var url = new URL(location.href);
    url.searchParams.set('g', state.game);
    url.hash = 'f=' + state.frame;
    history.replaceState(null, '', url);
    var text = url.toString();
    var done = function () {
      var c = $('#copied');
      c.classList.remove('d-none');
      setTimeout(function () { c.classList.add('d-none'); }, 1500);
    };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done, function () { window.prompt('Copy this link', text); });
    } else {
      window.prompt('Copy this link', text);
    }
  }

  // --- messages from the viewer --------------------------------------------------
  window.addEventListener('message', function (event) {
    if (event.origin !== ORIGIN || event.source !== iframe.contentWindow) { return; }
    var m = event.data;
    if (!m || m.source !== 'slippilab') { return; }
    switch (m.type) {
      case 'ready':
        state.ready = true;
        var speedBtn = $('.speed-group .active');
        if (speedBtn) { send({ type: 'speed', value: parseFloat(speedBtn.dataset.speed) }); }
        selectGame(state.game, initialFrame);
        initialFrame = undefined;
        break;
      case 'loaded':
        state.lastFrame = m.lastFrame;
        hideMessage();
        updateUI();
        break;
      case 'frame':
        state.frame = m.frame;
        state.playing = m.playing;
        updateUI();
        break;
      case 'ended':
        state.playing = false;
        updateUI();
        onEnded();
        break;
      case 'error':
        showMessage('<div><strong>The replay could not be shown.</strong><br>' + escapeHtml(String(m.message || '')) + '</div>');
        break;
      case 'highlight':
        jumpHighlight(m.delta);
        break;
    }
  });

  // The viewer announces itself; if it never does, say so instead of a blank box.
  setTimeout(function () {
    if (!state.ready) {
      showMessage('<div>The replay viewer did not start. Try reloading the page.</div>');
    }
  }, 15000);

  // --- controls --------------------------------------------------------------------
  playBtn.addEventListener('click', togglePlay);
  $$('[data-step]').forEach(function (b) {
    b.addEventListener('click', function () { step(parseInt(b.dataset.step, 10)); });
  });
  $$('[data-speed]').forEach(function (b) {
    b.addEventListener('click', function () { setSpeed(parseFloat(b.dataset.speed)); });
  });
  $('#btn-prev-hl').addEventListener('click', function () { jumpHighlight(-1); });
  $('#btn-next-hl').addEventListener('click', function () { jumpHighlight(1); });
  $('#btn-share').addEventListener('click', shareLink);
  $$('.game-tabs [data-game]').forEach(function (b) {
    b.addEventListener('click', function () { selectGame(parseInt(b.dataset.game, 10)); });
  });
  $$('[data-scope]').forEach(function (b) {
    b.addEventListener('click', function () { state.scope = b.dataset.scope; showStats(); });
  });
  $$('.hl-list button[data-seek]').forEach(function (b) {
    b.addEventListener('click', function () { seekTo(parseInt(b.dataset.seek, 10), true); });
  });
  seek.addEventListener('pointerdown', function () { state.dragging = true; });
  seek.addEventListener('pointerup', function () { state.dragging = false; });
  seek.addEventListener('input', function () {
    state.frame = parseInt(seek.value, 10);
    send({ type: 'seek', frame: state.frame });
    timeEl.textContent = clock(state.frame) + (state.lastFrame ? ' / ' + clock(state.lastFrame) : '');
  });
  window.addEventListener('hashchange', function () {
    var f = parseHashFrame();
    if (typeof f === 'number' && f !== state.frame) { seekTo(f, false); }
  });

  // Same shortcuts as inside the viewer, for when the page (not the iframe) has focus.
  document.addEventListener('keydown', function (e) {
    if (e.ctrlKey || e.metaKey || e.altKey) { return; }
    var t = e.target;
    if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)) { return; }
    switch (e.key) {
      case ' ': case 'k': case 'K':
        if (t && t.tagName === 'BUTTON' && e.key === ' ') { return; }
        e.preventDefault(); togglePlay(); break;
      case 'ArrowLeft': case 'j': case 'J':
        e.preventDefault(); seekTo(Math.max(FIRST, state.frame - 120), false); break;
      case 'ArrowRight': case 'l': case 'L':
        e.preventDefault(); seekTo(state.frame + 120, false); break;
      case ',': step(-1); break;
      case '.': step(1); break;
      case ';': jumpHighlight(-1); break;
      case "'": jumpHighlight(1); break;
      case 'f': case 'F':
        if (iframe.requestFullscreen) { iframe.requestFullscreen().catch(function () {}); }
        break;
    }
  });
})();
