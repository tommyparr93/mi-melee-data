/* Stats and records: small behaviours for its filters and charts. HTMX swaps the page's parts. */
(() => {
  /* A season and a year are two ways to say when: picking a season drops the year. */
  document.addEventListener('htmx:configRequest', event => {
    if (event.detail.elt.matches('.st-pick') && event.detail.parameters.season) delete event.detail.parameters.year;
  });

  /* Phones: slide the years so the chosen one is in view. */
  const showYear = () => document.querySelectorAll('.yrs [aria-current]').forEach(year => { const strip = year.parentElement; strip.scrollLeft = year.offsetLeft - (strip.clientWidth - year.offsetWidth) / 2; });
  showYear(); document.addEventListener('htmx:afterSettle', showYear);
})();
