"""Tests for the new look."""
import datetime
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings

from main import elo, records
from main.models import (MICHIGAN_REGION_CODE, Player, PlayerRating, PlayerTagAlias, PRSeason, PRSeasonResult, Region, Set, SiteSettings,
                         Tournament, TournamentSeries)
from main.templatetags.ui import show_name


class RecordRuleTests(SimpleTestCase):
    def test_dqs_and_unfinished_sets_never_count(self):
        self.assertTrue(records.counts(2, 1, 7, 7, 8))
        self.assertTrue(records.counts(None, None, 7, 7, 8))    # reported without a score
        self.assertFalse(records.counts(0, -1, 7, 7, 8))
        self.assertFalse(records.counts(-1, 0, 8, 7, 8))
        self.assertFalse(records.counts(1, 1, None, 7, 8))


class ShowNameTests(SimpleTestCase):
    def test_ranking_notes_go_and_other_brackets_stay(self):
        self.assertEqual(show_name('Ossify (#20, SSBM Rank 2025)'), 'Ossify')
        self.assertEqual(show_name('Bob (from work)'), 'Bob (from work)')
        self.assertEqual(show_name(None), 'No name')


class NewLookBase(TestCase):
    LEVEL = 'public'

    def setUp(self):
        self.switches(new_look=self.LEVEL, elo_page='public')
        # Django doesn't manage this table, so the test database starts without it. Undone after each test.
        with connection.cursor() as cursor:
            cursor.execute('CREATE TABLE tournament_results (tournament_id integer, player_id integer,'
                           ' name varchar, placement integer)')
        self.mi = Region.objects.get_or_create(id=MICHIGAN_REGION_CODE, defaults={'name': 'Michigan'})[0]
        self.ann = Player.objects.create(id=1, name='Ann', region_code=self.mi, pr_notable=True)
        self.ben = Player.objects.create(id=2, name='Ben <b>', region_code=self.mi)
        self.cat = Player.objects.create(id=3, name='Cat', pr_notable=True)
        self.dan = Player.objects.create(id=4, name='Dan')
        self.season = PRSeason.objects.create(name='Spring 2026', start_date='2026-01-01', end_date='2026-06-30',
                                              region_code=self.mi)
        self.series = TournamentSeries.objects.create(name='Lake Weekly', slug='lake-weekly', status='confirmed')
        self.one = Tournament.objects.create(id=101, name='Lake Weekly 1', date=datetime.date(2026, 2, 1),
                                             pr_season=self.season, series=self.series)
        self.two = Tournament.objects.create(id=102, name='Big One', date=datetime.date(2026, 8, 1))
        self.make(1, self.one, self.ann, self.ben, self.ann)
        self.make(2, self.one, self.ann, self.cat, self.cat, 1, 2)
        self.make(3, self.two, self.ann, self.cat, self.ann)
        self.make(4, self.two, self.ben, self.ann, self.ann, -1, 0, counts=False)     # Ben DQs

    def switches(self, **levels):
        row, _ = SiteSettings.objects.get_or_create(pk=1)
        for key, value in levels.items():
            setattr(row, key, value)
        row.save()

    def make(self, sid, event, p1, p2, winner, s1=2, s2=0, counts=True):
        return Set.objects.create(id=sid, tournament=event, player1=p1, player2=p2, winner_id=winner.id,
                                  player1_score=s1, player2_score=s2, pr_eligible=counts, played=True)

    def place(self, event, **places):
        with connection.cursor() as cursor:
            for name, place in places.items():
                player = getattr(self, name)
                cursor.execute('INSERT INTO tournament_results VALUES (%s, %s, %s, %s)',
                               [event.id, player.id, player.name, place])

    def staff(self):
        user = get_user_model().objects.create_user('boss', password='pw', is_staff=True)
        self.client.force_login(user)

    def page(self, url, **kw):
        response = self.client.get(url, **kw)
        self.assertEqual(response.status_code, 200, url)
        return response


class LookSwitchTests(NewLookBase):
    LEVEL = 'staff'
    NEW = 'main/ui/how_elo_works.html'

    def test_visitors_and_plain_members_never_see_it(self):
        self.assertEqual(self.client.get('/about/elo/').status_code, 404)
        self.assertEqual(self.client.post('/look/', {'look': 'new'}).status_code, 404)
        self.client.force_login(get_user_model().objects.create_user('member', password='pw'))
        self.assertEqual(self.client.post('/look/', {'look': 'new'}).status_code, 404)
        self.assertTemplateNotUsed(self.page('/player/1/'), 'main/ui/player.html')

    def test_staff_flip_both_ways(self):
        self.staff()
        self.assertTemplateNotUsed(self.page('/player/1/'), 'main/ui/player.html')
        response = self.client.post('/look/', {'look': 'new', 'next': '/player/1/'})
        self.assertRedirects(response, '/player/1/', fetch_redirect_response=False)
        self.assertTemplateUsed(self.page('/player/1/'), 'main/ui/player.html')
        self.client.post('/look/', {'look': 'old'})
        self.assertTemplateNotUsed(self.page('/player/1/'), 'main/ui/player.html')

    def test_off_beats_a_choice_made_earlier(self):
        self.staff()
        self.client.post('/look/', {'look': 'new'})
        self.switches(new_look='off')
        self.assertTemplateNotUsed(self.page('/player/1/'), 'main/ui/player.html')
        self.assertEqual(self.client.post('/look/', {'look': 'new'}).status_code, 404)

    def test_never_sends_people_to_another_site(self):
        self.staff()
        response = self.client.post('/look/', {'look': 'new', 'next': 'https://evil.example/'})
        self.assertRedirects(response, '/', fetch_redirect_response=False)


class SitePagesTests(NewLookBase):
    def test_search_finds_tags_other_tags_and_events(self):
        PlayerTagAlias.objects.create(player=self.cat, alias='oldname', display='OldName')
        self.assertContains(self.page('/search/?q=ann'), '/player/1/')
        self.assertContains(self.page('/search/?q=oldname'), '/player/3/')
        self.assertContains(self.page('/search/?bar=1&q=lake'), '/tournaments/101')
        self.assertContains(self.page('/search/?q=ben'), 'Ben &lt;b&gt;')
        self.assertNotContains(self.page('/search/?bar=1&q=a'), '/player/1/')     # too short for the bar
        self.page('/search/?q=zzzzzz')
        self.page('/search/')

    def test_contact_stays_hidden_until_there_is_an_address(self):
        with override_settings(CONTACT_EMAIL=''):
            self.assertEqual(self.client.get('/contact/').status_code, 404)
        with override_settings(CONTACT_EMAIL='hello@example.com'):
            self.assertContains(self.page('/contact/'), 'hello@example.com')

    def test_robots_and_sitemap(self):
        self.assertContains(self.page('/robots.txt'), 'Sitemap:')
        self.assertContains(self.page('/sitemap.xml'), '/tournaments/101')


class PlayerPageTests(NewLookBase):
    def setUp(self):
        super().setUp()
        elo.recompute_ratings()

    def test_record_leaves_out_dqs(self):
        facts = self.page('/player/1/').context['facts']
        self.assertEqual((facts['wins'], facts['losses'], facts['events']), (2, 1, 2))

    def test_event_with_only_a_dq_is_not_an_event_played(self):
        response = self.page('/player/2/')
        self.assertEqual(response.context['facts']['events'], 1)
        self.assertContains(self.page('/player/2/?tab=results'), 'DQ')

    def test_elo_runs_from_event_to_event(self):
        runs = self.page('/player/1/?tab=results').context['runs']
        self.assertEqual([r['event'].id for r in runs], [102, 101])
        self.assertAlmostEqual(runs[0]['before'], runs[1]['after'])
        self.assertAlmostEqual(runs[0]['after'], PlayerRating.objects.get(pk=1).rating)

    def test_a_tab_click_swaps_only_the_tab(self):
        full = self.page('/player/1/?tab=h2h')
        self.assertContains(full, '<h1')
        part = self.page('/player/1/?tab=h2h', headers={'HX-Request': 'true'})
        self.assertNotContains(part, '<h1')
        self.assertContains(part, 'aria-current="page"')
        self.assertIn('HX-Request', part['Vary'])
        back = self.page('/player/1/?tab=h2h', headers={'HX-Request': 'true', 'HX-History-Restore-Request': 'true'})
        self.assertContains(back, '<h1')

    def test_head_to_head_filters(self):
        def opponents(query=''):
            return {o['player'].id: (o['wins'], o['losses'])
                    for o in self.page('/player/1/?tab=h2h' + query).context['opponents']}
        self.assertEqual(opponents(), {2: (1, 0), 3: (1, 1)})
        self.assertEqual(opponents(f'&season={self.season.id}'), {2: (1, 0), 3: (0, 1)})
        self.assertEqual(opponents('&find=CA'), {3: (1, 1)})
        with mock.patch('main.pr_notable.ranked_elsewhere_ids', return_value=set()):
            self.assertEqual(opponents('&pr=1'), {3: (1, 1)})

    def test_opening_an_opponent_lists_their_sets(self):
        response = self.page('/player/1/?tab=h2h&vs=3', headers={'HX-Request': 'true'})
        self.assertEqual([r['id'] for r in response.context['rows']], [3, 2])

    def test_names_link_to_their_page_and_the_bar_opens(self):
        for tab, link in (('results', '/tournaments/102'), ('h2h', '/player/3/')):
            response = self.page(f'/player/1/?tab={tab}')
            self.assertContains(response, f'<a class="name" href="{link}">')
            self.assertContains(response, 'class="hit" data-expand')

    def test_old_links_open_the_right_tab(self):
        for old, new in (('?tab=elo', 'overview'), ('?tab=tournaments', 'results'), ('?tab=replays', 'results'),
                         (f'?pr_season={self.season.id}', 'h2h'), ('?tab=nonsense', 'overview')):
            self.assertEqual(self.page('/player/1/' + old).context['tab'], new, old)

    def test_silly_filters_are_ignored(self):
        for query in ('season=abc', 'season=99999999999', 'season=²', 'vs=abc', 'sort=nope&tab=h2h', 'series=nope&tab=results'):
            self.page('/player/1/?' + query)

    def test_no_elo_and_no_sets(self):
        Player.objects.create(id=9, name=None)
        response = self.page('/player/9/')
        self.assertContains(response, 'No Elo yet')
        self.assertContains(response, 'No name')
        for tab in ('results', 'h2h', 'wins'):
            self.page(f'/player/9/?tab={tab}')
        self.assertEqual(self.client.get('/player/12345/').status_code, 404)

    def test_elo_switched_off_shows_no_elo_anywhere(self):
        self.switches(elo_page='off')
        for tab in ('overview', 'results', 'h2h', 'wins', 'series'):
            response = self.page(f'/player/1/?tab={tab}&sort=net')
            self.assertNotContains(response, 'class="elo"')
            self.assertNotContains(response, 'Net Elo')
            self.assertNotContains(response, 'class="delta')

    def test_plays_at(self):
        response = self.page('/player/1/?tab=series')
        self.assertEqual([(s['series'].name, s['went'], s['total']) for s in response.context['series']], [('Lake Weekly', 1, 1)])
        self.assertEqual(response.context['tab'], 'results')


class EventPageTests(NewLookBase):
    def test_podium_and_records(self):
        self.place(self.one, cat=1, ann=2, ben=3, dan=4)
        elo.recompute_ratings()
        response = self.page('/tournaments/101')
        self.assertTemplateUsed(response, 'main/ui/event.html')
        podium = response.context['podium']
        self.assertEqual([r['player'].id for r in podium], [3, 1, 2])
        self.assertEqual([(r['wins'], r['losses']) for r in podium], [(1, 0), (1, 1), (0, 1)])
        self.assertTrue(response.context['show_elo'])
        self.assertContains(response, 'Ben &lt;b&gt;')

    def test_a_dq_is_in_nobodys_record(self):
        self.place(self.two, ann=1, cat=2, ben=3, dan=4)
        rows = {r['player'].id: (r['wins'], r['losses']) for r in self.page('/tournaments/102').context['podium']}
        self.assertEqual(rows, {1: (1, 0), 3: (0, 1), 2: (0, 0)})

    def test_no_places_and_not_rated(self):
        context = self.page('/tournaments/101').context
        self.assertFalse(context['podium'] or context['has_places'] or context['show_elo'])
        self.assertEqual(context['standings_count'], 3)

    def test_event_with_nothing_in_it(self):
        Tournament.objects.create(id=103, name='Empty', date=None)
        self.page('/tournaments/103')

    def test_michigan_tick_and_find(self):
        self.place(self.one, cat=1, ann=2, ben=3)
        shown = lambda query: [r['player'].id for r in self.page('/tournaments/101?' + query).context['rows']]
        self.assertEqual(shown('michigan_view=on'), [1, 2])
        self.assertEqual(shown('find=ca'), [3])
        self.assertEqual(shown('find=nobody'), [])

    def test_elo_switched_off(self):
        elo.recompute_ratings()
        self.switches(elo_page='off')
        context = self.page('/tournaments/101').context
        self.assertFalse(context['show_elo'] or context['upsets'] or context['gains'])

    def test_a_players_sets_open_in_place(self):
        response = self.page('/tournaments/102/players/1/sets')
        self.assertContains(response, 'DQ')
        self.assertContains(response, 'Go to Ann')
        self.assertContains(self.page('/tournaments/102/players/1/sets?player_page=1'), 'Open the event page')


class ListPagesTests(NewLookBase):
    def names(self, url, **kw):
        return [p.name for p in self.page(url, **kw).context['rows']]

    def test_players_start_in_michigan_and_can_show_everyone(self):
        self.assertCountEqual(self.names('/player?played=any'), ['Ann', 'Ben <b>'])
        self.assertCountEqual(self.names('/player?region=all&played=any'), ['Ann', 'Ben <b>', 'Cat', 'Dan'])
        self.assertEqual(self.names('/player?region=all&played=any&q=ca'), ['Cat'])
        self.assertContains(self.page('/player?q=nobody'), 'No players match')
        self.assertEqual(self.page('/player?sort=<x>&char=abc&page=999&played=5').context['sort'], 'elo')

    def test_players_without_elo_never_mention_it(self):
        elo.recompute_ratings()
        self.assertContains(self.page('/player'), 'Highest Elo')
        self.switches(elo_page='off')
        response = self.page('/player')
        self.assertNotContains(response, 'Elo')
        self.assertEqual(response.context['sort'], 'last')
        self.assertNotContains(self.page('/player/1/peek/'), 'Elo')

    def test_a_filter_swaps_only_the_list(self):
        for url in ('/player', '/tournaments', '/series/', '/tournaments/map'):
            part = self.page(url, headers={'HX-Request': 'true', 'HX-Target': 'list'})
            self.assertNotContains(part, '<html')
            self.assertContains(part, 'role="status"')
            self.assertNotContains(self.page(url, headers={'HX-Request': 'true', 'HX-Target': 'more'}), 'role="status"')
            self.assertContains(self.page(url, headers={
                'HX-Request': 'true', 'HX-Target': 'list', 'HX-History-Restore-Request': 'true'}), '<html')

    def test_twenty_rows_then_show_more(self):
        for i in range(25):
            Tournament.objects.create(id=500 + i, name=f'May {i}', date=datetime.date(2026, 5, 28) - datetime.timedelta(i))
        first = self.page('/tournaments')
        self.assertEqual(len(first.context['rows']), 20)
        self.assertContains(first, 'page=2')
        rest = self.page('/tournaments?page=2&after=May%202026', headers={'HX-Request': 'true', 'HX-Target': 'more'})
        self.assertEqual(len(rest.context['rows']), 7)
        self.assertNotContains(rest, '>May 2026<')      # that heading is on the page already
        self.assertContains(rest, '>February 2026<')

    def test_event_filters_and_old_links(self):
        self.assertEqual(self.names('/tournaments'), ['Big One', 'Lake Weekly 1'])
        self.assertEqual(self.names('/tournaments?q=lake'), ['Lake Weekly 1'])
        self.assertEqual(self.names('/tournaments?series=lake-weekly'), ['Lake Weekly 1'])
        self.assertEqual(self.names('/tournaments?series=none'), ['Big One'])
        self.assertEqual(self.names(f'/tournaments?pr_season={self.season.id}'), ['Lake Weekly 1'])
        self.assertEqual(self.names('/tournaments?date_from=2026-07-01&date_to=2026-12-31'), ['Big One'])
        self.assertEqual(self.names('/tournaments?year=2025'), [])

    def test_the_winner_and_the_panel(self):
        self.place(self.two, ann=1, cat=2, ben=3)
        self.assertContains(self.page('/tournaments'), '<b>Ann</b>')
        panel = self.page('/tournaments/102/peek')
        self.assertContains(panel, 'Results')
        self.assertContains(panel, 'Ben &lt;b&gt;')
        self.assertEqual(self.client.get('/tournaments/999/peek').status_code, 404)

    def test_name_opens_the_page_and_the_bar_fills_the_panel(self):
        for url, page, peek in (('/player', '/player/1/', '/player/1/peek/'),
                                ('/tournaments', '/tournaments/102', '/tournaments/102/peek'),
                                ('/series/', '/series/lake-weekly/', '/series/lake-weekly/peek/')):
            response = self.page(url)
            self.assertContains(response, f'class="name" href="{page}"')
            self.assertContains(response, f'hx-get="{peek}" hx-target="#peek"')

    def test_series_show_only_confirmed_details(self):
        self.series.schedule_day, self.series.start_time = 3, datetime.time(19, 30)
        self.series.save()
        urls = ('/series/lake-weekly/peek/', '/series/lake-weekly/', '/')
        for url in urls:
            self.assertNotContains(self.page(url), '7:30')
        TournamentSeries.objects.update(details_confirmed=True, is_active=True)
        for url in urls:
            self.assertContains(self.page(url), '7:30 PM')

    def test_series_list_filters_and_panel(self):
        TournamentSeries.objects.create(name='Not checked yet', slug='nope')
        Tournament.objects.filter(pk=101).update(city='Walker', entrant_count=12)
        self.place(self.one, cat=1, ann=2)
        self.assertEqual(self.names('/series/'), ['Lake Weekly'])
        self.assertContains(self.page('/series/'), '1 event, in Walker')
        self.assertEqual(self.names('/series/?city=Walker&q=LAKE'), ['Lake Weekly'])
        self.assertEqual(self.names('/series/?city=Detroit'), [])
        self.assertContains(self.page('/series/?q=zzz'), 'No series match')
        self.assertContains(self.page('/series/lake-weekly/peek/'), '1 win</b>')
        self.assertEqual(self.client.get('/series/nope/peek/').status_code, 404)

    def events_at(self, city, lat, lng, *ids):
        for i in ids:
            Tournament.objects.create(id=i, name=f'{city} {i}', date=datetime.date(2026, 3, 1), city=city, lat=lat, lng=lng,
                                      region_code=self.mi)

    def test_map_joins_close_cities_and_opens_a_place(self):
        self.events_at('Walker', 42.99, -85.75, 601, 602)
        self.events_at('Grand Rapids', 42.97, -85.69, 603)
        self.events_at('Houghton', 47.12, -88.57, 604)
        Tournament.objects.create(id=605, name='Lost', city='Walker', lat=10, lng=10, region_code=self.mi)     # a typo
        response = self.page('/tournaments/map')
        self.assertEqual([(p['name'], p['count'], p['north']) for p in response.context['places']],
                         [('Walker and Grand Rapids', 4, False), ('Houghton', 1, True)])
        self.assertContains(response, 'aria-label="Houghton, 1 event"')
        self.assertEqual(self.names('/tournaments/map?place=walker'), ['Grand Rapids 603', 'Walker 602', 'Walker 601', 'Lost'])
        self.assertEqual(len(self.page('/tournaments/map?q=hough').context['rows']), 1)
        self.assertContains(self.page('/tournaments/map?q=zzz'), 'No places match')
        self.assertEqual(len(self.page('/tournaments/map?place=nowhere').context['rows']), 2)

    def test_players_table_uses_the_same_record_as_the_player_page(self):
        facts = {p.id: p.facts for p in self.page('/player?region=all&played=any').context['rows']}
        self.assertEqual((facts[1]['wins'], facts[1]['losses']), (2, 1))       # the DQ is not a win
        self.assertEqual((facts[2]['wins'], facts[2]['losses']), (0, 1))
        self.assertEqual((facts[1]['last'], facts[4]['last']), (datetime.date(2026, 8, 1), None))
        self.assertEqual(facts[2]['last'], datetime.date(2026, 2, 1))          # nor a day they played

    def test_series_page_has_results_and_records(self):
        self.place(self.one, cat=1, ann=2, ben=3)
        response = self.page('/series/lake-weekly/')
        self.assertContains(response, 'Most wins')
        self.assertContains(response, 'Lake Weekly 1')
        self.assertNotContains(response, 'Edit details')


class ComparePageTests(NewLookBase):
    def setUp(self):
        super().setUp()
        self.switches(analytics_access='public')

    def test_record_and_sets(self):
        context = self.page('/compare/?p1=1&p2=3').context
        self.assertEqual((context['wins'], context['losses'], context['total']), (1, 1, 2))
        self.assertIsNone(context['leader'])
        flipped = self.page('/compare/?p1=3&p2=1')
        self.assertContains(flipped, '<b>Cat</b> 2–1')       # the winner's games come first from either side

    def test_a_dq_is_listed_but_not_counted(self):
        response = self.page('/compare/?p1=1&p2=2')
        self.assertEqual((response.context['wins'], response.context['losses']), (1, 0))
        self.assertContains(response, 'DQ, not counted')

    def test_season_filter(self):
        context = self.page(f'/compare/?p1=1&p2=3&season={self.season.id}').context
        self.assertEqual((context['wins'], context['losses']), (0, 1))
        self.assertIsNone(self.page('/compare/?p1=1&p2=3&season=999').context['season_id'])

    def test_missing_same_and_strangers(self):
        self.assertContains(self.page('/compare/'), 'Pick two players')
        self.assertContains(self.page('/compare/?p1=1'), 'Ann has played most')
        self.assertContains(self.page('/compare/?p1=1&p2=1'), 'same player twice')
        self.assertContains(self.page('/compare/?p1=1&p2=4'), 'have not played each other')
        self.assertContains(self.page('/compare/?p1=x&p2=999'), 'Pick two players')

    def test_picking_a_player(self):
        response = self.page('/compare/players/?q=cat&side=p2&other=1')
        self.assertContains(response, '/compare/?p1=1&amp;p2=3')
        self.assertNotContains(self.page('/compare/players/?q=ann&other=1'), '<a')      # never against yourself

    def test_adding_a_third_player(self):
        from main.views_stats_trio import trio_address
        self.assertContains(self.page('/compare/?p1=1&p2=3'), 'Add a third player')
        self.assertNotContains(self.page('/compare/?p1=1'), 'Add a third player')
        name = Player.objects.get(pk=2).name
        response = self.page(f'/compare/players/?q={name}&side=p3&p1=1&p2=3')
        self.assertContains(response, trio_address([1, 3, 2]).replace('&', '&amp;'))
        self.assertNotContains(self.page('/compare/players/?q=ann&side=p3&p1=1&p2=3'), '<a')    # already in it
        self.assertNotContains(self.page(f'/compare/players/?q={name}&side=p3&p1=1'), '<a')

    def test_old_head_to_head_links_come_here(self):
        self.assertRedirects(self.client.get('/analytics/?tab=h2h&p1=1&p2=3&season=5'), '/compare/?p1=1&p2=3&season=5')
        self.page('/analytics/?tab=h2h&p1=1&p2=3&p3=2')     # three players have their own page
        self.page('/analytics/')

    def test_needs_the_stats_switch(self):
        self.switches(analytics_access='login')
        self.assertRedirects(self.client.get('/compare/?p1=1&p2=3'), '/accounts/login/?next=/compare/%3Fp1%3D1%26p2%3D3',
                             fetch_redirect_response=False)
        self.switches(analytics_access='off')
        self.assertEqual(self.client.get('/compare/').status_code, 404)

    def test_no_elo_when_it_is_off(self):
        elo.recompute_ratings()
        self.assertContains(self.page('/compare/?p1=1&p2=3'), 'from Elo alone')
        self.switches(elo_page='off')
        self.assertNotContains(self.page('/compare/?p1=1&p2=3'), 'Elo')


class RankingsTests(NewLookBase):
    def setUp(self):
        super().setUp()
        self.before = PRSeason.objects.create(name='Fall 2025', start_date='2025-07-01', end_date='2025-12-31',
                                              region_code=self.mi)
        self.now = PRSeason.objects.create(name='Fall 2026', start_date='2026-07-01', end_date='2026-12-31',
                                           region_code=self.mi, is_active=True)
        self.rank(self.before, ann='2', cat='1', dan='HM')
        self.rank(self.season, ann='1', cat='2', dan='3', ben='IM')

    def rank(self, season, **ranks):
        for name, rank in ranks.items():
            PRSeasonResult.objects.create(player=getattr(self, name), pr_season=season, rank=rank)

    def test_places_moves_and_records(self):
        response = self.page(f'/pr_season/{self.season.id}')
        board = response.context['board']
        rows = {r['player'].name: r for r in board['podium']}
        self.assertEqual([r['words'] for r in rows.values()], ['Up from 2nd', 'Down from 1st', 'Up from a mention'])
        self.assertEqual([r['change'] for r in rows.values()], ['▲ 1', '▼ 1', '▲'])
        self.assertEqual((rows['Ann']['record']['wins'], rows['Ann']['record']['losses']), (1, 1))
        self.assertEqual(dict(board['others'])['Inactive'][0]['words'], 'New to the list')

    def test_the_first_list_ever_has_nothing_to_compare_with(self):
        self.assertNotContains(self.page(f'/pr_season/{self.before.id}'), 'New to the list')

    def test_a_running_season_is_not_a_ranking(self):
        self.rank(self.now, ann='1')        # typed in early: not shown until the season is closed
        elo.recompute_ratings()
        response = self.page(f'/pr_season/{self.now.id}')
        self.assertContains(response, 'Still being played')
        self.assertIsNone(response.context['board'])
        self.assertNotContains(response, 'rk-board')

    def test_elo_off_and_other_regions(self):
        elo.recompute_ratings()
        self.switches(elo_page='off')
        self.assertNotContains(self.page(f'/pr_season/{self.season.id}'), 'Elo')
        self.assertNotContains(self.page(f'/pr_season/{self.now.id}'), 'Elo')
        away = PRSeason.objects.create(name='Ohio', start_date='2026-01-01')
        self.assertEqual(self.client.get(f'/pr_season/{away.id}').status_code, 404)

    def test_nominations_and_grid(self):
        Player.objects.filter(id__in=[1, 3]).update(pr_eligible=True)
        Tournament.objects.filter(id=102).update(pr_season=self.now)
        response = self.page('/pr-eligible-players/?ordering=wr')
        self.assertEqual([(r['name'], r['record']['wins'], r['record']['losses']) for r in response.context['rows']],
                         [('Ann', 1, 0), ('Cat', 0, 1)])        # Ben's DQ gives Ann nothing
        self.assertContains(self.page('/pr-table/'), '1–0')
        PRSeason.objects.update(is_active=False)
        self.assertContains(self.page('/pr-table/'), 'Nobody is nominated')
        self.page('/pr-eligible-players/')

    def test_elo_list_moved_to_players(self):
        self.assertRedirects(self.client.get('/elo/?q=ann&region=all'), '/player?q=ann&region=all')
        self.page(f'/elo/?season={self.season.id}')     # one season's Elo is still the old page


class HomeAndAccountTests(NewLookBase):
    def test_home_with_and_without_anything(self):
        elo.recompute_ratings()
        self.assertContains(self.page('/'), 'Melee in Michigan')
        today = datetime.date.today()
        Tournament.objects.create(id=900, name='Small', date=today, region_code=self.mi, entrant_count=8)
        Tournament.objects.create(id=901, name='Large', date=today - datetime.timedelta(3), region_code=self.mi, entrant_count=80)
        response = self.page('/')
        self.assertEqual(response.context['headline'].name, 'Large')
        self.assertEqual([e.name for e in response.context['latest']], ['Small'])
        self.switches(elo_page='off')
        self.assertNotContains(self.page('/'), 'Elo in the last')
        Set.objects.all().delete()
        Tournament.objects.all().delete()
        self.page('/')

    def test_log_in_and_account_pages_wear_the_open_look(self):
        for level, used in (('public', True), ('off', False)):
            self.switches(new_look=level)
            check = self.assertTemplateUsed if used else self.assertTemplateNotUsed
            for url in ('/accounts/login/', '/accounts/signup/', '/accounts/password/reset/'):
                response = self.page(url)
                check(response, 'base_new.html')
                self.assertContains(response, '<h1', count=1)
        self.client.force_login(get_user_model().objects.create_user('member', password='pw'))
        self.switches(new_look='public')
        for url in ('/accounts/profile/', '/accounts/email/', '/accounts/password/change/', '/accounts/logout/'):
            self.assertTemplateUsed(self.page(url), 'base_new.html')


class StaffAndMemberTests(NewLookBase):
    """Staff see edit links; members don't."""

    def test_edit_links_are_for_staff(self):
        urls = ('/player/1/', '/tournaments/101')
        self.client.force_login(get_user_model().objects.create_user('member', password='pw'))
        for url in urls:
            self.assertNotContains(self.page(url), '/admin/')
        self.staff()
        for url in urls:
            self.assertContains(self.page(url), '/admin/')
            self.assertContains(self.page(url), 'Back to the old look')
