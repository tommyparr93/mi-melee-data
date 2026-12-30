"""Open every address the site has ever used and check it lands on the right page.

    python tools/check_addresses.py http://127.0.0.1:8000

Needs a site with the new look on for everyone and real data behind it (the ids below).
Standard library only. Exits with 1 when something is wrong.
"""
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

# (address, where it must end up, text the page must have)
SAME = None
PAGES = [
    ('/', SAME, 'Melee in Michigan'),
    ('/player', SAME, '<h1>Players</h1>'), ('/player?q=ferr', SAME, 'Ferrety'), ('/player?page=2', SAME, '<h1>Players</h1>'),
    ('/regions', SAME, '<h1>Players</h1>'), ('/player/500427/', SAME, 'Ferrety'),
    ('/player/500427', '/player/500427/', 'Ferrety'),
    ('/player/500427/?tab=elo', SAME, 'Ferrety'), ('/player/500427/?tab=tournaments', SAME, 'Ferrety'),
    ('/player/500427/?tab=stages', SAME, 'Ferrety'), ('/player/500427/?tab=replays', SAME, 'Ferrety'),
    ('/player/500427/?pr_season=10', SAME, 'Ferrety'), ('/player/500427/?pr_view=1', SAME, 'Ferrety'),
    ('/tournaments', SAME, '<h1>Events</h1>'), ('/tournaments?view=table', SAME, '<h1>Events</h1>'),
    ('/tournaments?view=cards&page=3', SAME, '<h1>Events</h1>'), ('/tournaments?series=meat', SAME, 'MEAT'),
    ('/tournaments?pr_season=10', SAME, '<h1>Events</h1>'), ('/tournaments?place=walker', SAME, 'Walker'),
    ('/tournaments?tier=1&min_entrants=32&sort=-entrants', SAME, '<h1>Events</h1>'),
    ('/tournaments/1354624', SAME, 'players'), ('/tournaments/1247386', SAME, 'players'),
    ('/series/', SAME, 'By series'), ('/series/?active=1', SAME, 'By series'), ('/series/moonwalkers/', SAME, 'Moonwalkers'),
    ('/pr_season/10', SAME, '2026 Dawn'), ('/pr_season/11', SAME, 'Still being played'),
    ('/pr-eligible-players/', SAME, 'PR nominations'), ('/pr-table/', SAME, '<h1'),
    ('/analytics/', SAME, '<h1'), ('/analytics/?tab=records', SAME, '<h1'), ('/analytics/?tab=pr', SAME, '<h1'),
    ('/analytics/?tab=h2h', '/compare/', 'Compare two players'),
    ('/analytics/?tab=h2h&p1=500427&p2=36330', '/compare/?p1=500427&p2=36330', 'Every set'),
    ('/elo/', '/player', '<h1>Players</h1>'), ('/elo/?region=all', '/player?region=all', '<h1>Players</h1>'),
    ('/elo/?season=10', SAME, 'Elo'), ('/journey/', SAME, 'Journey'), ('/search/?q=ferrety', SAME, 'Ferrety'),
    ('/about/elo/', SAME, 'Elo'), ('/accounts/login/', SAME, 'Log in'), ('/accounts/signup/', SAME, 'New accounts are closed'),
    ('/accounts/password/reset/', SAME, 'assword'), ('/robots.txt', SAME, 'Sitemap'), ('/sitemap.xml', SAME, 'urlset'),
]
MISSING = ['/player/999999999/', '/tournaments/999999999', '/series/no-such-series/', '/pr_season/9999']
STAFF_ONLY = ['/seasons/', '/seasons/add/', '/series/review/', '/tournament_form', '/join_duplicate']


def fetch(address):
    try:
        with urllib.request.urlopen(address, timeout=60) as response:
            return response.status, response.url, response.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as error:
        return error.code, error.url, ''


def problem(base, address, end, text):
    status, url, body = fetch(base + address)
    if status != 200:
        return f'answered {status}'
    if url != base + (end or address):
        return f'went to {url[len(base):]}'
    return '' if text in body else f'does not say "{text}"'


def main(base):
    with ThreadPoolExecutor(4) as pool:
        found = list(pool.map(lambda page: (page[0], problem(base, *page)), PAGES))
        found += pool.map(lambda a: (a, '' if fetch(base + a)[0] == 404 else 'should be "not found"'), MISSING)
        found += pool.map(lambda a: (a, '' if fetch(base + a)[0] in (403, 404) or '/login' in fetch(base + a)[1]
                                     else 'is open to visitors'), STAFF_ONLY)
    for address, wrong in found:
        print('OK ' if not wrong else 'BAD', address, wrong)
    bad = sum(bool(wrong) for _, wrong in found)
    print(f'{len(found)} addresses, {bad} wrong')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1].rstrip('/')))
