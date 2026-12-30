"""Staff fill in a character or set Michigan right on the player page and in the players panel."""
from unittest import mock

from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model

from main import elo
from main.models import Character, EloSeedOverride, Region, Set
from main.tests_new_look import NewLookBase

HTMX = {'HX-Request': 'true'}


class QuickEditTests(NewLookBase):
    def setUp(self):
        super().setUp()
        self.fox, self.marth = (Character.objects.get_or_create(name=n, defaults={'icon_path': f'/{n}.png'})[0] for n in ('Fox', 'Marth'))
        Character.objects.filter(icon_path=None).update(icon_path='/x.png')
        self.client.force_login(get_user_model().objects.create_superuser('boss', password='pw'))

    def send(self, player, **data):
        return self.client.post(f'/player/{player.id}/quick-edit/', data, headers=HTMX)

    def now(self, player):
        player.refresh_from_db()
        return player.main_char_id, player.region_code_id

    def test_character_is_filled_in_once_and_can_be_undone(self):
        for url in ('/player/1/', '/player/1/peek/'):
            self.assertContains(self.client.get(url), 'Add character')
        response = self.send(self.ann, character=self.fox.id)
        self.assertContains(response, 'Plays Fox')
        self.assertContains(response, 'Undo')
        self.assertNotContains(response, 'Add character')
        self.assertNotContains(self.send(self.ann, character=self.marth.id), 'Undo')     # never replaced
        self.assertEqual(self.now(self.ann)[0], self.fox.id)
        self.assertContains(self.send(self.ann, undo=1), 'Add character')
        self.assertIsNone(self.now(self.ann)[0])
        self.assertEqual(LogEntry.objects.count(), 2)

    def test_region_becomes_michigan_and_can_be_undone(self):
        self.assertNotContains(self.client.get('/player/1/'), 'Set to Michigan')
        ohio = Region.objects.get_or_create(id=99, defaults={'name': 'Ohio'})[0]
        for before in (None, ohio):
            self.cat.region_code = before
            self.cat.save()
            self.assertContains(self.client.get('/player/3/'), 'Set to Michigan')
            self.assertNotContains(self.send(self.cat, region='mi'), 'Set to Michigan')
            self.assertEqual(self.now(self.cat)[1], self.mi.id)
            self.send(self.cat, undo=1)
            self.assertEqual(self.now(self.cat)[1], before and before.id)

    def test_undo_leaves_other_players_and_later_edits_alone(self):
        self.send(self.ann, character=self.fox.id)
        self.send(self.ben, undo=1)
        self.assertEqual(self.now(self.ann)[0], self.fox.id)
        self.send(self.cat, character=self.fox.id)
        self.send(self.ann, undo=1)             # two tabs: the older change can still be undone
        self.assertEqual((self.now(self.ann)[0], self.now(self.cat)[0]), (None, self.fox.id))
        self.cat.refresh_from_db()
        self.cat.main_char = self.marth
        self.cat.save()
        self.send(self.cat, undo=1)
        self.assertEqual(self.now(self.cat)[0], self.marth.id)

    def test_the_panel_gets_the_panel_back(self):
        self.assertContains(self.send(self.ann, character=self.fox.id, **{'from': 'panel'}), 'Open full page')

    def test_without_htmx_and_with_nonsense(self):
        self.assertRedirects(self.client.post('/player/1/quick-edit/', {'character': self.fox.id}), '/player/1/')
        for wrong in ('x', '', '999999'):
            self.assertEqual(self.send(self.ben, character=wrong).status_code, 404)
        self.assertEqual(self.client.get('/player/1/quick-edit/').status_code, 405)

    def test_only_staff_who_may_change_players(self):
        self.client.logout()
        for user in (None, get_user_model().objects.create_user('ann2', password='pw'),
                     get_user_model().objects.create_user('helper', password='pw', is_staff=True)):
            if user:
                self.client.force_login(user)
            for url in ('/player/3/', '/player/3/peek/'):
                self.assertNotContains(self.client.get(url), 'quick-edit')
            self.assertEqual(self.send(self.cat, region='mi').status_code, 403)
        self.assertEqual(self.now(self.cat), (None, None))


class FixASetTests(NewLookBase):
    def setUp(self):
        super().setUp()
        elo.recompute_ratings()
        self.boss = get_user_model().objects.create_superuser('boss', password='pw')
        self.client.force_login(self.boss)

    def send(self, set_id=2, **data):
        return self.client.post(f'/sets/{set_id}/fix/', data, headers=HTMX)

    def eligible(self, set_id=2):
        return Set.objects.get(pk=set_id).pr_eligible

    def test_leave_a_set_out_and_count_it_again(self):
        with mock.patch('main.views_quick_edit.elo.request_recompute') as again:
            self.assertContains(self.send(count='no'), 'Count it again')
            self.assertFalse(self.eligible())
            self.assertContains(self.send(count='yes'), 'Leave this set out')
            self.assertTrue(self.eligible())
        self.assertEqual((again.call_count, LogEntry.objects.count()), (2, 2))

    def test_a_dq_never_counts_again(self):
        self.assertContains(self.client.get('/sets/4/fix/'), 'never counts')
        self.send(4, count='yes')
        self.assertFalse(self.eligible(4))

    def test_a_starting_elo_by_hand_and_back_to_automatic(self):
        self.assertContains(self.send(player=self.cat.id, start='2100'), 'value="2100"')
        self.assertEqual(EloSeedOverride.objects.get().rating, 2100)
        EloSeedOverride.objects.update(note='from the national list')
        self.send(player=self.cat.id, start='2200')
        self.assertEqual(EloSeedOverride.objects.values_list('rating', 'note').get(), (2200, 'from the national list'))
        for wrong in ('', '-5', '4001', 'abc', '²'):
            self.assertContains(self.send(player=self.cat.id, start=wrong), 'from 0 to 4000')
        self.assertContains(self.send(player=self.dan.id, start='2100'), 'from 0 to 4000')      # not in this set
        self.assertEqual(EloSeedOverride.objects.get().rating, 2200)
        self.send(player=self.cat.id, start='2200', auto='1')
        self.assertFalse(EloSeedOverride.objects.exists())

    def test_only_staff_who_may_change_sets(self):
        self.assertContains(self.page('/tournaments/101'), '/sets/2/fix/')
        for user in (None, get_user_model().objects.create_user('helper', password='pw', is_staff=True)):
            self.client.logout()
            if user:
                self.client.force_login(user)
            self.assertNotContains(self.page('/tournaments/101'), '/fix/')
            self.assertEqual(self.client.get('/sets/2/fix/').status_code, 403)
            self.assertEqual(self.send(count='no').status_code, 403)
        self.assertTrue(self.eligible())
