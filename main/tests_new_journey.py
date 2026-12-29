"""Tests for the Journey page on the new look."""
import datetime
import json

from django.contrib.auth import get_user_model
from django.core.cache import cache

from main.models import PRSeasonResult, SetRating, Tournament
from main.tests_new_look import NewLookBase

PAGE, OLD_STREET_MAP = 'main/ui/journey_page.html', 'main/journey/timeline.html'


class JourneyBase(NewLookBase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.switches(journey_v2=True, journey_access='public', elo_journey='public')
        for event, town, lat in ((self.one, 'Lansing', 42.7), (self.two, 'Detroit', 42.3)):
            event.city, event.state, event.lat, event.lng, event.entrant_count = town, 'MI', lat, -84.0, 30
            event.save()

    def tearDown(self):
        cache.clear()

    def trips(self, player=1):
        return json.loads(self.page(f'/journey/trips/?player={player}').content)

    def config(self, url):
        return self.page(url).context['config']


class JourneyPageTests(JourneyBase):
    def test_a_player_page_names_them_and_has_no_old_framework(self):
        response = self.page('/journey/?player=2')
        self.assertTemplateUsed(response, PAGE)
        self.assertContains(response, '<h1>Ben &lt;b&gt;</h1>')
        self.assertNotContains(response, 'bootstrap')
        self.assertNotContains(response, 'jquery')

    def test_without_a_player_it_asks_for_one_and_offers_the_ranked(self):
        PRSeasonResult.objects.create(pr_season=self.season, player=self.cat, rank='2')
        PRSeasonResult.objects.create(pr_season=self.season, player=self.ann, rank='1')
        PRSeasonResult.objects.create(pr_season=self.season, player=self.ben, rank='HM')
        response = self.page('/journey/')
        self.assertContains(response, 'Type a name')
        self.assertEqual([r.player_id for r in response.context['ranked']], [1, 3])
        self.assertNotContains(response, 'journey-config')

    def test_an_unknown_player_says_so(self):
        for asked in ('999', 'abc', '99999999999999'):
            self.assertContains(self.page(f'/journey/?player={asked}'), 'No such player')

    def test_old_addresses(self):
        self.assertEqual(self.config('/journey/?player=1&year=2026')['year'], 2026)
        self.assertIsNone(self.config('/journey/?player=1&year=x')['year'])
        for layout, full in (('timeline', False), ('split', False), ('cinematic', True), ('nonsense', False)):
            self.assertEqual(self.config(f'/journey/?player=1&layout={layout}')['full'], full, layout)
        self.switches(journey_default_layout='cinematic')
        self.assertTrue(self.config('/journey/?player=1')['full'])
        self.assertFalse(self.config('/journey/?player=1&layout=split')['full'])

    def test_search_box_links_to_journeys(self):
        response = self.page('/journey/players/?q=be')
        self.assertContains(response, 'href="/journey/?player=2"')
        self.assertContains(response, 'Ben &lt;b&gt;')
        self.assertContains(self.page('/journey/players/?q=zzz'), 'No player called')
        self.assertNotContains(self.page('/journey/players/?q=b'), 'href')


class JourneySwitchTests(JourneyBase):
    def test_off_hides_everything(self):
        self.switches(journey_access='off')
        for url in ('/journey/?player=1', '/journey/trips/?player=1', '/journey/players/?q=ann'):
            self.assertEqual(self.client.get(url).status_code, 404, url)

    def test_members_only(self):
        self.switches(journey_access='login')
        self.assertEqual(self.client.get('/journey/?player=1').status_code, 302)
        self.assertEqual(self.client.get('/journey/trips/?player=1').status_code, 302)
        self.client.force_login(get_user_model().objects.create_user('member', password='pw'))
        self.assertTemplateUsed(self.page('/journey/?player=1'), PAGE)

    def test_the_old_look_still_answers(self):
        self.switches(new_look='off')
        self.assertTemplateUsed(self.page('/journey/?player=1'), OLD_STREET_MAP)
        self.switches(new_look='staff')
        self.assertTemplateUsed(self.page('/journey/?player=1'), OLD_STREET_MAP)
        self.staff()
        self.client.post('/look/', {'look': 'new'})
        self.assertTemplateUsed(self.page('/journey/?player=1'), PAGE)

    def test_street_map_off_keeps_the_page_it_had(self):
        self.switches(journey_v2=False)
        self.assertTemplateUsed(self.page('/journey/?player=1'), 'main/player_journey.html')
        self.assertEqual(self.client.get('/journey/trips/?player=1').status_code, 404)


class JourneyTripsTests(JourneyBase):
    def test_dqs_are_neither_wins_nor_losses(self):
        first, second = self.trips()['journey']
        self.assertEqual((first['name'], first['wins'], first['losses']), ('Lake Weekly 1', 1, 1))
        self.assertEqual((second['wins'], second['losses']), (1, 0))
        self.assertEqual([s['result'] for s in second['sets']], ['W', 'DQ'])
        self.assertEqual(second['opponent_ids'], [3])

    def test_an_event_of_only_dqs_is_no_trip(self):
        self.assertEqual([e['tournament_id'] for e in self.trips(2)['journey']], [101])

    def test_events_without_a_place_or_online_are_left_out(self):
        Tournament.objects.filter(id=101).update(lat=None)
        Tournament.objects.filter(id=102).update(online=True)
        self.assertEqual(self.trips()['journey'], [])

    def test_names_are_cleaned(self):
        self.ben.name = 'Ben (#20, SSBM Rank 2025)'
        self.ben.save()
        self.assertEqual(self.trips()['journey'][0]['sets'][0]['opp'], 'Ben')

    def rate(self):
        SetRating.objects.create(set_id=1, date=datetime.date(2026, 2, 1), player1_before=1500, player1_after=1520,
                                 player2_before=1500, player2_after=1480, player1_expected=.2, tournament_k=1, margin_k=1)
        cache.clear()

    def test_elo_only_for_those_who_may_see_it(self):
        self.rate()
        event = self.trips()['journey'][0]
        self.assertEqual((event['elo_after'], event['upsets'][0]['opp']), (1520, 'Ben <b>'))
        self.switches(elo_journey='login')
        self.assertNotIn('elo_after', self.trips()['journey'][0])
        self.client.force_login(get_user_model().objects.create_user('member', password='pw'))
        self.assertIn('elo_after', self.trips()['journey'][0])

    def test_elo_off_never_mentions_it(self):
        self.rate()
        self.switches(elo_journey='off', elo_page='off')
        self.assertNotContains(self.page('/journey/?player=1'), 'Elo')
        data = self.trips()
        self.assertFalse(data['elo_enabled'])
        self.assertFalse([k for event in data['journey'] for k in event if 'elo' in k])

    def test_unknown_player(self):
        for asked in ('', '?player=999', '?player=x'):
            self.assertEqual(self.client.get('/journey/trips/' + asked).status_code, 404)
