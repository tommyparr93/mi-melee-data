"""Tests for replays on the new look, and for one person's upload never touching another's."""
import os
import shutil
import tempfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from main import tests as old, views_replays_new
from main.models import Game, Player, ReplayGame, ReplaySet, ReplayUpload, Set, SiteSettings, Tournament
from main.replays import review, storage
from main.replays.ingest import SKIPPED_THEIRS, ingest_archive

KW = [(1, 9, 'Keaton'), (2, 19, 'Walrus')]


def organizer(name, **kw):
    user = get_user_model().objects.create_user(name, password='x', **kw)
    user.user_permissions.add(Permission.objects.get(codename='upload_replays'))
    return user


class TakeOverTests(TestCase):
    """A second upload never moves, takes over, hides or unpublishes another person's set."""
    TITLE = 'Melee Singles WSF - Keaton (Marth) vs Walrus (Sheik)'

    def setUp(self):
        cache.clear()
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        override = self.settings(REPLAY_ROOT=self.root)
        override.enable()
        self.addCleanup(override.disable)
        patch = mock.patch('main.replays.ingest.analyze_paths', side_effect=old._fake_analyze)
        patch.start()
        self.addCleanup(patch.stop)
        self.first, self.second = organizer('first'), organizer('second')
        self.boss = organizer('boss', is_staff=True)
        self.keaton, self.walrus = Player.objects.create(name='Keaton'), Player.objects.create(name='Walrus')
        self.event, self.wrong = old.make_tournament(500, name='Right event'), old.make_tournament(501, name='Wrong event')
        self.site_set = Set.objects.create(id=9001, player1=self.keaton, player2=self.walrus, player1_score=2, player2_score=0,
                                           winner_id=self.keaton.id, tournament=self.event, location='Winners Semi-Final')
        self.games = [(f'{n} - Keaton (Marth), Walrus (Sheik) - Battlefield.slp', {'players': KW, 'winner': 1, 'n': n})
                      for n in (1, 2)]
        self.send(self.first, self.event, self.games, publish=True)
        self.theirs = ReplaySet.objects.get()
        self.assertEqual((self.theirs.set_id, self.theirs.is_published), (9001, True))
        self.before = self.snapshot()

    def send(self, user, event, games, title=None, publish=False, **kw):
        path = os.path.join(self.root, 'export.zip')
        with open(path, 'wb') as f:
            f.write(old._zip_bytes([(f'{title or self.TITLE}.zip', old._set_zip(games))]))
        self.upload = ReplayUpload.objects.create(tournament=event, uploaded_by=user, status='processing', **kw)
        return ingest_archive(path, event, upload=self.upload, publish=publish)

    def snapshot(self):
        """Everything about the first person's set that a second upload could spoil."""
        row = ReplaySet.objects.filter(pk=self.theirs.pk).values().get()
        games = list(ReplayGame.objects.filter(replay_set_id=self.theirs.pk).order_by('id').values('id', 'game_number', 'sha256', 'file_path'))
        stats = list(Game.objects.filter(set_id=9001).order_by('game_number').values('id', 'source', 'replay_game_id'))
        return row, games, stats, all(os.path.exists(storage.abspath(g['file_path'])) for g in games)

    def assertUntouched(self):
        self.assertEqual(self.snapshot(), self.before)

    def test_same_games_at_another_event_are_skipped(self):
        res = self.send(self.second, self.wrong, self.games, publish=True)
        self.assertUntouched()
        self.assertEqual((res.sets, res.games, res.skipped_games), (0, 0, 2))
        self.assertIn(f'{SKIPPED_THEIRS}{self.TITLE}: 2 games skipped', self.upload.log)
        self.assertEqual(self.upload.replay_sets.count(), 0)
        self.assertEqual(os.listdir(os.path.join(self.root, '501')), [])     # no second copy left behind

    def test_same_games_at_the_same_event_are_skipped(self):
        res = self.send(self.second, self.event, self.games)
        self.assertUntouched()
        self.assertEqual((res.sets, res.skipped_games), (0, 2))

    def test_same_folder_name_with_other_games_makes_its_own_set(self):
        other = [('1 - x.slp', {'players': KW, 'winner': 2, 'n': 77})]
        res = self.send(self.second, self.event, other, publish=True)
        self.assertUntouched()
        self.assertEqual((res.created_sets, res.updated_sets, res.skipped_games), (1, 0, 0))
        mine = self.upload.replay_sets.get()
        self.assertNotEqual(mine.pk, self.theirs.pk)
        self.assertIsNone(mine.set_id)              # the site's set already has the first person's replays
        self.assertFalse(mine.is_published)

    def test_a_half_new_set_keeps_only_the_new_games(self):
        res = self.send(self.second, self.wrong, [self.games[0], ('9 - x.slp', {'players': KW, 'winner': 1, 'n': 99})])
        self.assertUntouched()
        self.assertEqual((res.sets, res.games, res.skipped_games), (1, 1, 1))
        self.assertEqual(self.upload.replay_sets.get().games.count(), 1)

    def test_hidden_sets_and_sets_without_an_owner_are_safe_too(self):
        review.set_published(self.theirs, False)
        for owner in (self.first, None):
            ReplayUpload.objects.filter(pk=self.theirs.upload_id).update(uploaded_by=owner)
            self.before = self.snapshot()
            self.send(self.second, self.wrong, self.games)
            self.assertUntouched()
        ReplaySet.objects.filter(pk=self.theirs.pk).update(upload=None)
        self.before = self.snapshot()
        self.send(self.second, self.wrong, self.games)
        self.assertUntouched()

    def test_an_upload_whose_account_is_gone_is_not_staff(self):
        self.send(None, self.wrong, self.games, archive_path='uploads/x.zip')
        self.assertUntouched()

    def test_your_own_games_still_update_in_place(self):
        res = self.send(self.first, self.event, self.games)
        self.theirs.refresh_from_db()
        self.assertEqual((res.created_sets, res.updated_sets, res.skipped_games), (0, 1, 0))
        self.assertEqual((self.theirs.upload, self.theirs.set_id, self.theirs.is_published), (self.upload, 9001, True))

    def test_staff_can_move_them(self):
        res = self.send(self.boss, self.wrong, self.games)
        self.theirs.refresh_from_db()
        self.assertEqual((res.skipped_games, self.theirs.tournament, self.theirs.upload), (0, self.wrong, self.upload))

    def test_linked_names_survive_sending_the_same_zip_again(self):
        title = 'AM Bracket LR1 - Keaton (Marth) vs Stranger (Sheik)'
        games = [('1 - a.slp', {'players': [(1, 9, 'Keaton'), (2, 19, 'Stranger')], 'winner': 1, 'n': 5})]
        # A main bracket set in the same zip isn't needed: the event has a set already, so this one is a side bracket.
        self.send(self.first, self.event, games, title)
        mine = self.upload.replay_sets.get()
        self.assertIsNone(mine.player2)
        ReplaySet.objects.filter(pk=mine.pk).update(player2=self.walrus)
        self.send(self.first, self.event, games, title)
        mine.refresh_from_db()
        self.assertEqual(mine.player2, self.walrus)


class NewReplayPages(old._ReplayFixture):
    """The old pages' fixture: a published Michigan set, a hidden side set, a published one out of state."""

    def setUp(self):
        super().setUp()
        self._level(new_look='public', elo_page='public')

    def page(self, url, status=200, **kw):
        response = self.client.get(url, **kw)
        self.assertEqual(response.status_code, status, url)
        return response


class BrowseTests(NewReplayPages):
    URL = '/replays/'

    def names(self, query='', **kw):
        return [row['rs'].id for row in self.page(self.URL + query, **kw).context['rows']]

    def test_who_sees_what(self):
        response = self.page(self.URL)
        self.assertTemplateUsed(response, 'main/ui/replays_browse.html')
        self.assertContains(response, 'Winners Semi-Final')
        self.assertNotContains(response, 'Charlie')             # hidden, so staff only
        self.assertNotContains(response, reverse('replay_upload'))
        self.assertEqual(self.names(), [self.rs.id])            # Michigan first, like the old page
        self.assertEqual(self.page(f'/replays/rs/{self.side.id}/peek/', 404).status_code, 404)
        self.client.force_login(self.staff)
        self.assertCountEqual(self.names(), [self.rs.id, self.side.id])
        self.assertContains(self.page(f'/replays/rs/{self.side.id}/peek/'), 'Hidden')

    def test_switches_decide_like_before(self):
        self._level(replays_public='login')
        for url in (self.URL, f'/replays/rs/{self.rs.id}/peek/'):
            self.assertEqual(self.page(url, 302).url.split('?')[0], '/accounts/login/')
        self.client.force_login(self.user)
        self.page(self.URL)
        self._level(replays_public='off')
        self.page(self.URL, 404)

    def test_old_look_is_unchanged(self):
        self._level(new_look='off')
        self.assertTemplateUsed(self.page(self.URL), 'main/replays/browser.html')
        self.page(f'/replays/rs/{self.rs.id}/peek/', 404)

    def test_every_filter(self):
        both = [self.other_rs.id, self.rs.id]
        for query, wanted in (
                ('?region=all', both), ('?region=all&sort=oldest', both[::-1]), ('?q=bravo', [self.rs.id]), ('?q=nobody', []),
                (f'?tournament={self.other_t.id}', [self.other_rs.id]), ('?character=2', [self.rs.id]), ('?character=20', []),
                ('?character=2&vs=9', [self.rs.id]), ('?character=9&vs=2&stage=31', [self.rs.id]), ('?character=2&vs=2', []),
                ('?stage=8', []), ('?min_damage=60', [self.rs.id]), ('?min_damage=80', []), ('?date_from=2026-03-15', []),
                ('?date_to=2026-03-15', [self.rs.id]), ('?date_from=rubbish&page=x&sort=zzz&stage=a', [self.rs.id])):
            self.assertEqual(self.names(query), wanted, query)
        for sort in ('upset', 'elo', 'long', 'games'):
            self.assertCountEqual(self.names(f'?region=all&sort={sort}'), both)
        self.assertContains(self.page(self.URL + '?q=nobody'), 'No replays match')
        self.assertContains(self.page(self.URL + '?character=2&vs=9'), 'Fox won 1, Marth won 1.')

    def test_character_filters_look_at_single_games(self):
        """Fox against Marth on a stage only finds sets where that very game was played there."""
        game = self.games[0]
        game.players.filter(character_id=9).update(character_id=20)      # game 1, on Battlefield: Fox against Falco
        self.assertEqual(self.names('?character=2&vs=9&stage=31'), [])
        self.assertEqual(self.names('?character=2&vs=9'), [self.rs.id])

    def test_elo_off_never_mentions_it(self):
        from main.models import SetRating
        SetRating.objects.create(set=self.set, date='2026-03-14', player1_before=1500, player1_after=1520, player2_before=1600, player2_after=1580,
                                 player1_expected=.36, tournament_k=1, margin_k=1)
        self.assertContains(self.page(self.URL), '36%')
        self.assertContains(self.page(f'/replays/rs/{self.rs.id}/peek/'), 'who had a 36% chance')
        self._level(elo_page='off')
        for url in (self.URL, f'/replays/rs/{self.rs.id}/peek/', self.URL + '?sort=upset'):
            self.assertNotContains(self.page(url), 'Elo', msg_prefix=url)

    def test_winner_comes_first_whatever_the_side(self):
        ReplaySet.objects.filter(pk=self.rs.pk).update(p1_score=1, p2_score=2)
        row = self.page(self.URL).context['rows'][0]
        self.assertEqual((row['win']['name'], row['win']['score'], row['lose']['name']), ('Bravo', 2, 'Alpha'))
        games = self.page(f'/replays/rs/{self.rs.id}/peek/').context['games']
        self.assertEqual([g['who']['name'] for g in games], ['Alpha', 'Bravo'])

    def test_show_more_carries_on_under_the_same_heading(self):
        for n in range(25):
            ReplaySet.objects.create(tournament=self.t, bracket='Melee Singles', round_code='WR1', p1_tag=f'P{n}', p2_tag='Q', is_published=True)
        first = self.page(self.URL)
        self.assertEqual(len(first.context['rows']), 20)
        self.assertContains(first, 'Show more')
        self.assertContains(first, '26 sets')
        more = self.page(f"{self.URL}?page=2&after={first.context['next_after']}", HTTP_HX_REQUEST='true', HTTP_HX_TARGET='more')
        self.assertEqual(len(more.context['rows']), 6)
        self.assertNotContains(more, 'rs-ev')

    def test_downloads_follow_their_own_switch(self):
        event = f'{self.URL}?tournament={self.t.id}'
        zips = (reverse('replay_download_tournament', args=[self.t.id]), reverse('replay_download_set', args=[self.rs.id]))
        self._level(replay_downloads='public')
        self.assertContains(self.page(event), zips[0])
        self.assertContains(self.page(f'/replays/rs/{self.rs.id}/peek/'), zips[1])
        self._level(replay_downloads='login')
        self.assertContains(self.page(event), 'Log in to download')
        self._level(replay_downloads='off')
        for url, link in ((event, zips[0]), (f'/replays/rs/{self.rs.id}/peek/', zips[1])):
            self.assertNotContains(self.page(url), link)
            self.assertNotContains(self.page(url), 'Log in to download')


class WatchTests(NewReplayPages):
    URL = '/replays/set/9001/'

    def test_the_page(self):
        response = self.page(self.URL)
        self.assertTemplateUsed(response, 'main/ui/replays_watch.html')
        self.assertContains(response, 'Winners Semi-Final at')
        self.assertContains(response, '/replays/viewer/')
        context = response.context
        self.assertEqual([g['number'] for g in context['games']], [1, 2])
        self.assertEqual(context['names'], ['Alpha', 'Bravo'])
        self.assertEqual(len(context['games'][0]['stats']), len(old_stats(self)))      # every stat the old page has
        self.assertEqual([len(g['highlights']) for g in context['client']['games']], [2, 2])

    def test_loser_on_the_left_is_turned_round(self):
        before = self.page(self.URL).context['games'][0]
        ReplaySet.objects.filter(pk=self.rs.pk).update(p1_score=1, p2_score=2)
        context = self.page(self.URL).context
        self.assertEqual(context['names'], ['Bravo', 'Alpha'])
        for was, now in zip(before['stats'], context['games'][0]['stats']):
            self.assertEqual((was['left'], was['right']), (now['right'], now['left']))
        self.assertEqual([(s['name'], s['won']) for s in context['games'][0]['sides']], [('Bravo', False), ('Alpha', True)])

    def test_hidden_sets_are_for_staff(self):
        url = f'/replays/rs/{self.side.id}/'
        self.page(url, 404)
        self.client.force_login(self.user)
        self.page(url, 404)
        self.client.force_login(self.staff)
        self.assertContains(self.page(url), 'only staff see this')

    def test_switches(self):
        self._level(replays_public='login')
        self.assertIn('/accounts/login/', self.page(self.URL, 302).url)
        self._level(replays_public='off')
        self.page(self.URL, 404)
        self._level(replays_public='public', replay_downloads='off')
        self.assertNotContains(self.page(self.URL), 'Download')
        self._level(replay_downloads='login')
        self.assertContains(self.page(self.URL), 'Log in to download')
        self.client.force_login(self.user)
        self.assertContains(self.page(self.URL), 'Download the set')

    def test_old_addresses(self):
        self.assertEqual(self.page(f'/replays/rs/{self.rs.id}/?g=2', 302).url, f'{self.URL}?g=2')
        self.assertEqual(self.page(f'{self.URL}?g=2').context['start_game'], 2)
        self.page('/replays/set/1/', 404)
        self._level(new_look='off')
        self.assertTemplateUsed(self.page(self.URL), 'main/replays/watch.html')

    def test_elo_off_and_no_games(self):
        from main.models import SetRating
        SetRating.objects.create(set=self.set, date='2026-03-14', player1_before=1500, player1_after=1520, player2_before=1600, player2_after=1580,
                                 player1_expected=.36, tournament_k=1, margin_k=1)
        self.assertContains(self.page(self.URL), 'Elo from this set')
        self._level(elo_page='off')
        self.assertNotContains(self.page(self.URL), 'Elo')
        self.rs.games.all().delete()
        self.assertContains(self.page(self.URL), 'Nothing to watch yet')

    def test_a_stock_and_its_hits_are_one_moment(self):
        shared = {'seek': 90, 'start': 100, 'end': 200, 'time': '0:01', 'side': 'left'}
        got = views_replays_new.moments([
            {**shared, 'type': 'combo', 'label': '3-hit conversion, 24%: pummel > dthrow > fair', 'damage': 24},
            {**shared, 'type': 'kill', 'label': 'Stock taken at 113%', 'damage': 24, 'end': 230},
            {**shared, 'side': 'right', 'type': 'combo', 'label': '1-hit conversion, 12%', 'damage': 12}], {'left': 'Alpha', 'right': 'Bravo'})
        self.assertEqual([(m['name'], m['moves'], m['who'], m['ko'], m['end']) for m in got], [
            ('Stock taken at 113%', '3 hits, 24%: pummel, dthrow, fair', 'Alpha', True, 230), ('1 hit, 12%', '', 'Bravo', False, 200)])


def old_stats(case):
    """The stat rows of the old watch page, to check none went missing."""
    case._level(new_look='off')
    rows = case.page(WatchTests.URL).context['games'][0]['stats']
    case._level(new_look='public')
    return rows


class PlayerTabTests(NewReplayPages):
    def tab(self, query='', target='player-replays', status=200, player=None):
        return self.page(f'/player/{(player or self.alpha).id}/replays/{query}', status, HTTP_HX_REQUEST='true', HTTP_HX_TARGET=target)

    def test_rows_and_numbers(self):
        response = self.tab()
        self.assertTemplateUsed(response, 'main/ui/replays_player_tab.html')
        self.assertContains(response, 'Bravo')
        self.assertContains(response, 'href="/replays/set/9001/"')
        context = response.context
        self.assertEqual([(r['won'], r['me']['score'], r['other']['name']) for r in context['rows']], [(True, 2, 'Bravo')])
        self.assertEqual((context['stats']['wins'], context['stats']['losses']), (1, 1))
        self.assertEqual([(r['won'], r['me']['score']) for r in self.tab(player=self.bravo).context['rows']], [(False, 1)])

    def test_filters(self):
        for query, sets, games in (('?character=2', 1, 2), ('?character=9', 0, 0), ('?stage=31', 1, 1), (f'?opponent={self.bravo.id}', 1, 2),
                                   ('?opponent=99', 0, 0), ('?character=x&stage=&page=zz', 1, 2)):
            context = self.tab(query).context
            self.assertEqual((context['total'], (context['stats'] or {'games': 0})['games']), (sets, games), query)
        self.assertContains(self.tab('?character=9'), 'No replays match')
        self.assertEqual(self.tab('?stage=31')['HX-Push-Url'], f'/player/{self.alpha.id}/?tab=replays&stage=31')

    def test_only_what_they_may_see(self):
        ReplaySet.objects.filter(pk=self.side.pk).update(player1=self.alpha)
        self.assertEqual(self.tab().context['total'], 1)
        self.assertFalse(views_replays_new.has_replays(Player.objects.create(name='New'), self.user))
        self.client.force_login(self.staff)
        self.assertEqual(self.tab().context['total'], 2)
        self._level(replays_public='off')
        self.tab(status=404)
        self.assertFalse(views_replays_new.has_replays(self.alpha, self.staff))

    def test_old_address_and_old_look(self):
        url = f'/player/{self.alpha.id}/replays/'
        self.assertEqual(self.page(url + '?stage=31&page=2', 302).url, f'/player/{self.alpha.id}/?tab=replays&stage=31')
        self.page('/player/999999/replays/', 404)
        self._level(new_look='off')
        self.assertTemplateUsed(self.page(url), 'main/replays/player_tab.html')

    def test_show_more_and_elo_off(self):
        for n in range(21):
            ReplaySet.objects.create(tournament=self.t, round_code='WR1', p1_tag='Alpha', p2_tag=f'P{n}', player1=self.alpha, is_published=True)
        self.assertContains(self.tab(), 'Show more')
        more = self.tab('?page=2', 'more-replays')
        self.assertEqual(len(more.context['rows']), 2)
        self.assertTemplateNotUsed(more, 'main/ui/replays_player_tab.html')
        self._level(elo_page='off')
        self.assertNotContains(self.tab(), 'Elo')
