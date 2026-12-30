/* Adding replays. Without this script the form still sends the file; with it you see how far it is. */
(() => {
  const $ = (s, el = document) => el.querySelector(s), $$ = (s, el = document) => [...el.querySelectorAll(s)];
  document.documentElement.classList.add('has-js');

  /* --- checking an upload: open the set the address points at, and list the site's sets when a set is opened --- */
  const free = $('#free');
  if (free) document.addEventListener('toggle', e => {
    const select = e.target.matches('.us[open]') && $('select[name=match]', e.target);
    if (select && !$('optgroup', select) && $('option', free.content)) select.options[0].after(free.content.cloneNode(true));
  }, true);
  const asked = /^#rs-\d+$/.test(location.hash) && $(location.hash);
  if (asked) {
    for (let e = asked; e; e = e.parentElement) if (e.matches('details')) e.open = true;
    asked.scrollIntoView(); $('summary', asked).focus({ preventScroll: true });
  }
  document.addEventListener('click', e => { $$('.hits').forEach(box => { if (!box.parentElement.contains(e.target)) box.textContent = ''; }); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') $$('.hits').forEach(box => { box.textContent = ''; }); });

  /* --- sending --- */
  const form = $('#upload-form'); if (!form) return;
  const input = $('#archive'), max = +form.dataset.max, title = document.title, note = $('[data-note="1"]');
  let file = null, request = null, state = 'idle', samples = [];

  const size = n => n >= 1e9 ? `${(n / 1e9).toFixed(2)} GB` : n >= 1e6 ? `${Math.round(n / 1e6)} MB` : `${Math.max(1, Math.round(n / 1e3))} KB`;
  const left = s => { const m = Math.round(s / 60); return s < 60 ? 'Less than a minute left' : m < 90 ? `About ${m} minute${m === 1 ? '' : 's'} left` : `About ${Math.round(m / 6) / 10} hours left`; };
  const put = (what, text) => $$(`[data-${what}]`).forEach(e => { e.textContent = text; });
  const ask = on => { $('[data-ask-on]').hidden = !on; $('[data-ask-off]').hidden = on; };
  const show = next => {
    state = next; ask(false);
    $$('[data-state]').forEach(e => { e.hidden = e.dataset.state !== next; });
    const head = $(`[data-state=${next}] [data-title]`); if (head) head.focus({ preventScroll: true });
    if ($('#send').getBoundingClientRect().top < 0) $('#send').scrollIntoView();
    if (next !== 'sending') { document.title = title; note.textContent = ''; }
  };
  const stop = (why, what = '', { again = true, login = '' } = {}) => {
    request = null; show('stopped'); put('why', why); put('what', what);
    $('[data-do=again]').hidden = !again; $('[data-do=other]').classList.toggle('btn-main', !again && !login);
    const link = $('[data-login]'); link.hidden = !login; if (login) link.href = login;
  };

  const progress = (sent, total) => {
    const share = total ? sent / total : 0, percent = Math.floor(share * 100), now = performance.now();
    samples.push([now, sent]); while (samples.length > 2 && now - samples[0][0] > 8000) samples.shift();     // speed over the last 8 seconds
    const [then, had] = samples[0], speed = now > then ? (sent - had) / (now - then) * 1000 : 0, known = now - then > 1500 && speed > 0;
    put('percent', `${percent}%`); note.textContent = `${percent}%`; document.title = `${percent}% sent | MI Melee Stats`;
    put('left', share >= 1 ? 'Checking the file' : known ? left((total - sent) / speed) : '');
    put('sent', `${size(sent)} of ${size(total)} sent`);
    const bar = $('[data-state=sending] .progress'); bar.setAttribute('aria-valuenow', percent); $('i', bar).style.width = `${share * 100}%`;
  };

  const answer = xhr => {
    let said = {}; try { said = JSON.parse(xhr.responseText); } catch { /* not from our own page */ }
    if (xhr.status === 200 && said.url) { state = 'done'; location.href = said.url; return; }
    if (said.login) return stop(said.error, 'Log in, then send the file again.', { again: false, login: said.login });
    if (said.error) return stop(said.error, '', { again: false });
    if (xhr.status === 413) return stop('The file is too big.', `The most we can take is ${form.dataset.size}.`, { again: false });
    if (xhr.status === 403) return stop('This page is too old.', 'Reload it, then choose the file again.', { again: false });
    if (xhr.status === 404) return stop('Uploads are turned off right now.', '', { again: false });
    stop('The site didn’t answer properly.', 'Look under your uploads first. If it isn’t there, try again.');
  };

  const send = () => {
    const body = new FormData(), xhr = new XMLHttpRequest();
    ['csrfmiddlewaretoken', 'tournament'].forEach(name => body.append(name, form.elements[name].value)); body.append('archive', file, file.name);
    samples = []; let all = false;
    put('name', file.name); show('sending'); progress(0, file.size); $('#say').textContent = 'Sending. Keep this tab open.';
    xhr.open('POST', form.getAttribute('action')); xhr.setRequestHeader('X-Requested-With', 'replays-upload');
    xhr.upload.onprogress = e => { if (xhr === request) { all = e.loaded >= e.total; progress(Math.min(e.loaded, file.size), file.size); } };
    xhr.onload = () => { if (xhr === request) answer(xhr); };
    xhr.onerror = () => {
      if (xhr !== request) return;
      if (all) stop('The connection dropped at the very end.', 'Look under your uploads first. If it isn’t there, try again.');
      else stop('The connection dropped.', 'Trying again starts from the beginning.');
    };
    request = xhr; xhr.send(body);
  };

  const take = async chosen => {
    if (!chosen) return;
    file = chosen; put('name', file.name);
    if (!/\.zip$/i.test(file.name)) return stop('It isn’t a .zip.', 'Put the replays in one zip, then choose that.', { again: false });
    if (file.size > max) return stop('The file is too big.', `It is ${size(file.size)}. The most we can take is ${form.dataset.size}.`, { again: false });
    let start; try { start = new Uint8Array(await file.slice(0, 2).arrayBuffer()); } catch { return stop('That file can’t be opened.', 'Choose it again.', { again: false }); }
    if (start[0] !== 0x50 || start[1] !== 0x4B) return stop('It isn’t a .zip.', 'Put the replays in one zip, then choose that.', { again: false });
    send();
  };

  const act = {
    ask: () => { ask(true); $('[data-do=keep]').focus(); }, keep: () => { ask(false); $('[data-do=ask]').focus(); },
    cancel: () => { const xhr = request; request = null; if (xhr) xhr.abort(); input.value = ''; show('idle'); input.focus({ preventScroll: true }); $('#say').textContent = 'Upload stopped.'; },
    again: () => take(file), other: () => { input.value = ''; show('idle'); input.click(); },
  };
  document.addEventListener('click', e => { const button = e.target.closest('[data-do]'); if (button) act[button.dataset.do](); });
  input.addEventListener('change', () => take(input.files[0]));
  form.addEventListener('submit', e => { e.preventDefault(); take(input.files[0]); });

  /* Drop anywhere on the page. */
  const over = on => $('.drop').classList.toggle('over', on);
  addEventListener('dragover', e => { e.preventDefault(); over(state === 'idle'); });
  addEventListener('dragleave', e => { if (!e.relatedTarget) over(false); });
  addEventListener('drop', e => { e.preventDefault(); over(false); if ((state === 'idle' || state === 'stopped') && e.dataTransfer.files[0]) take(e.dataTransfer.files[0]); });
  addEventListener('beforeunload', e => { if (state === 'sending') e.preventDefault(); });
})();
