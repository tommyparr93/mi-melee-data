/* Small behaviours shared by every page on the new look. No framework; HTMX does the loading. */
(() => {
  const $ = (selector, el = document) => el.querySelector(selector);
  const $$ = (selector, el = document) => [...el.querySelectorAll(selector)];

  /* Rows that open: <button data-expand aria-controls="panel-id">. HTMX fills the panel on the first click. */
  const setOpen = (button, open) => {
    button.setAttribute('aria-expanded', open);
    document.getElementById(button.getAttribute('aria-controls')).hidden = !open;
  };
  document.addEventListener('click', event => {
    const row = event.target.closest('[data-expand]');
    if (row) {
      const open = row.getAttribute('aria-expanded') !== 'true';
      // The podium shows one player's sets at a time, so they always belong to the lit card.
      const podium = row.closest('.podium');
      if (podium && open) $$('[aria-expanded=true]', podium).forEach(other => setOpen(other, false));
      setOpen(row, open);
    }
    const more = event.target.closest('[data-show]');
    if (more) {
      const box = document.getElementById(more.dataset.show);
      box.hidden = false;
      more.remove();
      const first = $('button, a', box);
      if (first) first.focus({ preventScroll: true });
    }
    /* isTrusted: a list picks its first row with a click of its own, which must not shut the menu. */
    $$('details.more[open]').forEach(menu => { if (event.isTrusted && !menu.contains(event.target) && !(phone.matches && menu === moreLinks)) menu.open = false; });
  });

  /* A list beside the page starts at the open item. */
  $$('.pane').forEach(pane => {
    const current = $('.pic[aria-current]', pane);
    if (current) pane.scrollTop = Math.max(0, current.offsetTop - 170);
  });

  /* Phones: slide the tab strip so the open tab is in view. */
  const showTab = () => $$('.tabs [aria-current]').forEach(tab => { const strip = tab.parentElement; strip.scrollLeft = tab.offsetLeft - (strip.clientWidth - tab.offsetWidth) / 2; });
  showTab(); document.addEventListener('htmx:afterSettle', showTab);

  /* A new tab starts at its top, but the page only moves when you had scrolled past the tabs. */
  document.addEventListener('htmx:afterSwap', event => {
    const from = event.detail.requestConfig && event.detail.requestConfig.elt;
    if (!from || !from.matches('.tabs a')) return;
    const start = event.detail.target.getBoundingClientRect().top + scrollY - top.offsetHeight;
    if (scrollY > start) scrollTo({ top: start, behavior: 'instant' });
  });

  /* A list with a panel beside it. Wide screens: a click on the bar shows that row in the panel
     (HTMX loads it). Narrow ones show no panel, so the bar opens the page, like its name does. */
  const wide = () => $('#peek') && ($('#peek').getClientRects().length > 0 || (!!$('.beside.shut') && innerWidth > 1180));
  const pick = button => {
    $$('.bar[data-on]').forEach(bar => bar.removeAttribute('data-on'));
    if (button) button.closest('.bar').dataset.on = '';
  };
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-peek]');
    if (!button) return;
    if (wide()) { const beside = $('.beside.shut'); if (beside) beside.classList.remove('shut'); pick(button); $('#peek').scrollTop = 0; } else location.href = button.dataset.peek;
  });
  if ($('#peek')) {
    pick($('#list [data-peek]'));
    document.addEventListener('htmx:afterSettle', event => {
      if (event.detail.target.id !== 'list') return;
      const first = $('#list [data-peek]');
      if (first && wide() && !$('.beside.shut')) first.click();
      if (!first) $('#peek').innerHTML = '<p class="empty">Nothing to show here yet.</p>';
    });
  }

  document.addEventListener('click', event => { const shut = event.target.closest('[data-shut]'); if (shut) { shut.closest('.beside').classList.add('shut'); pick(null); } });

  /* Players: tick two of them to compare. A third tick replaces the first. */
  const tray = $('#tray'), chosen = new Map();
  if (tray) {
    const boxes = () => $$('[data-pick]').forEach(box => { box.checked = chosen.has(box.dataset.pick); });
    const draw = () => {
      const [a, b] = [...chosen]; tray.hidden = !a; tray.textContent = ''; if (!a) return;
      const link = Object.assign(document.createElement(b ? 'a' : 'span'), { textContent: b ? `Compare ${a[1]} and ${b[1]}` : `${a[1]} picked. Tick one more player to compare.` });
      if (b) { link.className = 'btn btn-main'; link.href = `${tray.dataset.to}?p1=${a[0]}&p2=${b[0]}`; }
      const clear = Object.assign(document.createElement('button'), { type: 'button', className: 'btn', textContent: 'Clear' });
      clear.addEventListener('click', () => { chosen.clear(); boxes(); draw(); });
      tray.append(link, clear);
    };
    document.addEventListener('change', event => {
      const box = event.target.closest('[data-pick]'); if (!box) return;
      if (box.checked) chosen.set(box.dataset.pick, box.dataset.name); else chosen.delete(box.dataset.pick);
      if (chosen.size > 2) chosen.delete([...chosen.keys()][0]);
      boxes(); draw();
    });
    document.addEventListener('htmx:afterSettle', boxes);
  }

  /* Phones: a list's filters stay behind one button, unless one of them is in use. */
  $$('form.filters').forEach(form => {
    const boxes = $$('select, [type=checkbox]', form), button = $('.btn-f', form);
    if (!button) return;
    const shut = on => { form.classList.toggle('shut', on); button.setAttribute('aria-expanded', !on); };
    shut(!boxes.some(box => box.type === 'checkbox' ? box.checked : box.selectedIndex > 0));
    button.addEventListener('click', () => shut(!form.classList.contains('shut')));
  });

  /* "More filters" says how many of the filters inside it are in use. */
  $$('form .more-f').forEach(menu => {
    const boxes = $$('select, [type=checkbox]', menu), badge = document.createElement('b');
    const count = () => {
      const used = boxes.filter(box => box.type === 'checkbox' ? box.checked : box.selectedIndex > 0).length;
      badge.textContent = used; badge.setAttribute('aria-label', used + ' in use');
      if (used) $('summary', menu).append(badge); else badge.remove();
    };
    menu.addEventListener('change', count); count();
  });

  /* Bar charts: the line above names the bar under the pointer, and the busiest one otherwise. */
  $$('[data-bars]').forEach(chart => {
    const bars = $$('[data-read]', chart), read = $('.bar-read', chart);
    const name = bar => { bars.forEach(b => b.classList.toggle('on', b === bar)); const [day, count] = bar.dataset.read.split(': '); read.textContent = day + ': '; read.append(Object.assign(document.createElement('b'), { textContent: count })); };
    const rest = () => name(bars.find(b => b.matches('.best')));
    bars.forEach(bar => { bar.addEventListener('pointerenter', () => name(bar)); bar.addEventListener('focus', () => name(bar)); bar.addEventListener('blur', rest); });
    $('.att', chart).addEventListener('pointerleave', rest); rest();
  });

  /* Phones: a long list of past events starts short. */
  $$('[data-all]').forEach(button => button.addEventListener('click', () => { const list = button.parentElement; list.classList.add('all'); const next = $('.pic.late', list); if (next) next.focus({ preventScroll: true }); }));

  /* Password boxes get a Show button. */
  $$('.acct-card input[type=password]').forEach(box => {
    const wrap = document.createElement('div'), button = document.createElement('button');
    wrap.className = 'pw'; button.type = 'button'; button.textContent = 'Show'; button.setAttribute('aria-label', 'Show the password');
    box.replaceWith(wrap); wrap.append(box, button);
    button.addEventListener('click', () => { const hidden = box.type === 'password'; box.type = hidden ? 'text' : 'password'; button.textContent = hidden ? 'Hide' : 'Show'; button.setAttribute('aria-label', hidden ? 'Hide the password' : 'Show the password'); });
  });

  /* A select that goes to the picked page. */
  $$('form[data-go] select').forEach(box => box.addEventListener('change', () => { location.href = box.value; }));

  /* Leave empty boxes out of the address when a filter form asks for its results. */
  document.addEventListener('htmx:configRequest', event => {
    const sent = event.detail.parameters;
    if (event.detail.elt.matches('form[data-filters]')) Object.keys(sent).forEach(key => { if (sent[key] === '') delete sent[key]; });
  });

  /* PR view stays on from page to page. The Back button can bring up a page from before the last flip: load that again. */
  const checkPrView = () => {
    const button = $('[data-pr-view]');
    if (button && (button.dataset.prView === '1') !== /(^|; )pr_view=1/.test(document.cookie)) location.reload();
  };
  window.addEventListener('pageshow', event => event.persisted && checkPrView());
  document.addEventListener('htmx:historyRestore', checkPrView);

  /* A failed load says so instead of "Loading" forever, and the next click tries again. */
  ['htmx:responseError', 'htmx:sendError'].forEach(name => document.addEventListener(name, event => {
    const button = event.detail.elt, panel = event.detail.target;
    if (!button.matches('[data-expand]')) return;
    panel.innerHTML = '<p class="empty">That didn’t load. <a href="">Reload the page</a> to try again.</p>';
  }));

  /* Phones: one button opens the menu, one opens the search box over the bar. */
  const top = $('.top'), menuButton = $('[data-open-menu]'), searchButton = $('[data-open-search]');
  const openMenu = on => { top.classList.toggle('menu-open', on); menuButton.setAttribute('aria-expanded', on); };
  const moreLinks = $('.mainnav details');
  const phone = matchMedia('(max-width: 960px)');
  const fit = () => { moreLinks.open = phone.matches; if (!phone.matches) { openMenu(false); top.classList.remove('searching'); } };  // on a phone the extra links are just listed
  phone.addEventListener('change', fit); fit();
  menuButton.addEventListener('click', () => openMenu(!top.classList.contains('menu-open')));
  searchButton.addEventListener('click', () => { openMenu(false); top.classList.add('searching'); $('.search input').focus(); });
  $('.search-x').addEventListener('click', () => { top.classList.remove('searching'); searchButton.focus(); });
  document.addEventListener('click', event => { if (!top.contains(event.target)) { openMenu(false); top.classList.remove('searching'); } });

  /* Search in the top bar: "/" jumps to it, arrows walk the results, Enter opens the picked one
     (or the full results page when none is picked). */
  const search = $('.search'), input = $('input', search), pop = $('.searchpop', search);
  let at = -1;
  const options = () => $$('[role=option]', pop);
  const show = on => {
    pop.hidden = !on; input.setAttribute('aria-expanded', on);
    at = -1; input.removeAttribute('aria-activedescendant');
    options().forEach(option => option.removeAttribute('aria-selected'));
  };
  pop.addEventListener('htmx:afterSwap', () => show(!!input.value.trim() && search.contains(document.activeElement)));
  input.addEventListener('input', () => { if (!input.value.trim()) show(false); });
  input.addEventListener('focus', () => { if (input.value.trim() && pop.children.length) show(true); });
  document.addEventListener('click', event => { if (!search.contains(event.target)) show(false); });
  search.addEventListener('focusout', event => { if (event.relatedTarget && !search.contains(event.relatedTarget)) show(false); });
  search.addEventListener('submit', event => { if (!input.value.trim()) event.preventDefault(); });
  input.addEventListener('keydown', event => {
    const found = pop.hidden ? [] : options();
    if (event.key === 'Escape') show(false);
    if (event.key === 'Enter' && found[at]) { event.preventDefault(); location.href = found[at].href; }
    if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && found.length) {
      event.preventDefault();
      at = event.key === 'ArrowDown' ? (at + 1) % found.length : (at <= 0 ? found.length : at) - 1;
      found.forEach((option, i) => option.setAttribute('aria-selected', i === at));
      found[at].scrollIntoView({ block: 'nearest' });
      input.setAttribute('aria-activedescendant', found[at].id);
    }
  });
  document.addEventListener('keydown', event => {
    if (event.key === '/' && !event.target.closest('input, textarea, select, [contenteditable]')) { event.preventDefault(); input.focus(); }
    if (event.key !== 'Escape') return;
    if (top.classList.contains('menu-open')) { openMenu(false); menuButton.focus(); }
    if (top.classList.contains('searching')) { top.classList.remove('searching'); searchButton.focus(); }
    $$('details.more[open]').forEach(menu => { if (phone.matches && menu === moreLinks) return; menu.open = false; $('summary', menu).focus(); });
  });
})();
