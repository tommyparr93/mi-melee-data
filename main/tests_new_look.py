"""Tests for the new look: the switch, search, event page, player page, robots and sitemap."""
import datetime
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings

from main import elo, records
from main.models import (MICHIGAN_REGION_CODE, Player, PlayerRating, PlayerTagAlias, PRSeason, Region, Set, SiteSettings,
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
        for old, new in (('?tab=elo', 'elo'), ('?tab=wins', 'elo'), ('?tab=tournaments', 'results'), ('?tab=replays', 'results'),
                         (f'?pr_season={self.season.id}', 'h2h'), ('?tab=nonsense', 'overview')):
            self.assertEqual(self.page('/player/1/' + old).context['tab'], new, old)

    def test_silly_filters_are_ignored(self):
        for query in ('season=abc', 'season=99999999999', 'season=²', 'vs=abc', 'sort=nope&tab=h2h', 'series=nope&tab=results'):
            self.page('/player/1/?' + query)

    def test_no_elo_and_no_sets(self):
        Player.objects.create(id=9, name=None)
        response = self.page('/player/9/')
        self.assertContains(self.page('/player/9/?tab=elo'), 'No Elo yet')
        self.assertContains(response, 'No name')
        for tab in ('overview', 'results', 'h2h'):
            self.page(f'/player/9/?tab={tab}')
        self.assertEqual(self.client.get('/player/12345/').status_code, 404)

    def test_elo_switched_off_shows_no_elo_anywhere(self):
        self.switches(elo_page='off')
        for tab in ('overview', 'results', 'h2h', 'elo', 'series'):
            response = self.page(f'/player/1/?tab={tab}&sort=net')
            self.assertNotContains(response, '<dt>Elo</dt>')
            self.assertNotContains(response, 'tab=elo')
            self.assertNotContains(response, 'Net Elo')
            self.assertNotContains(response, 'class="delta')

    def test_overview_leads_with_results_and_opponents(self):
        response = self.page('/player/1/')
        self.assertEqual([r['event'].id for r in response.context['runs']], [102, 101])
        self.assertEqual([(o['player'].id, o['wins'], o['losses']) for o in response.context['opponents']],
                         [(3, 1, 1), (2, 1, 0)])
        self.assertNotContains(response, 'data-chart')
        self.assertNotContains(response, 'class="delta')

    def test_elo_tab_has_the_number_the_chart_and_the_best_wins(self):
        response = self.page('/player/1/?tab=elo')
        self.assertContains(response, 'Not the power ranking')
        self.assertContains(response, 'data-chart')
        self.assertContains(response, 'Best wins')

    def test_plays_at(self):
        response = self.page('/player/1/?tab=series')
        self.assertEqual([(s['series'].name, s['went'], s['total']) for s in response.context['series']], [('Lake Weekly', 1, 1)])
        self.assertEqual(response.context['home'], self.series)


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
