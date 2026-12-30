"""Tests for Stats on the new look: /analytics/ and its tabs, three players side by side, and /elo/ back in time."""
import datetime
import re

from django.contrib.auth import get_user_model
from django.core.cache import cache

from main import elo, stats_book
from main.models import Character, Game, Player, PRSeason, PRSeasonResult, Set, SetRating, Stage, Tournament
from main.tests_new_look import NewLookBase

TABS = ('records', 'scene', 'one', 'pr', 'elo', 'stages')


class StatsBase(NewLookBase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.switches(analytics_access='public', elo_analytics='public', stage_analytics='public')
        Tournament.objects.update(region_code=self.mi, city='Lansing', entrant_count=12)

    def stats(self, query=''):
        return self.page(f'/analytics/{query}')

    def record(self, response, key):
        return next((r for r in response.context['records'] if r['key'] == key), None)

    def crowd(self):
        """Thirty rated sets each for Ann and Ben, Ann winning, so both have a settled Elo."""
        for n in range(30):
            event = Tournament.objects.create(id=200 + n, name=f'Night {n}', date=datetime.date(2026, 3, 1) + datetime.timedelta(days=n),
                                              pr_season=self.season, region_code=self.mi, city='Flint', entrant_count=8)
            self.make(100 + n, event, self.ann, self.ben, self.ann if n < 25 else self.ben)
        elo.recompute_ratings()
        cache.clear()

    def games(self):
        self.fox, self.marth = (Character.objects.create(id=n, name=name) for n, name in ((901, 'Foxy'), (902, 'Marthy')))
        stage = Stage.objects.create(id=31, name='Battle Field', short_name='BF', is_legal=True)
        for n in range(1, 7):
            Game.objects.create(set_id=1, game_number=n, stage=stage, winner=self.ann if n < 6 else self.ben,
                                player1_character=self.fox, player2_character=self.marth)


class EveryTabTests(StatsBase):
    def test_every_tab_answers_a_visitor_a_member_and_staff(self):
        self.crowd()
        self.games()
        for who in ('visitor', 'member', 'staff'):
            if who != 'visitor':
                self.client.force_login(get_user_model().objects.create_user(who, password='pw', is_staff=who == 'staff'))
            for tab in TABS:
                for extra in ('', f'&season={self.season.id}', '&year=2026'):
                    with self.subTest(who=who, tab=tab, extra=extra):
                        response = self.stats(f'?tab={tab}{extra}')
                        self.assertTemplateUsed(response, 'main/ui/stats_page.html')
                        self.assertEqual(response.context['tab'], tab)

    def test_every_tab_with_no_results_at_all(self):
        Set.objects.all().delete()
        Tournament.objects.all().delete()
        elo.recompute_ratings()
        cache.clear()
        for tab in TABS:
            with self.subTest(tab=tab):
                self.assertNotContains(self.stats(f'?tab={tab}'), '<b>None')

    def test_a_swap_sends_only_the_inside(self):
        response = self.stats_swap('?tab=scene')
        self.assertTemplateNotUsed(response, 'main/ui/stats_page.html')
        self.assertNotContains(response, '<html')
        self.assertIn('HX-Target', response['Vary'])

    def stats_swap(self, query):
        return self.page(f'/analytics/{query}', headers={'HX-Request': 'true', 'HX-Target': 'stats'})

    def test_old_addresses(self):
        for query in ('?tab=general', '?tab=nonsense', '?season=all', '?tab=records&year=all', '?season=99999', '?year=1890', '?season=²'):
            with self.subTest(query=query):
                self.assertEqual(self.stats(query).context['tab'], 'records')
        both = self.stats(f'?year=2025&season={self.season.id}').context
        self.assertEqual((both['season'], both['year']), (self.season, None))       # a season wins
        context = self.stats('?tab=pr&top_n=30&min_sets=5').context
        self.assertEqual((context['top_n'], context['min_sets']), (30, 5))
        context = self.stats('?tab=pr&top_n=9999&min_sets=x').context
        self.assertEqual((context['top_n'], context['min_sets']), (15, 10))

    def test_the_old_look_still_answers(self):
        self.switches(new_look='off')
        for url in ('/analytics/', '/analytics/?tab=h2h&p1=1&p2=2&p3=3', '/analytics/tab/records/', '/analytics/tab/pr/', '/analytics/tab/elo/',
                    '/analytics/tab/stages/', f'/elo/?season={self.season.id}', '/elo/player/1/chart/'):
            with self.subTest(url=url):
                self.assertTemplateNotUsed(self.page(url), 'main/ui/base_new.html')
        self.assertTemplateUsed(self.page('/analytics/'), 'main/analytics.html')


class SwitchTests(StatsBase):
    def test_no_word_of_elo_when_it_is_off(self):
        self.crowd()
        self.switches(elo_analytics='off', elo_page='off')
        for query in ('?tab=records', '?tab=scene', '?tab=pr', '?tab=stages', '?tab=h2h&p1=1&p2=2&p3=3'):
            with self.subTest(query=query):
                body = self.stats(query).content.decode()
                main = body[body.index('<main'):body.index('</main>')]
                self.assertNotIn('Elo', main)
        for tab in ('one', 'elo'):
            self.assertEqual(self.stats(f'?tab={tab}').context['tab'], 'records')
        self.assertNotEqual(self.client.get(f'/elo/?season={self.season.id}').status_code, 200)
        self.assertNotEqual(self.client.get('/elo/player/1/chart/').status_code, 200)

    def test_members_only_and_off(self):
        self.switches(analytics_access='login')
        self.assertEqual(self.client.get('/analytics/').status_code, 302)
        self.client.force_login(get_user_model().objects.create_user('member', password='pw'))
        self.stats()
        self.switches(analytics_access='off')
        self.assertNotEqual(self.client.get('/analytics/').status_code, 200)

    def test_stages_tab_follows_its_switch(self):
        self.switches(stage_analytics='off')
        response = self.stats('?tab=stages')
        self.assertEqual(response.context['tab'], 'records')
        self.assertNotContains(response, 'Characters and stages')


class NumbersTests(StatsBase):
    def test_records_leave_dqs_out_and_can_show_everyone(self):
        home = self.stats()
        self.assertEqual(self.record(home, 'sets')['first']['value'], 3)      # Ann: not the DQ
        self.assertEqual(self.record(home, 'sets')['first']['who'], self.ann)
        rivals = self.record(home, 'rivals')     # Ann and Ben are the only Michigan pair, and they met once
        self.assertEqual((len(rivals['rest']), rivals['first']['sub']), (0, '1 set, last met Feb 2026'))
        everyone = self.stats('?region=all')
        rivals = self.record(everyone, 'rivals')['first']
        self.assertEqual({rivals['who'], rivals['vs']}, {self.ann, self.cat})
        self.assertEqual(rivals['value'], '1–1')

    def test_records_follow_the_year_and_season(self):
        Tournament.objects.filter(id=102).update(date=datetime.date(2025, 8, 1))
        cache.clear()
        self.assertEqual(self.record(self.stats('?year=2025'), 'sets')['first']['value'], 1)
        self.assertEqual(self.record(self.stats(f'?season={self.season.id}'), 'sets')['first']['value'], 2)

    def test_most_events_won_needs_a_place(self):
        self.place(self.one, ann=1, ben=2)
        self.place(self.two, ann=1, cat=2)
        cache.clear()
        wins = self.record(self.stats(), 'titles')['first']
        self.assertEqual((wins['who'], wins['value'], wins['sub']), (self.ann, 2, 'of 2 entered'))

    def test_the_scene_adds_up(self):
        self.crowd()
        scene = stats_book.numbers()['scene']
        self.assertEqual(sum(day['events'] for day in scene['week']), 32)
        self.assertEqual([(city, n) for city, n, _ in scene['towns']], [('Flint', 30), ('Lansing', 2)])
        for ends in scene['ends']:
            self.assertAlmostEqual(sum(n for _, n in ends['rows']), 100, delta=1)

    def test_number_one_is_cut_to_the_year(self):
        self.crowd()
        everything = self.stats('?tab=one').context['reigns']
        self.assertEqual(everything[0]['player'], self.ann)
        self.assertEqual(self.stats('?tab=one&year=2026').context['holders'][0]['days'], sum(r['days'] for r in everything))
        march = PRSeason.objects.create(name='Short', start_date='2026-08-01', end_date='2026-08-01', region_code=self.mi)
        self.assertEqual(self.stats(f'?tab=one&season={march.id}').context['holders'][0]['days'], 1)

    def test_power_ranking_rates_ranks_and_grid(self):
        self.crowd()
        fall = PRSeason.objects.create(name='Fall 2026 Power Rankings', start_date='2026-07-01', end_date='2026-12-31',
                                       region_code=self.mi, is_active=True)
        Tournament.objects.filter(id=102).update(pr_season=fall)
        for season, rank in ((self.season, '2'), (fall, '1')):
            PRSeasonResult.objects.create(player=self.ann, pr_season=season, rank=rank)
        PRSeasonResult.objects.create(player=self.ben, pr_season=fall, rank='HM')
        Player.objects.filter(id__in=(1, 3)).update(pr_eligible=True)
        cache.clear()
        context = self.stats('?tab=pr').context
        self.assertEqual(context['best'][0]['player'], self.ann)
        self.assertEqual(context['best'][0]['value'], round(100 * 27 / 33, 1))
        self.assertEqual(context['ranks'], {'seasons': ['Spring 2026', 'Fall 2026'], 'lines': [{'name': 'Ann', 'ranks': [2, 1]}]})
        self.assertEqual(context['grid_season'], fall)
        self.assertEqual([(row['player'], row['wins']) for row in context['grid']], [(self.ann, 1), (self.cat, 0)])

    def test_elo_tab_regions_and_upsets(self):
        self.crowd()
        for region in ('mi', '10', 'all', 'nonsense', '3'):
            with self.subTest(region=region):
                self.stats(f'?tab=elo&region={region}')
        context = self.stats('?tab=elo').context
        self.assertEqual(context['spread_total'], 2)
        Tournament.objects.filter(id__gte=200).update(name='Doubles Night')
        cache.clear()
        self.assertFalse([u for u in self.stats('?tab=elo').context['upsets'] if 'Doubles' in u['tournament_name']])

    def test_matchups_and_stages(self):
        self.games()
        context = self.stats('?tab=stages&close=0&min_games=5').context
        row = next(row for row in context['matchups'] if row['char'] == self.fox)
        cell = next(c for c in row['cells'] if c.get('other') == self.marth)
        self.assertEqual((cell['wins'], cell['losses'], cell['shown'], cell['way']), (5, 1, 83, 'up'))
        few = self.stats('?tab=stages&close=0&min_games=10').context['matchups'][0]['cells']
        self.assertFalse([c for c in few if 'shown' in c])      # too few games: only the count
        self.assertEqual(context['picks'][0]['games'], 6)
        self.assertContains(self.stats('?tab=stages&pr_only=1'), 'No game results here yet')
        self.assertTrue(self.stats('?tab=stages&pr_only=1').context['pr_only'])


    def test_win_rates_count_close_matches(self):
        self.games()
        def shown():
            cache.clear()
            context = self.stats('?tab=stages&min_games=5').context
            row = next(row for row in context['matchups'] if row['char'] == self.fox)
            return next(c for c in row['cells'] if c.get('other') == self.marth).get('shown'), context['counted'], context['picks'][0]['games']
        SetRating.objects.filter(set_id=1).delete()
        self.assertEqual(shown(), (None, 0, 6))         # not rated: only the stage picks count it
        rating = SetRating.objects.create(set_id=1, date=datetime.date(2026, 2, 1), player1_before=1500, player1_after=1500,
                                          player2_before=1500, player2_after=1500, player1_expected=.5, tournament_k=1, margin_k=1)
        for odds, counted in ((.4, True), (.5, True), (.6, True), (.39, False), (.61, False)):
            rating.player1_expected = odds
            rating.save()
            self.assertEqual(shown(), (83, 6, 6) if counted else (None, 0, 6))
        self.assertContains(self.stats('?tab=stages'), 'value="1" checked> Close matches only')
        # the box is sent after its hidden 0, so the last one counts
        self.assertTrue(self.stats('?tab=stages&close=0&close=1').context['close'])
        self.assertFalse(self.stats('?tab=stages&close=0').context['close'])


class ThreePlayerTests(StatsBase):
    URL = '?tab=h2h&p1=1&p2=2&p3=3'

    def test_the_page(self):
        self.crowd()
        context = self.stats(self.URL).context
        self.assertEqual([(p['wins'], p['losses']) for p in context['pairs']], [(26, 5), (1, 1), (0, 0)])
        self.assertEqual(context['sides'][0]['losses'], 6)
        months = self.stats(f'{self.URL}&season={self.season.id}').context['times']
        self.assertEqual(months[-1]['name'], 'February 2026')

    def test_shared_and_pinned_opponents(self):
        for n, player in enumerate((self.ann, self.ben, self.cat)):
            self.make(50 + n, self.one, player, self.dan, player if n else self.dan)
        eve = Player.objects.create(id=9, name='Eve')
        context = self.stats(f'{self.URL}&extra=9,9,1,x').context
        self.assertEqual([row['player'] for row in context['others']], [eve, self.dan])
        self.assertEqual((context['shared'], context['others'][1]['lead']), (1, None))      # Ben and Cat share the best
        self.assertNotIn('extra', context['others'][0]['unpin'])

    def test_picking_a_player(self):
        names = self.stats(f'{self.URL}&pick=p2&q=dan')
        self.assertContains(names, 'p1=1&amp;p2=4&amp;p3=3')
        self.assertContains(self.stats(f'{self.URL}&pick=extra&q=dan'), 'extra=4')
        self.assertNotContains(self.stats(f'{self.URL}&pick=p1&q=cat'), 'p1=3')     # already one of the three

    def test_two_players_go_to_compare(self):
        for query, there in (('?tab=h2h&p1=1&p2=3', '/compare/?p1=1&p2=3'), ('?tab=h2h&p1=1&p2=3&p3=999', '/compare/?p1=1&p2=3'),
                             ('?tab=h2h&p1=1&p2=1&p3=3', '/compare/?p1=1&p2=3'), ('?tab=h2h', '/compare/?')):
            with self.subTest(query=query):
                self.assertRedirects(self.client.get(f'/analytics/{query}'), there, fetch_redirect_response=False)


class EloThenTests(StatsBase):
    def test_a_season_a_year_and_now(self):
        self.crowd()
        year = datetime.date.today().year - 1
        for query, heading in ((f'season={self.season.id}', 'Spring 2026'), (f'year={year}', str(year))):
            with self.subTest(query=query):
                response = self.page(f'/elo/?{query}&min_sets=0&active=0&region=all')
                self.assertTemplateUsed(response, 'main/ui/stats_board.html')
                if response.context['data']['as_of']:
                    self.assertIn(heading, response.context['heading'])
        self.assertContains(self.page('/elo/?season=99999'), 'Elo now')
        self.assertRedirects(self.client.get('/elo/'), '/player', fetch_redirect_response=False)
        self.assertEqual(self.client.get('/elo/?region=all', headers={'HX-Request': 'true'})['HX-Redirect'], '/player?region=all')

    def test_filters_orders_and_more(self):
        self.crowd()
        for n in range(25):
            player = Player.objects.create(id=300 + n, name=f'P{n:02}', region_code=self.mi)
            self.make(400 + n, self.one, player, self.dan, player)
        elo.recompute_ratings()
        cache.clear()
        base = f'/elo/?season={self.season.id}&min_sets=0&active=0'
        first = self.page(base)
        self.assertEqual(len(first.context['rows']), 20)
        more = self.page(f'{base}&page=2', headers={'HX-Request': 'true', 'HX-Target': 'more'})
        self.assertTemplateNotUsed(more, 'main/ui/stats_board.html')
        self.assertEqual(more.context['rows'][0]['rank'], 21)
        for sort in ('name', 'peak', 'wl', 'sets', 'trend', 'last', 'nonsense'):
            self.page(f'{base}&sort={sort}&dir=asc')
        self.assertEqual([r['name'] for r in self.page(f'{base}&q=p07').context['rows']], ['P07'])
        self.assertContains(self.page(f'{base}&q=nobody'), 'No players match')

    def test_the_line_under_a_player(self):
        self.crowd()
        self.assertContains(self.page('/elo/player/1/chart/'), 'data-chart')
        short = self.page('/elo/player/1/chart/?to=2026-03-03').context['points']
        self.assertTrue(short and all(point[0] <= '2026-03-03' for point in short))
        self.assertContains(self.page('/elo/player/4/chart/'), 'Not enough')


class MarkupTests(StatsBase):
    def test_no_id_is_used_twice(self):
        self.crowd()
        self.games()
        Player.objects.update(pr_eligible=True)
        PRSeason.objects.update(is_active=True)
        self.assertTrue(self.stats('?tab=elo').context['lines'])
        for url in [f'/analytics/?tab={tab}' for tab in TABS] + ['/analytics/?tab=h2h&p1=1&p2=2&p3=3', f'/elo/?season={self.season.id}']:
            with self.subTest(url=url):
                ids = re.findall(r'\sid="([^"]+)"', self.page(url).content.decode())
                self.assertEqual([i for i in set(ids) if ids.count(i) > 1], [])
