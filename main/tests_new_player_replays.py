"""The Replays tab on a player's page: views_player.py shows it, views_replays_new.py fills it."""
from main.tests_new_replays import NewReplayPages, organizer


class ReplaysTabOnPlayerPage(NewReplayPages):
    def open(self, query='', **kw):
        return self.page(f'/player/{self.alpha.id}/{query}', **kw)

    def test_shows_for_a_player_with_replays(self):
        self.assertIn(('replays', 'Replays'), self.open().context['tabs'])
        response = self.open('?tab=replays')
        self.assertEqual(response.context['tab'], 'replays')
        self.assertTemplateUsed(response, 'main/ui/replays_player_tab.html')
        self.assertContains(response, 'href="/replays/set/9001/"')

    def test_a_visitor_never_sees_it_while_replays_are_off(self):
        self._level(replays_public='off')
        response = self.open('?tab=replays')
        self.assertEqual(response.context['tab'], 'results')
        self.assertNotIn('replays', dict(response.context['tabs']))
        self.assertNotContains(response, 'player-replays')

    def test_no_tab_without_replays(self):
        self.rs.delete()
        self.assertNotIn('replays', dict(self.open().context['tabs']))


class MenuTests(NewReplayPages):
    def test_uploads_link_is_only_for_people_who_may_upload(self):
        self._level(replay_upload=True)
        link = 'href="/replays/uploads/"'
        self.assertNotContains(self.page('/pr-table/'), link)
        self.client.force_login(self.user)
        self.assertNotContains(self.page('/pr-table/'), link)
        self.client.force_login(self.staff)
        self.assertContains(self.page('/pr-table/'), link)
        self.client.force_login(organizer('tina'))
        self.assertContains(self.page('/pr-table/'), link)
        self._level(replay_upload=False)
        self.assertNotContains(self.page('/pr-table/'), link)
