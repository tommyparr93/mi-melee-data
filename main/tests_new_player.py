"""The player page on the new look: left column, tabs, results by event and by series, characters."""
import datetime
import re
from unittest import mock

from main import elo
from main.models import Character, Game, Player, PRSeason, PRSeasonResult, Region, Set, Stage, Tournament, TournamentSeries
from main.player_page import small_line
from main.tests_new_look import NewLookBase

SWAP = {'HX-Request': 'true'}


class PlayerBase(NewLookBase):
    """Ann goes to Lake Weekly four times (2nd, 1st, 1st, 3rd) and to Big One, which is in no series."""

    def setUp(self):
        super().setUp()
        self.weekly = [self.one]
        for n, (day, winner) in enumerate(((8, self.ann), (15, self.ann), (22, self.cat)), start=2):
            event = Tournament.objects.create(id=200 + n, name=f'Lake Weekly {n}', date=datetime.date(2026, 7, day),
                                              series=self.series, entrant_count=8, region_code=self.mi)
            self.make(200 + n, event, self.ann, self.cat, winner, *((2, 0) if winner == self.ann else (0, 2)))
            self.weekly.append(event)
        for event, place in zip(self.weekly, (2, 1, 1, 3)):
            self.place(event, ann=place)
        elo.recompute_ratings()

    def groups(self, query=''):
        return self.page('/player/1/?tab=results&by=series' + query).context['groups']


class LeftColumnTests(PlayerBase):
    def test_small_text_and_plays_most_at_are_gone(self):
        for url in ('/player/1/', '/player/1/?tab=results', '/player/1/?tab=wins', '/player/1/?tab=h2h'):
            response = self.page(url)
            for words in ('Plays most at', 'Plays at', 'Records count', 'not the power ranking', 'longest odds', 'class="note"'):
                self.assertNotContains(response, words, msg_prefix=url)

    def test_events_out_of_state(self):
        self.assertNotContains(self.page('/player/1/'), 'out of state')
        self.two.region_code = Region.objects.get_or_create(id=10, defaults={'name': 'Out of State'})[0]
        self.two.save()
        self.assertContains(self.page('/player/1/'), '1 out of state')


class JourneyButtonTests(PlayerBase):
    def test_every_player_page_leads_to_the_journey(self):
        self.switches(journey_access='public')
        self.assertContains(self.page('/player/1/'), 'href="/journey/?player=1">Journey map</a>')
        self.switches(journey_access='off')
        self.assertNotContains(self.page('/player/1/'), '/journey/')


class ResultsTests(PlayerBase):
    def test_there_is_one_results_tab_with_two_views(self):
        response = self.page('/player/1/?tab=results')
        self.assertNotIn('series', [key for key, _ in response.context['tabs']])
        self.assertFalse(response.context['by_series'])
        self.assertContains(response, 'aria-current="true">By event')
        self.assertContains(self.page('/player/1/?tab=results&by=series'), 'aria-current="true">By series')

    def test_old_addresses(self):
        series = self.page('/player/1/?tab=series').context
        self.assertEqual((series['tab'], series['by_series']), ('results', True))
        events = self.page('/player/1/?tab=tournaments').context
        self.assertEqual((events['tab'], events['by_series']), ('results', False))
        one = self.page('/player/1/?tab=results&series=lake-weekly').context
        self.assertEqual((one['by_series'], one['total']), (False, 4))

    def test_series_rows_add_up_to_all_events(self):
        weekly, loose = self.groups()
        self.assertEqual([weekly[k] for k in ('went', 'total', 'won', 'best', 'wins', 'losses')], [4, 4, 2, '1st', 3, 2])
        self.assertEqual(weekly['last'], datetime.date(2026, 7, 22))
        self.assertEqual((loose['key'], loose['went'], loose['total'], loose['line']), ('none', 1, None, None))
        facts = self.page('/player/1/').context['facts']
        self.assertEqual(weekly['went'] + loose['went'], facts['events'])
        self.assertEqual((weekly['wins'] + loose['wins'], weekly['losses'] + loose['losses']), (facts['wins'], facts['losses']))

    def test_net_elo_is_the_sum_of_the_events(self):
        weekly = self.groups()[0]
        runs = self.page('/player/1/?tab=results&series=lake-weekly').context['runs']
        self.assertAlmostEqual(weekly['net'], sum(run['delta'] for run in runs))

    def test_a_season_counts_only_its_events(self):
        rows = self.groups(f'&season={self.season.id}')
        self.assertEqual([(r['key'], r['went'], r['total']) for r in rows], [('lake-weekly', 1, 1)])

    def test_an_event_with_only_a_dq_is_not_a_visit(self):
        rows = self.page('/player/2/?tab=results&by=series').context['groups']
        self.assertEqual([r['key'] for r in rows], ['lake-weekly'])

    def test_unconfirmed_series_are_not_named(self):
        TournamentSeries.objects.filter(pk=self.series.pk).update(status='suggested')
        response = self.page('/player/1/?tab=series')
        self.assertFalse(response.context['by_series'])
        self.assertNotContains(response, 'By series')

    def test_events_in_no_series(self):
        response = self.page('/player/1/?tab=results&series=none')
        self.assertEqual([r['event'].id for r in response.context['runs']], [102])
        self.assertContains(response, 'No series (1)')

    def test_name_goes_to_the_series_and_the_bar_opens(self):
        response = self.page('/player/1/?tab=results&by=series')
        self.assertContains(response, '<a class="name" href="/series/lake-weekly/">Lake Weekly</a>')
        self.assertContains(response, 'at=lake-weekly')

    def test_opening_a_series(self):
        response = self.page('/player/1/?tab=results&by=series&at=lake-weekly', headers=SWAP)
        self.assertNotContains(response, 'class="tabs"')
        self.assertEqual([r['event'].id for r in response.context['runs']], [204, 203, 202, 101])
        self.assertEqual([p[1] for p in response.context['points']], [2, 1, 1, 3])
        self.assertContains(response, 'data-places="places-lake-weekly"')
        for event in self.weekly:
            self.assertContains(response, f'/tournaments/{event.id}/players/1/sets')
        season = self.page(f'/player/1/?tab=results&by=series&at=lake-weekly&season={self.season.id}', headers=SWAP)
        self.assertEqual([r['event'].id for r in season.context['runs']], [101])
        self.assertNotContains(season, 'data-places')       # one place is no line
        self.assertNotContains(self.page('/player/1/?tab=results&by=series&at=none', headers=SWAP), 'data-places')
        self.assertContains(self.page('/player/1/?by=series&at=nope', headers=SWAP), 'No results match')
        self.assertContains(self.page('/player/1/?tab=results&by=series&at=lake-weekly'), '<h1')    # opened as a page

    def test_more_than_twenty_visits_wait_behind_a_button(self):
        for n in range(20):
            event = Tournament.objects.create(id=300 + n, name=f'Lake Weekly {n + 9}', date=datetime.date(2026, 3, n + 1), series=self.series)
            self.make(300 + n, event, self.ann, self.cat, self.ann)
        response = self.page('/player/1/?tab=results&by=series&at=lake-weekly', headers=SWAP)
        self.assertEqual((len(response.context['runs']), len(response.context['more_runs'])), (20, 4))
        self.assertContains(response, 'Show all 24 events')

    def test_more_than_twenty_series(self):
        for n in range(21):
            series = TournamentSeries.objects.create(name=f'S{n}', slug=f's{n}', status='confirmed')
            event = Tournament.objects.create(id=400 + n, name=f'S{n}', date=datetime.date(2026, 3, 1), series=series)
            self.make(400 + n, event, self.ann, self.cat, self.ann)
        self.assertEqual(len(self.groups()), 20)
        self.assertEqual(len(self.groups('&all=1')), 23)

    def test_no_elo(self):
        self.switches(elo_page='off')
        for query in ('&by=series', '&by=series&at=lake-weekly', ''):
            response = self.page('/player/1/?tab=results' + query, headers=SWAP)
            self.assertNotContains(response, 'Elo')
            self.assertNotContains(response, 'class="delta')

    def test_nobody_and_nothing(self):
        Player.objects.create(id=9, name=None)
        response = self.page('/player/9/?tab=series')
        self.assertContains(response, 'No results match')
        self.assertNotContains(response, 'By series')
        self.assertNotContains(response, 'data-filters')

    def test_visitor_member_and_staff_get_the_same_tabs(self):
        visitor = [key for key, _ in self.page('/player/1/').context['tabs']]
        self.staff()
        response = self.page('/player/1/')
        self.assertLessEqual(set(visitor), {key for key, _ in response.context['tabs']})
        self.assertContains(response, '/admin/main/player/1/change/')

    def test_small_line(self):
        self.assertIsNone(small_line([1, 2]))
        line = small_line([1, 4, 2])
        self.assertEqual((line['points'], line['wins']), ('4.0,5.0 65.0,25.0 126.0,15.0', [(4.0, 5.0)]))


class OtherTabsTests(PlayerBase):
    def test_power_rankings_tab_only_when_ranked(self):
        self.assertNotIn('rankings', dict(self.page('/player/1/').context['tabs']))
        done = PRSeason.objects.create(name='Fall 2024', start_date='2024-07-01', end_date='2024-12-31', region_code=self.mi)
        PRSeasonResult.objects.create(player=self.ann, pr_season=done, rank='3')
        self.assertContains(self.page('/player/1/?tab=rankings'), f'/pr_season/{done.id}')

    def test_characters(self):
        self.switches(stage_analytics='public')
        self.assertContains(self.page('/player/1/?tab=stages'), 'No characters or stages recorded')
        fox, marth = (Character.objects.create(name=name) for name in ('Fox', 'Marth'))
        stage = Stage.objects.create(id=31, name='Battlefield')
        for set_id, number, winner in ((1, 1, self.ann), (1, 2, self.ben), (3, 1, self.ann)):
            Game.objects.create(set_id=set_id, game_number=number, source='startgg', stage=stage, winner=winner,
                                player1_character=fox, player2_character=marth)
        context = self.page('/player/1/?tab=characters').context
        self.assertEqual([(p['title'], [r['end'] for r in p['rows']]) for p in context['lists']],
                         [('Plays as', [3]), ('Against', ['2–1']), ('Stages', ['2–1'])])
        self.assertEqual((context['coverage']['games'], context['coverage']['sets_with_games']), (3, 2))
        season = self.page(f'/player/1/?tab=characters&season={self.season.id}').context
        self.assertEqual([r['end'] for r in season['lists'][0]['rows']], [2])
        self.assertContains(self.page('/player/4/?tab=characters&pr=1'), 'No games match')

    def test_games_by_year(self):
        self.switches(stage_analytics='public')
        fox = Character.objects.create(name='Fox')
        event = Tournament.objects.create(id=500, name='Old One', date=datetime.date(2025, 1, 1))
        self.make(500, event, self.ann, self.ben, self.ann)
        for set_id in (1, 500):
            Game.objects.create(set_id=set_id, game_number=1, source='startgg', winner=self.ann, player1_character=fox)
        years = self.page('/player/1/?tab=characters').context['years']
        self.assertEqual([(y['year'], y['total'], y['characters'][0][1]) for y in years], [(2026, 1, 100), (2025, 1, 100)])


class OldLookTests(PlayerBase):
    LEVEL = 'off'

    def test_the_old_page_still_answers(self):
        for tab in ('', '?tab=tournaments', '?tab=h2h', '?tab=series'):
            response = self.page('/player/1/' + tab)
            self.assertTemplateUsed(response, 'main/player_detail.html')


class PrViewTests(PlayerBase):
    """The switch beside the tabs: PR notable players, current season, and it stays on."""

    def setUp(self):
        super().setUp()
        self.now = PRSeason.objects.create(name='Summer 2026', start_date='2026-07-01', end_date='2026-12-31',
                                           region_code=self.mi, is_active=True)
        Tournament.objects.filter(id__in=(102, 202, 203)).update(pr_season=self.now)
        self.make(300, self.two, self.ann, self.dan, self.ann)      # Dan is not PR notable
        elo.recompute_ratings()
        elsewhere = mock.patch('main.pr_notable.ranked_elsewhere_ids', return_value=set())
        elsewhere.start()
        self.addCleanup(elsewhere.stop)

    def flip(self, way, query='tab=h2h'):
        return self.client.get(f'/player/1/?{query}&prview={way}', headers=SWAP)

    def opponents(self, url='/player/1/?tab=h2h'):
        return {o['player'].id: (o['wins'], o['losses']) for o in self.page(url).context['opponents']}

    def test_on_means_notable_players_in_the_current_season(self):
        self.assertEqual(set(self.opponents()), {2, 3, 4})
        response = self.flip('on')
        self.assertContains(response, 'aria-checked="true"')
        self.assertEqual(response['HX-Replace-Url'], f'/player/1/?tab=h2h&season={self.now.id}&pr=1')
        self.assertEqual(self.opponents(), {3: (3, 0)})

    def test_it_stays_on_for_the_next_player_until_switched_off(self):
        self.flip('on')
        context = self.page('/player/3/').context
        self.assertEqual((context['pr_only'], context['season_id'], context['tab']), (True, self.now.id, 'overview'))
        self.assertEqual(context['total'], 3)
        self.assertContains(self.page('/player/4/?tab=h2h'), 'aria-checked="true"')
        off = self.flip('off', f'tab=h2h&season={self.now.id}&pr=1')
        self.assertEqual(off['HX-Replace-Url'], '/player/1/?tab=h2h')
        context = self.page('/player/3/').context
        self.assertEqual((context['pr_only'], context['season_id']), (False, None))

    def test_without_javascript_and_what_you_picked_is_kept(self):
        response = self.client.get('/player/1/?tab=results&by=series&prview=on')
        self.assertRedirects(response, f'/player/1/?tab=results&by=series&season={self.now.id}&pr=1')

    def test_a_shared_link_shows_it_once(self):
        self.assertEqual(self.opponents('/player/1/?tab=h2h&pr=1'), {3: (3, 0)})
        self.assertFalse(self.page('/player/1/').context['pr_only'])

    def test_another_season_can_still_be_picked(self):
        self.flip('on')
        self.assertEqual(self.opponents(f'/player/1/?tab=h2h&season={self.season.id}'), {3: (0, 1)})
        self.assertEqual(self.opponents('/player/1/?tab=h2h&season=all'), {3: (3, 2)})
        self.assertIn('season=all', self.page('/player/1/?tab=h2h&season=all').context['kept'])

    def test_results_count_only_those_sets(self):
        self.flip('on')
        runs = {r['event'].id: r for r in self.page('/player/1/?tab=results').context['runs']}
        self.assertEqual(set(runs), {102, 202, 203})
        self.assertEqual((runs[102]['wins'], runs[102]['losses']), (1, 0))
        self.assertAlmostEqual(runs[102]['delta'], Set.objects.get(pk=3).rating.player1_after - Set.objects.get(pk=3).rating.player1_before)
        weekly, loose = self.page('/player/1/?tab=results&by=series').context['groups']
        self.assertEqual((weekly['went'], loose['went']), (2, 1))
        sets = self.page('/tournaments/102/players/1/sets?player_page=1&pr=1').context['rows']
        self.assertEqual([r['id'] for r in sets], [3])

    def test_somebody_with_no_such_sets_still_opens(self):
        self.switches(stage_analytics='public')
        self.make(301, self.one, Player.objects.create(id=5, name='Eve'), self.ben, self.ben)
        self.flip('on')
        for tab in ('overview', 'results', 'results&by=series', 'h2h'):
            self.assertContains(self.page(f'/player/5/?tab={tab}'), 'No sets against PR notable players in Summer 2026')
        self.assertContains(self.page('/player/5/?tab=wins'), 'No upset wins against PR notable players')
        self.assertContains(self.page('/player/5/?tab=characters'), 'No games match')

    def test_with_no_running_season_every_season_counts(self):
        PRSeason.objects.update(is_active=False)
        self.flip('on')
        self.assertEqual(self.opponents(), {3: (3, 2)})


class SeriesListTests(PlayerBase):
    def test_the_series_page_and_its_events_show_the_same_list(self):
        def rows(url):
            html = self.page(url).content.decode()
            pane = html[html.index('<nav class="card pane pics"'):html.index('<article class="detail">')]
            self.assertIn('<h2>Lake Weekly</h2>', pane)
            self.assertIn('aria-current="true">This series</a>', pane)
            return re.findall(r'<h3>.*?</h3>|<a class="pic.*?</a>', pane.replace(' aria-current="page"', ''), re.S)
        found = rows('/series/lake-weekly/')
        self.assertEqual(len([r for r in found if 'class="pic' in r]), 4)
        self.assertEqual(found, rows('/tournaments/202?list=series'))
