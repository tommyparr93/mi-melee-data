"""Open pages of the running local site in Chrome at every width in the build plan and report problems:
script errors, missing files, sideways scroll, small text boxes and small tap targets on phones,
and text that prints on top of other text.

    python tools/check_pages.py http://127.0.0.1:8002 /tournaments/1710680 "/search/?q=fer" --out SHOTS_DIR
    ... --w 390 1440  --click ".hit"  --full  --tag open

Needs `pip install playwright` (any venv) and Chrome. Not part of the site.
"""
import argparse
import asyncio
import re
from pathlib import Path

from playwright.async_api import async_playwright

a = argparse.ArgumentParser()
a.add_argument('base')
a.add_argument('paths', nargs='+')
a.add_argument('--out', required=True)
a.add_argument('--w', type=int, nargs='+', default=[360, 390, 820, 1280, 1366, 1440, 1920])
a.add_argument('--click', action='append', default=[])
a.add_argument('--full', action='store_true')
a.add_argument('--tag', default='')
o = a.parse_args()
if not re.match(r'http://(127\.0\.0\.1|localhost):\d+$', o.base):
    raise SystemExit('Local servers only.')

PROBE = """() => {
  const seen = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && !e.closest('.sr, .skip') };
  const label = e => (e.className && typeof e.className === 'string' ? '.' + e.className.split(' ')[0] : e.tagName) + ' "' + (e.textContent || e.name || '').trim().slice(0, 24) + '"';
  const out = [], over = document.documentElement.scrollWidth - innerWidth;
  if (over > 0) out.push('SIDEWAYS ' + over + 'px ' + [...document.querySelectorAll('body *')].filter(e => seen(e) && e.getBoundingClientRect().right > innerWidth + 1).slice(0, 3).map(label));
  if (innerWidth <= 820) {
    const boxes = [...document.querySelectorAll('input:not([type=checkbox]):not([type=hidden]), select, textarea')].filter(e => seen(e) && parseFloat(getComputedStyle(e).fontSize) < 16);
    if (boxes.length) out.push('BOX UNDER 16px ' + boxes.slice(0, 3).map(label));
    const tap = [...document.querySelectorAll('button, .btn, summary, select, .top a')].filter(e => seen(e) && !e.matches('.hit') && e.getBoundingClientRect().height < 40);
    if (tap.length) out.push('SMALL TAP ' + tap.slice(0, 4).map(e => label(e) + ' ' + Math.round(e.getBoundingClientRect().height)));
    const bar = document.querySelector('.top'); if (bar && bar.offsetHeight > 64) out.push('TOP BAR ' + bar.offsetHeight + 'px');
  }
  // Leaf text boxes that overlap a sibling's text.
  const leaves = [...document.querySelectorAll('main *')].filter(e => seen(e) && !e.children.length && e.textContent.trim() && !e.closest('svg, select')).slice(0, 700)
    .map(e => { const g = document.createRange(); g.selectNodeContents(e); const r = g.getBoundingClientRect(), b = e.getBoundingClientRect(), clip = getComputedStyle(e).overflow !== 'visible';
      return { e, l: Math.max(r.left, clip ? b.left : -1e9), r: Math.min(r.right, clip ? b.right : 1e9), t: Math.max(r.top, clip ? b.top : -1e9), b: Math.min(r.bottom, clip ? b.bottom : 1e9) } });
  const hits = [];
  for (let i = 0; i < leaves.length; i++) for (let j = i + 1; j < Math.min(leaves.length, i + 14); j++) {
    const x = leaves[i], y = leaves[j];
    if (Math.min(x.r, y.r) - Math.max(x.l, y.l) > 2 && Math.min(x.b, y.b) - Math.max(x.t, y.t) > 5) hits.push(label(x.e) + ' on ' + label(y.e));
  }
  if (hits.length) out.push('TEXT ON TEXT ' + hits.length + ': ' + hits.slice(0, 3));
  return out;
}"""


async def one(browser, gate, path, width):
    async with gate:
        page = await browser.new_page(viewport={'width': width, 'height': 900})
        bad = []
        page.on('pageerror', lambda e: bad.append('JS ERROR ' + str(e)[:200]))
        page.on('response', lambda r: r.status >= 400 and bad.append(f'HTTP {r.status} {r.url[-70:]}'))
        try:
            await page.goto(o.base + path, timeout=30000)
            for selector in o.click:
                await page.locator(selector).first.click(timeout=4000)
                await page.wait_for_timeout(500)
            await page.wait_for_timeout(200)
            bad += await page.evaluate(PROBE)
            name = re.sub(r'[^a-z0-9]+', '-', path.lower()).strip('-') or 'home'
            await page.screenshot(path=Path(o.out) / f'{name}{"-" + o.tag if o.tag else ""}-{width}.png', full_page=o.full)
        except Exception as e:
            bad.append('FAILED ' + str(e)[:200])
        print('BAD' if bad else 'OK ', width, path, *bad, sep=' | ')
        await page.close()


async def main():
    Path(o.out).mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        browser = await p.chromium.launch(channel='chrome')
        gate = asyncio.Semaphore(10)
        await asyncio.gather(*[one(browser, gate, path, w) for path in o.paths for w in o.w])
        await browser.close()


asyncio.run(main())
