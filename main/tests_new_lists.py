"""Tests for the lists on the new look: players, events, series and the map."""
import datetime
import re

from django.core.cache import cache

from main import elo
from main.models import Character, Player, PRSeason, PRSeasonResult, Set, Tournament
from main.tests_new_look import NewLookBase


class ListsBase(NewLookBase):
    def setUp(self):
        super().setUp()
        cache.clear()
        today = datetime.date.today()
        # Dates that move with the day the tests run: one event last week, one two years ago.
        Tournament.objects.filter(pk=101).update(date=today - datetime.timedelta(days=700))
        Tournament.objects.filter(pk=102).update(date=today - datetime.timedelta(days=7))

    def names(self, url):
        return [row.name for row in self.page(url).context['rows']]

    def part(self, url, target='list'):
        return self.page(url, headers={'HX-Request': 'true', 'HX-Target': target})


class PlayersListTests(ListsBase):
    def test_starts_with_michigan_players_of_the_last_year(self):
        # Ben's only recent set was a DQ, Cat is not from Michigan.
        response = self.page('/player')
        self.assertEqual([p.name for p in response.context['rows']], ['Ann'])
        self.assertEqual((response.context['played'], response.context['everyone']), ('365', False))
        self.assertContains(response, '<option value="" selected>Last year</option>', html=True)
        self.assertNotContains(response, 'Clear filters')

    def test_when_and_where_can_both_change(self):
        self.assertCountEqual(self.names('/player?region=all'), ['Ann', 'Cat'])
        self.assertCountEqual(self.names('/player?played=any'), ['Ann', 'Ben <b>'])
        self.assertCountEqual(self.names('/player?played=any&region=all'), ['Ann', 'Ben <b>', 'Cat', 'Dan'])
        self.assertContains(self.page('/player?played=any'), 'Clear filters')

    def test_a_season_lists_who_played_in_it(self):
        url = f'/player?played=s{self.season.id}'
        self.assertCountEqual(self.names(url), ['Ann', 'Ben <b>'])
        self.assertCountEqual(self.names(url + '&region=all'), ['Ann', 'Ben <b>', 'Cat'])
        self.assertContains(self.page(url), f'<option value="s{self.season.id}" selected>Spring 2026</option>', html=True)

    def test_a_dq_is_not_playing_in_a_season(self):
        other = PRSeason.objects.create(name='Autumn', start_date='2026-07-01', end_date='2026-12-31', region_code=self.mi)
        Tournament.objects.filter(pk=102).update(pr_season=other)
        self.assertCountEqual(self.names(f'/player?region=all&played=s{other.id}'), ['Ann', 'Cat'])

    def test_seasons_without_events_are_not_offered(self):
        empty = PRSeason.objects.create(name='Long ago', start_date='2017-01-01', end_date='2017-06-01', region_code=self.mi)
        response = self.page(f'/player?played=s{empty.id}')
        self.assertNotContains(response, 'Long ago')
        self.assertEqual(response.context['played'], '365')

    def test_old_links_still_work(self):
        fox = Character.objects.create(id=1, name='Fox', icon_path='/static/fox.png')
        Player.objects.filter(pk=1).update(main_char=fox)
        Player.objects.filter(pk=3).update(secondary_char=fox)
        PRSeason.objects.filter(pk=self.season.pk).update(is_active=False)
        PRSeasonResult.objects.create(player=self.ben, pr_season=self.season, rank='1')
        for days in ('30', '90', '365'):
            self.assertCountEqual(self.names(f'/player?region=all&played={days}'), ['Ann', 'Cat'])
        self.assertCountEqual(self.names('/player?region=all&char=1'), ['Ann', 'Cat'])
        self.assertEqual(self.names('/player?ranked=1&played=any'), ['Ben <b>'])
        for bad in ('s', 'sx', 's999999', '-1', '0', '1e3', 'S1'):
            self.assertEqual(self.names(f'/player?played={bad}'), ['Ann'])

    def test_a_search_with_no_hits_offers_everyone(self):
        for response in (self.page('/player?q=cat'), self.part('/player?q=cat')):
            self.assertContains(response, 'Search everyone')
            self.assertContains(response, 'href="/player?q=cat&amp;region=all&amp;played=any"')
            self.assertContains(response, '1 player outside these filters')
        self.assertEqual(self.names('/player?q=cat&region=all&played=any'), ['Cat'])
        nobody = self.page('/player?q=zzz')
        self.assertContains(nobody, 'No players match')
        self.assertNotContains(nobody, 'Search everyone')
        self.assertNotContains(self.page('/player?q=ann'), 'Search everyone')

    def test_the_main_filters_and_the_rest(self):
        html = self.page('/player').content.decode()
        form = html[html.index('<form class="tools filters"'):]
        main, menu = form[:form.index('</form>')].split('<details class="more more-f">')
        self.assertEqual(re.findall(r'name="(\w+)"', main), ['q', 'region', 'played', 'sort'])
        self.assertEqual(re.findall(r'name="(\w+)"', menu), ['char', 'ranked'])

    def test_what_tom_asked_to_remove_is_gone(self):
        elo.recompute_ratings()
        response = self.page('/player')
        for text in ('Plays most at', 'not the power ranking'):
            self.assertNotContains(response, text)

    def test_elo_off_and_every_order(self):
        elo.recompute_ratings()
        for sort in ('elo', 'trend', 'last', 'sets', 'name'):
            self.assertIn('Ann', self.names(f'/player?sort={sort}'))
        self.switches(elo_page='off')
        self.assertNotContains(self.page('/player'), 'Elo')
        self.assertEqual(self.names('/player?sort=elo'), ['Ann'])

    def test_show_more_keeps_the_filters(self):
        for i in range(30):
            Player.objects.create(id=100 + i, name=f'Zed {i:02}')
        first = self.page('/player?q=zed&region=all&played=any&sort=name')
        self.assertContains(first, 'q=zed&amp;region=all&amp;played=any&amp;sort=name&amp;page=2')
        rest = self.part('/player?q=zed&region=all&played=any&sort=name&page=2', 'more')
        self.assertEqual([p.name for p in rest.context['rows']], [f'Zed {i:02}' for i in range(20, 30)])

    def test_no_players_at_all(self):
        Set.objects.all().delete()
        self.assertContains(self.page('/player'), 'No players match')


class EventsListTests(ListsBase):
    def test_the_main_filters_and_the_rest(self):
        for level, extra in (('off', []), ('public', ['replays'])):
            self.switches(replays_public=level)
            html = self.page('/tournaments').content.decode()
            form = html[html.index('<form class="tools filters"'):]
            main, menu = form[:form.index('</form>')].split('<details class="more more-f">')
            self.assertEqual(re.findall(r'name="(\w+)"', main), ['q', 'series', 'year', 'sort'])
            self.assertEqual(re.findall(r'name="(\w+)"', menu), ['city', 'min_entrants', 'region', *extra])

    def test_every_filter_still_filters(self):
        Tournament.objects.filter(pk=101).update(city='Walker', entrant_count=40, region_code=self.mi)
        for query in ('city=walker', 'min_entrants=32', 'region=mi', 'place=walk', f'pr_season={self.season.id}'):
            self.assertEqual(self.names(f'/tournaments?{query}'), ['Lake Weekly 1'])
        self.assertEqual(self.names('/tournaments?region=out'), ['Big One'])
        self.assertEqual(self.names('/tournaments?sort=biggest'), ['Lake Weekly 1', 'Big One'])

    def test_by_series_has_name_and_city_only(self):
        html = self.page('/series/').content.decode()
        form = html[html.index('<form class="tools filters"'):]
        self.assertEqual(re.findall(r'name="(\w+)"', form[:form.index('</form>')]), ['q', 'city'])


class EventPanelTests(ListsBase):
    def standings(self, *places):
        for i, place in enumerate(places):
            player = Player.objects.create(id=200 + i, name=f'P{i:02}')
            setattr(self, player.name, player)
            self.place(self.two, **{player.name: place})
        response = self.page('/tournaments/102/peek')
        return response, [row['placement'] for row in response.context['top']]

    def test_top_eight_with_ties(self):
        response, places = self.standings(1, 2, 3, 4, 5, 5, 7, 7, 9, 9)
        self.assertEqual(places, [1, 2, 3, 4, 5, 5, 7, 7])
        self.assertContains(response, 'Top 8')
        self.assertContains(response, '7th', 2)
        self.assertNotContains(response, '9th')

    def test_a_small_event_shows_everyone(self):
        response, places = self.standings(1, 2, 3, 4, 5)
        self.assertEqual(places, [1, 2, 3, 4, 5])
        self.assertContains(response, '<h3>Results</h3>')
        self.assertNotContains(response, 'Top 8')

    def test_a_tie_for_eighth_is_not_cut(self):
        self.assertEqual(self.standings(1, 2, 3, 4, 5, 6, 7, 8, 8, 10)[1], [1, 2, 3, 4, 5, 6, 7, 8, 8])

    def test_everyone_in_the_same_place_says_nothing(self):
        response, places = self.standings(*[1] * 16)
        self.assertEqual(places, [])
        self.assertNotContains(response, '1st')
        self.assertContains(response, 'Open event')

    def test_no_places_and_elo_off(self):
        elo.recompute_ratings()
        self.assertContains(self.page('/tournaments/102/peek'), 'Open event')
        self.switches(elo_page='off')
        response, _ = self.standings(1, 2)
        for text in ('Elo', 'class="delta', 'Biggest upset'):
            self.assertNotContains(response, text)


class WhoSeesTheListsTests(ListsBase):
    URLS = ('/player', '/tournaments', '/series/')

    def test_a_visitor_a_member_and_staff(self):
        from django.contrib.auth import get_user_model
        member = get_user_model().objects.create_user('member', password='pw')
        for user in (None, member):
            if user:
                self.client.force_login(user)
            for url in (*self.URLS, '/tournaments/map', '/regions'):
                self.assertNotContains(self.page(url), 'Review series')
        self.staff()
        self.assertContains(self.page('/series/'), 'Review series')

    def test_the_old_look_still_answers(self):
        self.switches(new_look='off')
        for url in self.URLS:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertNotContains(response, 'site/site.css')
        for url in ('/tournaments/map', '/player/1/peek/', '/tournaments/102/peek', '/series/lake-weekly/peek/'):
            self.assertEqual(self.client.get(url).status_code, 404)
