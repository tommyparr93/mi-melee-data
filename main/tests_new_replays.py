"""Tests for replays on the new look, and for one person's upload never touching another's."""
import io
import os
import shutil
import tempfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from main import tests as old, views_replays_new
from main.models import Game, Player, PlayerTagAlias, ReplayGame, ReplaySet, ReplayUpload, Set, SiteSettings, Tournament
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


class UploadPages(TestCase):
    """The upload pages on the new look, with a real (tiny) zip read by the real ingest."""
    MAIN = 'Melee Singles WSF - Keaton (Marth) vs Walrus (Sheik)'
    SIDE = 'AM Bracket LR1 - Keaton (Marth) vs Stranger (Sheik)'
    AJAX = {'HTTP_X_REQUESTED_WITH': 'replays-upload'}

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        override = self.settings(REPLAY_ROOT=self.root)
        override.enable()
        self.addCleanup(override.disable)
        patch = mock.patch('main.replays.ingest.analyze_paths', side_effect=old._fake_analyze)
        patch.start()
        self.addCleanup(patch.stop)
        self.switches = SiteSettings(replay_upload=True, replays_public='public', new_look='public', elo_page='public')
        self.switches.save()
        self.to, self.other = organizer('organizer'), organizer('other')
        self.boss = get_user_model().objects.create_user('boss', password='x', is_staff=True)
        self.plain = get_user_model().objects.create_user('plain', password='x')
        self.keaton, self.walrus = Player.objects.create(name='Keaton'), Player.objects.create(name='Walrus')
        self.event = old.make_tournament(600, name='Gotta Gacha')
        self.site_set = Set.objects.create(id=9001, player1=self.keaton, player2=self.walrus, player1_score=2, player2_score=0,
                                           winner_id=self.keaton.id, tournament=self.event, location='Winners Semi-Final')
        self.client.force_login(self.to)

    def zip(self, *sets):
        return old._zip_bytes([(f'{title}.zip', old._set_zip(games)) for title, games in sets])

    def games(self, second='Walrus', winner=1, start=0, count=2):
        return [(f'{n} - Keaton (Marth), {second} (Sheik) - Battlefield.slp',
                 {'players': [(1, 9, 'Keaton'), (2, 19, second)], 'winner': winner, 'n': start + n}) for n in range(1, count + 1)]

    def sent(self, *sets, user=None):
        """An upload that has been read."""
        path = os.path.join(self.root, 'x.zip')
        with open(path, 'wb') as f:
            f.write(self.zip(*sets))
        upload = ReplayUpload.objects.create(tournament=self.event, uploaded_by=user or self.to, status='processing', original_name='x.zip')
        res = ingest_archive(path, self.event, upload=upload)
        ReplayUpload.objects.filter(pk=upload.pk).update(status='review', set_count=res.sets, game_count=res.games, matched_count=res.matched)
        upload.refresh_from_db()
        return upload

    def both(self):
        return self.sent((self.MAIN, self.games()), (self.SIDE, self.games('Stranger', start=10)))

    def post_file(self, data, name='export.zip', event=600, **kw):
        f = io.BytesIO(data)
        f.name = name
        with mock.patch('main.replays.jobs.start_background_ingest') as self.job, self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse('replay_upload'), {'tournament': event, 'archive': f}, **kw)

    def detail(self, upload, status=200):
        response = self.client.get(reverse('replay_upload_detail', args=[upload.pk]))
        self.assertEqual(response.status_code, status)
        return response


class UploadFormTests(UploadPages):
    def test_who_gets_in(self):
        urls = [reverse('replay_upload'), reverse('replay_upload_list'), reverse('replay_upload_detail', args=[1])]
        for user, status in ((None, 302), (self.plain, 403), (self.to, 200), (self.boss, 200)):
            self.client.logout()
            if user:
                self.client.force_login(user)
            for url in urls[:2]:
                self.assertEqual(self.client.get(url).status_code, status, (url, user))
        self.client.force_login(self.plain)
        for url in urls:
            self.assertContains(self.client.get(url), 'Adding replays is for organizers', status_code=403)
        self.switches.replay_upload = False
        self.switches.save()
        self.client.force_login(self.boss)
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 404, url)

    def test_pick_an_event(self):
        response = self.client.get(reverse('replay_upload'))
        self.assertTemplateUsed(response, 'main/ui/replays_upload.html')
        self.assertContains(response, 'Gotta Gacha')
        search = reverse('replay_upload_tournament_search')
        for q, found in (('gacha', True), ('600', True), (str(self.event.date)[:7], True), (str(self.event.date), True), ('2026-13-99', False), ('zzz', False), ('9' * 30, False)):
            response = self.client.get(search, {'q': q}, HTTP_HX_REQUEST='true')
            (self.assertContains if found else self.assertNotContains)(response, 'Gotta Gacha')
        self.assertContains(response, 'No event matches that')
        self.assertRedirects(self.client.get(search, {'q': 'gacha'}), reverse('replay_upload') + '?q=gacha')
        self.assertContains(self.client.get(reverse('replay_upload') + '?event=600'), 'Drop your replays here')
        for bad in ('x', '7', '-1'):
            self.assertContains(self.client.get(reverse('replay_upload') + f'?event={bad}'), 'Which event are they from?')

    def test_send_with_and_without_the_script(self):
        data = self.zip((self.MAIN, self.games()))
        response = self.post_file(data, **self.AJAX)
        upload = ReplayUpload.objects.get()
        self.assertEqual(response.json(), {'url': reverse('replay_upload_detail', args=[upload.pk])})
        self.job.assert_called_once_with(upload.pk)
        self.assertEqual((upload.uploaded_by, upload.tournament, upload.original_name, upload.status), (self.to, self.event, 'export.zip', 'pending'))
        with open(storage.abspath(upload.archive_path), 'rb') as f:
            self.assertEqual(f.read(), data)
        self.assertRedirects(self.post_file(data), reverse('replay_upload_detail', args=[ReplayUpload.objects.latest('id').pk]))

    def test_refusals_leave_nothing_behind(self):
        good = self.zip((self.MAIN, self.games()))
        for data, event, limit, status, words in ((b'hello', 600, 5, 400, 'isn’t a zip'), (good, 7, 5, 400, 'Pick the event'), (good, 'x', 5, 400, 'Pick the event'),
                                                  (b'x' * 3 * 1024 * 1024, 600, 1, 413, 'bigger than 1 MB')):
            with self.settings(REPLAY_MAX_UPLOAD_MB=limit):
                response = self.post_file(data, event=event, **self.AJAX)
                self.assertEqual(response.status_code, status)
                self.assertIn(words, response.json()['error'])
                self.assertContains(self.post_file(data, event=event), words, status_code=status)
        self.assertContains(self.client.post(reverse('replay_upload'), {'tournament': 600}), 'Choose a .zip file', status_code=400)
        self.assertEqual((ReplayUpload.objects.count(), os.listdir(storage.uploads_dir())), (0, []))

    def test_the_script_is_told_about_logins(self):
        self.client.logout()
        response = self.post_file(b'x', **self.AJAX)
        self.assertEqual((response.status_code, response.json()['error']), (401, 'You were logged out.'))
        self.client.force_login(self.plain)
        self.assertEqual(self.post_file(b'x', **self.AJAX).status_code, 403)
        self.assertFalse(os.path.exists(os.path.join(self.root, 'uploads')) and os.listdir(storage.uploads_dir()))

    def test_a_forged_form_is_refused_and_its_file_removed(self):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.to)
        f = io.BytesIO(self.zip((self.MAIN, self.games())))
        f.name = 'x.zip'
        self.assertEqual(strict.post(reverse('replay_upload'), {'tournament': 600, 'archive': f}).status_code, 403)
        self.assertEqual((ReplayUpload.objects.count(), os.listdir(storage.uploads_dir())), (0, []))

    def test_list_shows_your_own(self):
        mine, theirs = self.both(), ReplayUpload.objects.create(tournament=self.event, uploaded_by=self.other, original_name='theirs.zip', status='failed')
        response = self.client.get(reverse('replay_upload_list'))
        self.assertContains(response, reverse('replay_upload_detail', args=[mine.pk]))
        self.assertContains(response, '2 sets, 4 games')
        self.assertNotContains(response, 'theirs.zip')
        self.client.force_login(self.boss)
        response = self.client.get(reverse('replay_upload_list'))
        self.assertContains(response, 'theirs.zip')
        self.assertContains(response, 'organizer')
        ReplayUpload.objects.bulk_create([ReplayUpload(original_name=f'{n}.zip') for n in range(20)])
        self.assertContains(self.client.get(reverse('replay_upload_list')), 'Show more')
        more = self.client.get(reverse('replay_upload_list') + '?page=2', HTTP_HX_REQUEST='true', HTTP_HX_TARGET='more')
        self.assertEqual(len(more.context['rows']), 2)
        self.assertTemplateNotUsed(more, 'main/ui/replays_uploads.html')

    def test_old_look_still_answers(self):
        upload = self.both()
        self.switches.new_look = 'off'
        self.switches.save()
        for name, args, template in (('replay_upload', [], 'upload'), ('replay_upload_list', [], 'list'), ('replay_upload_detail', [upload.pk], 'detail')):
            self.assertTemplateUsed(self.client.get(reverse(name, args=args)), f'main/replay_upload/{template}.html')
        self.assertEqual(self.client.get(reverse('replay_upload_players', args=[upload.pk]) + '?q=k').status_code, 404)
        self.assertEqual(self.client.post(reverse('replay_upload_name', args=[upload.pk]), {'tag': 'Stranger', 'player': self.walrus.id}).status_code, 404)


class UploadReviewTests(UploadPages):
    def test_progress(self):
        upload = ReplayUpload.objects.create(tournament=self.event, uploaded_by=self.to, log='Uploaded x.zip.\n')
        self.assertContains(self.detail(upload), 'Waiting to start')
        log = 'Uploaded x.zip.\nReading x for Gotta Gacha (600)\nAbout 8 sets to read\nRead set 1: a (2 games)\nRead set 2: b (3 games)\n'
        ReplayUpload.objects.filter(pk=upload.pk).update(status='processing', log=log)
        response = self.detail(upload)
        self.assertContains(response, '25%')
        self.assertContains(response, '2 of 8 sets')
        self.assertContains(response, 'You can close this page now')
        url = reverse('replay_upload_status', args=[upload.pk])
        self.assertTemplateUsed(self.client.get(url), 'main/ui/_replays_upload_busy.html')
        ReplayUpload.objects.filter(pk=upload.pk).update(log=log + '30 games in 8 sets read in 9s\n')
        self.assertContains(self.client.get(url), 'Matching players')
        ReplayUpload.objects.filter(pk=upload.pk).update(status='review')
        self.assertEqual(self.client.get(url)['HX-Refresh'], 'true')

    def test_yours_only(self):
        upload = self.both()
        rs = upload.replay_sets.first()
        self.client.force_login(self.other)
        self.detail(upload, 404)
        for name, args, data in (('replay_upload_status', [], None), ('replay_upload_players', [], None), ('replay_upload_name', [], {'tag': 'Stranger', 'player': self.walrus.id}),
                                 ('replay_upload_publish', [], {}), ('replay_upload_unpublish', [], {}), ('replay_upload_retry', [], {}),
                                 ('replay_set_match', [rs.pk], {'match': 'side'}), ('replay_set_publish', [rs.pk], {'publish': '1'}), ('replay_game_swap', [rs.games.first().pk], {})):
            url = reverse(name, args=[upload.pk, *args])
            response = self.client.get(url) if data is None else self.client.post(url, data)
            self.assertEqual(response.status_code, 404, name)
            if data is not None:
                self.assertEqual(self.client.get(url).status_code, 405, name)
        self.assertFalse(upload.replay_sets.filter(is_published=True).exists())
        self.client.force_login(self.boss)
        self.detail(upload)

    def test_publish_and_hide(self):
        upload = self.both()
        response = self.detail(upload)
        self.assertContains(response, '2 sets ready, 1 thing to check')       # Stranger is nobody yet
        self.assertContains(response, 'Publish 2 sets')
        self.client.post(reverse('replay_upload_publish', args=[upload.pk]))
        self.assertEqual(upload.replay_sets.filter(is_published=True).count(), 2)
        self.assertContains(self.detail(upload), '2 sets are live')
        rs = upload.replay_sets.get(set=self.site_set)
        response = self.client.post(reverse('replay_set_publish', args=[upload.pk, rs.pk]), {'publish': '0'})
        self.assertTrue(response.url.endswith(f'#rs-{rs.pk}'))
        self.assertEqual(upload.replay_sets.filter(is_published=True).count(), 1)
        self.client.post(reverse('replay_upload_unpublish', args=[upload.pk]))
        self.assertFalse(upload.replay_sets.filter(is_published=True).exists())
        self.assertNotContains(self.detail(upload), 'Hide them all')

    def test_what_needs_a_look(self):
        upload = self.sent((self.MAIN, self.games(winner=2)))       # the site says 2-0 the other way
        response = self.detail(upload)
        self.assertEqual([r['trouble'] for r in response.context['look']], ['score'])
        self.assertContains(response, 'start.gg says 2–0')
        self.assertNotContains(response, 'class="pub"')
        rs = upload.replay_sets.get()
        self.client.post(reverse('replay_set_publish', args=[upload.pk, rs.pk]), {'publish': '1'})
        self.assertEqual(self.detail(upload).context['look'], [])
        self.client.post(reverse('replay_set_match', args=[upload.pk, rs.pk]), {'match': 'ignore'})
        rs.refresh_from_db()
        self.assertEqual((rs.match_status, rs.is_published, rs.set), ('unmatched', False, None))
        response = self.detail(upload)
        self.assertEqual([r['trouble'] for r in response.context['look']], ['unmatched'])
        self.assertContains(response, f'<option value="{self.site_set.id}">')
        self.client.post(reverse('replay_set_match', args=[upload.pk, rs.pk]), {'match': self.site_set.id})
        rs.refresh_from_db()
        self.assertEqual((rs.set, rs.match_status), (self.site_set, 'manual'))
        before = (rs.p1_score, rs.p2_score)
        for game in rs.games.all():
            self.client.post(reverse('replay_game_swap', args=[upload.pk, game.pk]))
        rs.refresh_from_db()
        self.assertEqual((rs.p1_score, rs.p2_score), before[::-1])

    def test_a_refused_change_says_why(self):
        upload = self.both()
        side = upload.replay_sets.get(set=None)
        url = reverse('replay_set_match', args=[upload.pk, side.pk])
        self.assertContains(self.client.post(url, {'match': self.site_set.id}, follow=True), 'That set already has replays')
        self.assertContains(self.client.post(url, {'match': ''}, follow=True), 'Pick a set first')
        self.assertContains(self.client.post(reverse('replay_upload_retry', args=[upload.pk]), follow=True), 'Only a failed upload')
        side.refresh_from_db()
        self.assertEqual(side.match_status, 'side')

    def test_failed_and_retry(self):
        upload = ReplayUpload.objects.create(tournament=self.event, uploaded_by=self.to, status='failed', archive_path='uploads/x.zip', log='FAILED: x\n')
        self.assertContains(self.detail(upload), 'Try again')
        with mock.patch('main.replays.jobs.start_background_ingest') as job:
            self.client.post(reverse('replay_upload_retry', args=[upload.pk]))
        job.assert_called_once_with(upload.pk)
        self.assertContains(self.detail(upload), 'Waiting to start')
        ReplayUpload.objects.filter(pk=upload.pk).update(status='failed', archive_path='')
        self.assertNotContains(self.detail(upload), 'Try again')

    def test_someone_elses_games_are_named(self):
        self.both()
        response = self.detail(self.sent((self.MAIN, self.games()), user=self.other), 404)
        self.client.force_login(self.other)
        response = self.detail(ReplayUpload.objects.latest('id'))
        self.assertContains(response, 'Nothing new in this file')
        self.assertContains(response, '2 games left out')
        self.assertContains(response, self.MAIN)

    def test_elo_off_never_mentions_it(self):
        self.switches.elo_page = 'off'
        self.switches.save()
        upload = self.both()
        for url in (reverse('replay_upload'), reverse('replay_upload') + '?event=600', reverse('replay_upload_list'), reverse('replay_upload_detail', args=[upload.pk]),
                    reverse('replay_upload_players', args=[upload.pk]) + '?q=k'):
            self.assertNotContains(self.client.get(url), 'Elo', msg_prefix=url)


class LinkNameTests(UploadPages):
    def link(self, upload, tag, player=None):
        return self.client.post(reverse('replay_upload_name', args=[upload.pk]), {'tag': tag, 'player': player.id if player else ''}, follow=True)

    def test_link_and_unlink(self):
        upload, elsewhere = self.both(), self.sent((self.SIDE.replace('LR1', 'LR2'), self.games('Stranger', start=50)), user=self.other)
        side = upload.replay_sets.get(set=None)
        self.assertEqual([(n['tag'], n['player'], n['sets'], n['against']) for n in self.detail(upload).context['names']], [('Stranger', None, 1, ['Keaton'])])
        self.assertContains(self.link(upload, 'Stranger', self.walrus), 'Stranger is now linked to Walrus.')
        side.refresh_from_db()
        self.assertEqual((side.player1, side.player2, side.p1_score, side.match_status), (self.keaton, self.walrus, 2, 'side'))
        self.assertEqual(set(side.games.first().players.values_list('port', 'player')), {(1, self.keaton.id), (2, self.walrus.id)})
        self.assertIsNone(elsewhere.replay_sets.get().player2)                       # another person's upload never changes
        self.assertFalse(PlayerTagAlias.objects.filter(player=self.walrus).exists())     # and nothing is learned
        self.assertEqual(self.detail(upload).context['open_names'], 0)
        self.link(upload, 'Stranger')
        side.refresh_from_db()
        self.assertIsNone(side.player2)

    def test_refusals(self):
        upload = self.both()
        side = upload.replay_sets.get(set=None)
        self.assertContains(self.link(upload, 'Stranger', self.keaton), 'already the other player')
        self.assertContains(self.link(upload, 'Nobody', self.walrus), 'isn’t in this upload')
        self.link(upload, 'Walrus', self.keaton)                                     # a set in our results keeps its players
        self.assertEqual(self.client.post(reverse('replay_upload_name', args=[upload.pk]), {'tag': 'Stranger', 'player': 99999}).status_code, 404)
        side.refresh_from_db()
        self.assertIsNone(side.player2)
        self.assertEqual(upload.replay_sets.get(set=self.site_set).player2, self.walrus)
        ReplayUpload.objects.filter(pk=upload.pk).update(status='processing')
        self.link(upload, 'Stranger', self.walrus)
        side.refresh_from_db()
        self.assertIsNone(side.player2)

    def test_finding_players(self):
        upload = self.both()
        Player.objects.create(name='Walter')
        url = reverse('replay_upload_players', args=[upload.pk])
        self.assertEqual([p.name for p in self.client.get(url, {'q': 'wal'}).context['players']], ['Walrus', 'Walter'])
        self.assertContains(self.client.get(url, {'q': 'zzz'}), 'No player by that name')
        self.assertNotContains(self.client.get(url), 'No player')
