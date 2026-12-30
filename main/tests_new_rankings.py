"""Tests for the Rankings part of the new look: seasons, nominations, the grid and the error pages."""
import re
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import OperationalError
from django.test import Client, SimpleTestCase

from main import elo, views_errors
from main.models import Player, PRSeason, PRSeasonResult, Tournament
from main.tests_new_look import NewLookBase

BROWSER = {'HTTP_ACCEPT': 'text/html,application/xhtml+xml,*/*;q=0.8'}


class Base(NewLookBase):
    def setUp(self):
        super().setUp()
        self.now = PRSeason.objects.create(name='Fall 2026 Power Rankings', start_date='2026-07-01', end_date='2026-12-31',
                                           region_code=self.mi, is_active=True)
        for player, rank in ((self.ann, '1'), (self.cat, '2'), (self.dan, '3')):
            PRSeasonResult.objects.create(player=player, pr_season=self.season, rank=rank)
        Player.objects.filter(id__in=[1, 2, 3]).update(pr_eligible=True)
        Tournament.objects.filter(id=102).update(pr_season=self.now)

    def member(self, **kw):
        user = get_user_model().objects.create_user('someone', password='pw', **kw)
        self.client.force_login(user)


class SeasonTests(Base):
    GRAPHIC = {'url': '/media/x.png', 'absolute_url': 'http://testserver/media/x.png', 'width': 2000, 'height': 1000,
               'video_url': None, 'video_type': None}

    def test_no_small_text(self):
        elo.recompute_ratings()
        for season in (self.season, self.now):
            html = self.page(f'/pr_season/{season.id}').content.decode()
            for words in ('Jan 1, 2026', 'Jul 1, 2026', 'came 1st', 'climbed', 'not the power ranking', 'not the ranking', 'hortlist'):
                self.assertNotIn(words, html)

    def test_no_ranking_says_so(self):
        response = self.page(f'/pr_season/{self.now.id}?view=list')
        self.assertContains(response, '<h2>Still being played</h2>')
        self.assertContains(response, 'See the PR nominations')
        PRSeasonResult.objects.all().delete()
        self.assertContains(self.page(f'/pr_season/{self.season.id}'), '<h2>No ranking</h2>')

    def test_the_graphic_grows_here_and_is_a_link_without_script(self):
        with mock.patch('main.views_rankings._season_graphic', return_value=self.GRAPHIC):
            html = self.page(f'/pr_season/{self.season.id}').content.decode()
        self.assertRegex(html, r'<a class="rk-open" href="/media/x.png" data-full')
        self.assertIn('--ratio:2.0', html)
        self.assertIn('<meta property="og:image" content="http://testserver/media/x.png">', html)
        self.assertNotIn('_blank', html)

    def test_a_video_waits_and_is_a_link_without_script(self):
        video = {**self.GRAPHIC, 'video_url': '/media/x.mp4', 'video_type': 'video/mp4'}
        with mock.patch('main.views_rankings._season_graphic', return_value=video):
            html = self.page(f'/pr_season/{self.season.id}').content.decode()
            self.assertIn('data-video="/media/x.mp4" poster="/media/x.png" preload="none"', html)
            self.assertIn('<a class="rk-play" href="/media/x.mp4"', html)
        with mock.patch('main.views_rankings._season_graphic', return_value={**video, 'url': None, 'absolute_url': None}):
            html = self.page(f'/pr_season/{self.season.id}').content.decode()
            self.assertIn('<video src="/media/x.mp4" preload="metadata"', html)      # no still: its own first frame

    def test_the_switch_and_the_arrows_are_links(self):
        graphics, boards = (self.page(f'/pr_season/{self.season.id}{end}') for end in ('', '?view=list'))
        self.assertContains(graphics, 'data-mode=""')
        self.assertContains(boards, 'data-mode="list"')
        self.assertContains(graphics, f'aria-label="Newer season" href="/pr_season/{self.now.id}"')
        self.assertContains(boards, f'aria-label="Newer season" href="/pr_season/{self.now.id}?view=list"')
        self.assertContains(self.page(f'/pr_season/{self.now.id}'), 'aria-label="Newer season">')      # nothing newer

    def test_only_the_open_leaderboard_is_worked_out(self):
        older = PRSeason.objects.create(name='Older', start_date='2020-01-01', region_code=self.season.region_code)
        PRSeasonResult.objects.create(player=self.ann, pr_season=older, rank='1')
        response = self.page(f'/pr_season/{self.season.id}')
        self.assertContains(response, 'data-season=', count=3)
        self.assertContains(response, 'data-panel=', count=1)
        part = self.client.get(f'/pr_season/{older.id}', HTTP_HX_REQUEST='true')
        self.assertContains(part, f'data-panel="{older.id}"', count=1)
        self.assertNotContains(part, '<html')
        self.assertIn('HX-Request', part['Vary'])


class NominationsTests(Base):
    def test_new_name_everywhere(self):
        for url in ('/pr-eligible-players/', '/pr-table/', '/pr-eligible-players/?q=zzz', '/pr-table/?p1=1&p2=3'):
            html = self.page(url).content.decode()
            self.assertIn('<h1>PR nominations</h1>', html)
            self.assertNotIn('shortlist', html.replace('/shortlist', '').lower())
            self.assertNotIn('lead-p', html)
        PRSeason.objects.update(is_active=False)
        Player.objects.update(pr_eligible=False)
        for url in ('/pr-eligible-players/', '/pr-table/'):
            self.assertContains(self.page(url), 'Nobody is nominated yet')

    def test_old_orders_and_name_filter(self):
        for key in ('name', 'wr', 'total', 'mi', 'oos'):
            self.assertEqual(self.page(f'/pr-eligible-players/?ordering={key}').context['sort'], key)
        rows = self.page('/pr-eligible-players/?q=an').context['rows']
        self.assertEqual([r['name'] for r in rows], ['Ann'])
        self.assertContains(self.page('/pr-eligible-players/?q=zzz'), 'No players match')

    def test_every_column_sorts_both_ways(self):
        for key in ('name', 'sets', 'wr', 'mi', 'oos', 'total'):
            first = self.page(f'/pr-eligible-players/?ordering={key}')
            turned = self.page(f'/pr-eligible-players/?ordering=-{key}')
            self.assertContains(first, f'href="?ordering=-{key}"')          # a second click turns it round
            self.assertContains(turned, f'href="?ordering={key}"')
            self.assertContains(first, 'aria-sort=', count=1)
            ways = [re.search(r'aria-sort="(\w+)"', page.content.decode())[1] for page in (first, turned)]
            self.assertEqual(sorted(ways), ['ascending', 'descending'])
        names = [r['name'] for r in self.page('/pr-eligible-players/?ordering=-name').context['rows']]
        self.assertEqual(names, sorted(names, reverse=True))

    def test_players_without_sets_stay_last_and_the_filter_keeps_the_order(self):
        Player.objects.update(pr_eligible=True)
        for key in ('wr', '-wr', 'total', '-total'):
            empty = [r['record']['percent'] is None for r in self.page(f'/pr-eligible-players/?ordering={key}').context['rows']]
            self.assertIn(True, empty)
            self.assertIn(False, empty)
            self.assertEqual(empty, sorted(empty))
        response = self.page('/pr-eligible-players/?ordering=-wr&q=a')
        self.assertContains(response, '<option value="-wr" selected>Lowest win rate')
        self.assertContains(response, '?q=a&amp;ordering=total')
        self.assertEqual(self.page('/pr-eligible-players/?ordering=-nope').context['sort'], 'name')

    def test_edit_links_are_for_staff(self):
        self.assertNotContains(self.page('/pr-eligible-players/'), '/admin/main/player/')
        self.member()
        self.assertNotContains(self.page('/pr-eligible-players/'), '/admin/main/player/')
        self.client.logout()
        self.staff()
        self.assertContains(self.page('/pr-eligible-players/'), '/admin/main/player/1/change/')

    def test_twenty_rows_then_show_more(self):
        self.assertNotContains(self.page('/pr-eligible-players/'), 'data-show')
        for n in range(20):
            Player.objects.create(id=100 + n, name=f'P{n:02}', pr_eligible=True)
        response = self.page('/pr-eligible-players/')
        self.assertEqual([len(part) for part in response.context['parts']], [20, 3])
        self.assertContains(response, 'data-show="more-rows"')

    def test_elo_is_never_mentioned(self):
        self.switches(elo_page='off')
        for url in ('/pr-eligible-players/', '/pr-table/', '/pr-table/?p1=1&p2=3', f'/pr_season/{self.now.id}'):
            self.assertNotContains(self.page(url), 'Elo')


class GridTests(Base):
    def setUp(self):
        super().setUp()
        self.make(5, self.two, self.cat, self.ann, self.cat, 3, 1)
        self.make(6, self.two, self.ann, self.cat, self.ann, None, None)            # reported without a score
        self.make(7, self.two, self.ann, self.cat, self.ann, counts=False)          # not a PR set
        self.make(8, self.two, self.ann, self.cat, self.cat, -1, 0)                 # a DQ
        self.make(9, self.one, self.ann, self.cat, self.ann)                        # another season

    def sets(self, one, two, **kw):
        return self.client.get(f'/pr-table/?p1={one}&p2={two}', **kw)

    def test_every_score_adds_up_to_the_sets_behind_it(self):
        html = self.page('/pr-table/').content.decode()
        found = re.findall(r'<a href="/pr-table/\?p1=(\d+)&amp;p2=(\d+)" data-sets[^>]*>(\d+)–(\d+)</a>', html)
        self.assertEqual(sorted(found), [('1', '3', '2', '1'), ('3', '1', '1', '2')])
        for one, two, wins, losses in found:
            pair = self.sets(one, two, HTTP_HX_REQUEST='true').context['pair']
            self.assertEqual((pair['wins'], pair['losses'], len(pair['sets'])), (int(wins), int(losses), int(wins) + int(losses)))

    def test_the_pop_up_shows_each_set(self):
        response = self.sets(1, 3, HTTP_HX_REQUEST='true')
        self.assertTemplateNotUsed(response, 'base_new.html')
        self.assertContains(response, '2–1')
        self.assertContains(response, '<b>Cat</b> 3–1')     # the winner's games first
        self.assertContains(response, '<b>Ann</b> won')
        self.assertContains(response, 'Aug 1, 2026', count=3)
        self.assertContains(response, '/compare/?p1=1&amp;p2=3')
        self.assertIn('HX-Request', response['Vary'])

    def test_compare_link_follows_its_switch(self):
        self.switches(analytics_access='off')
        self.assertNotContains(self.sets(1, 3), '/compare/')

    def test_without_script_it_is_a_page(self):
        response = self.sets(1, 3)
        self.assertTemplateUsed(response, 'main/ui/grid.html')
        self.assertContains(response, 'class="card pair"')

    def test_names_both_ways_are_links(self):
        html = self.page('/pr-table/').content.decode()
        link = f'href="/player/1/?tab=h2h&amp;pr=1&amp;season={self.now.id}"'
        self.assertEqual(html.count(link), 2)
        self.assertIn('Ben &lt;b&gt;', html)

    def test_strangers_and_silly_pairs(self):
        self.assertContains(self.sets(1, 2), 'No sets between them')
        for one, two in ((1, 1), (1, 4), (1, 999), ('x', 1), ('', '')):
            self.assertEqual(self.sets(one, two).status_code, 404)
        self.assertEqual(self.client.get('/pr-table/?p1=1').status_code, 404)
        PRSeason.objects.update(is_active=False)
        self.assertEqual(self.sets(1, 3).status_code, 404)
        self.page('/pr-table/')


class OldLookTests(Base):
    LEVEL = 'off'

    def test_the_old_pages_still_answer(self):
        self.member(is_staff=True, is_superuser=True)
        for url, template in ((f'/pr_season/{self.season.id}', 'main/pr_season_detail.html'),
                              ('/pr-eligible-players/', 'main/pr_eligible_players.html'), ('/pr-table/', 'main/pr-table.html')):
            self.assertTemplateUsed(self.page(url), template)

    def test_errors_stay_djangos_own(self):
        self.assertContains(self.client.get('/nope/', **BROWSER), '<h1>Not Found</h1>', status_code=404, html=True)
        self.member()
        self.assertContains(self.client.get('/join_duplicate', **BROWSER), '<h1>403 Forbidden</h1>', status_code=403, html=True)
        strict = Client(enforce_csrf_checks=True)
        self.assertContains(strict.post('/accounts/login/', **BROWSER), 'CSRF verification failed', status_code=403)
        with mock.patch('main.views_rankings.get_object_or_404', side_effect=RuntimeError), \
                mock.patch('main.views.PrSeasonDetailView.get_object', side_effect=RuntimeError):
            self.client.raise_request_exception = False
            response = self.client.get(f'/pr_season/{self.season.id}', **BROWSER)
        self.assertContains(response, 'Server Error (500)', status_code=500)


class ErrorPageTests(Base):
    PAGE = 'main/ui/errors_page.html'

    def test_not_found(self):
        response = self.client.get('/nope/', **BROWSER)
        self.assertContains(response, 'Page not found', status_code=404)
        self.assertContains(response, 'action="/search/"', status_code=404)
        self.assertIn('Cookie', response['Vary'])
        self.assertTemplateUsed(self.client.get('/player/999999/', **BROWSER), self.PAGE)

    def test_pictures_and_htmx_get_the_short_answer(self):
        for headers in ({}, {'HTTP_ACCEPT': 'image/*,*/*;q=0.8'}, {**BROWSER, 'HTTP_HX_REQUEST': 'true'}):
            response = self.client.get('/nope/', **headers)
            self.assertEqual(response.status_code, 404)
            self.assertTemplateNotUsed(response, self.PAGE)

    def test_no_access(self):
        self.member()
        response = self.client.get('/join_duplicate', **BROWSER)
        self.assertContains(response, 'Your account doesn’t have access to it.', status_code=403)

    def test_failed_form_check(self):
        strict = Client(enforce_csrf_checks=True)
        response = strict.post('/accounts/login/', HTTP_REFERER='http://testserver/accounts/login/?next=/player', **BROWSER)
        self.assertContains(response, 'That didn’t go through', status_code=403)
        self.assertContains(response, 'href="http://testserver/accounts/login/?next=/player"', status_code=403)
        away = strict.post('/accounts/login/', HTTP_REFERER='https://evil.example/', **BROWSER)
        self.assertNotContains(away, 'evil.example', status_code=403)

    def test_server_error(self):
        self.client.raise_request_exception = False
        with mock.patch('main.views_rankings.get_object_or_404', side_effect=RuntimeError):
            response = self.client.get(f'/pr_season/{self.season.id}', **BROWSER)
        self.assertContains(response, 'Something went wrong', status_code=500)


class NoDatabaseTests(SimpleTestCase):
    """SimpleTestCase refuses every query, like a database that is down."""

    def test_the_500_page_needs_no_database(self):
        from django.test import RequestFactory
        request = RequestFactory().get('/', **BROWSER)
        with mock.patch('main.views_errors.new_look', side_effect=OperationalError):
            response = views_errors.server_error(request)
        self.assertContains(response, 'Something went wrong', status_code=500)
        self.assertContains(response, 'action="/search/"', status_code=500)


class StaffLookTests(Base):
    LEVEL = 'staff'

    def test_only_staff_who_switched_get_the_new_error_page(self):
        self.assertTemplateNotUsed(self.client.get('/nope/', **BROWSER), ErrorPageTests.PAGE)
        self.staff()
        self.client.post('/look/', {'look': 'new'})
        self.assertTemplateUsed(self.client.get('/nope/', **BROWSER), ErrorPageTests.PAGE)
