"""Core logic tests.

Focus: the pure stats math (win/loss/rate, head-to-head), the query-param
parser used across analytics, and the caching freshness contract (the
highest-risk Tier-1 change — a stale cache would be a correctness bug, so
its data-version invalidation is locked down here).
"""
from django.test import TestCase, SimpleTestCase, RequestFactory
from django.core.cache import cache
from django.http import HttpResponse
from django.contrib.auth import get_user_model
from django.urls import reverse

from main.models import Player, Tournament, Set, PRSeason, PRSeasonResult
from main.views import (
    player_detail_calculations,
    get_head_to_head_results,
    _parse_int_param,
    _data_version,
    cached_partial,
    _rank_sort_key,
)


class _RankStub:
    def __init__(self, rank):
        self.rank = rank


class RankSortKeyTests(SimpleTestCase):
    """Locks the PR rank order: numbers ascending by value (not string),
    then text ranks (HM before IM, as the published rankings list them), then any other text alphabetically."""

    def _sorted(self, ranks):
        return [r.rank for r in sorted((_RankStub(x) for x in ranks),
                                       key=_rank_sort_key)]

    def test_numeric_orders_by_value_not_string(self):
        self.assertEqual(self._sorted(['10', '2', '1', '3']),
                         ['1', '2', '3', '10'])

    def test_text_ranks_come_after_numbers(self):
        self.assertEqual(self._sorted(['IM', '2', 'HM', '1', '10']),
                         ['1', '2', '10', 'HM', 'IM'])

    def test_unknown_text_after_known_alphabetical(self):
        self.assertEqual(self._sorted(['ZZ', 'HM', 'IM']),
                         ['HM', 'IM', 'ZZ'])

    def test_blank_rank_does_not_crash(self):
        # empty/None ranks are treated as text, sorted last — must not raise
        self.assertEqual(self._sorted(['1', '', None]), ['1', '', None])


def make_tournament(tid, name="T", date="2024-01-01"):
    return Tournament.objects.create(id=tid, name=name, date=date)


def make_set(sid, p1, p2, winner, tournament, pr_eligible=True,
             s1=2, s2=0):
    return Set.objects.create(
        id=sid, player1=p1, player2=p2,
        player1_score=s1, player2_score=s2,
        winner_id=winner.id, tournament=tournament,
        played=True, pr_eligible=pr_eligible, location="Pool",
    )


class ParseIntParamTests(SimpleTestCase):
    """Used by every analytics view to read query params — bad parsing here
    silently mis-filters whole pages."""

    def setUp(self):
        self.rf = RequestFactory()

    def _param(self, qs, name, default=None):
        return _parse_int_param(self.rf.get(f"/?{qs}"), name, default)

    def test_valid_int(self):
        self.assertEqual(self._param("year=2024", "year"), 2024)

    def test_missing_returns_default(self):
        self.assertEqual(self._param("x=1", "year", default=7), 7)
        self.assertIsNone(self._param("x=1", "year"))

    def test_blank_and_all_return_default(self):
        self.assertEqual(self._param("year=", "year", default=9), 9)
        self.assertEqual(self._param("year=all", "year", default=9), 9)

    def test_non_numeric_returns_default(self):
        self.assertEqual(self._param("year=abc", "year", default=3), 3)

    def test_negative_int_parsed(self):
        self.assertEqual(self._param("season=-5", "season"), -5)


class PlayerDetailCalculationsTests(TestCase):

    def setUp(self):
        self.p = Player.objects.create(name="Main")
        self.o1 = Player.objects.create(name="Opp1")
        self.o2 = Player.objects.create(name="Opp2")
        self.t1 = make_tournament(1, "Tourney 1")
        self.t2 = make_tournament(2, "Tourney 2")

    def test_basic_record_and_rates(self):
        sets = [
            make_set(1, self.p, self.o1, self.p, self.t1),   # W
            make_set(2, self.p, self.o2, self.o2, self.t1),  # L
            make_set(3, self.o1, self.p, self.p, self.t2),   # W
        ]
        calc = player_detail_calculations(self.p, sets)
        self.assertEqual(calc['wins'], 2)
        self.assertEqual(calc['losses'], 1)
        self.assertEqual(calc['set_count'], 3)
        self.assertEqual(calc['win_rate'], int(2 / 3 * 100))
        self.assertEqual(calc['loss_rate'], 100 - int(2 / 3 * 100))
        self.assertEqual(calc['tournament_count'], 2)
        self.assertEqual(calc['recent_form'], ['W', 'L', 'W'])

    def test_zero_sets_no_division_error(self):
        calc = player_detail_calculations(self.p, [])
        self.assertEqual(calc['set_count'], 0)
        self.assertEqual(calc['wins'], 0)
        self.assertEqual(calc['losses'], 0)
        self.assertEqual(calc['win_rate'], 0)
        self.assertEqual(calc['recent_form'], [])

    def test_recent_form_capped_at_five(self):
        sets = [make_set(10 + i, self.p, self.o1, self.p, self.t1)
                for i in range(8)]
        calc = player_detail_calculations(self.p, sets)
        self.assertEqual(len(calc['recent_form']), 5)


class HeadToHeadTests(TestCase):

    def setUp(self):
        self.p = Player.objects.create(name="Main")
        self.a = Player.objects.create(name="Alpha", pr_notable=True)
        self.b = Player.objects.create(name="Bravo", pr_notable=False)
        self.t = make_tournament(1)

    def test_records_filtering_and_sort(self):
        sets = [
            make_set(1, self.p, self.a, self.p, self.t),                 # vs A: W
            make_set(2, self.a, self.p, self.a, self.t),                 # vs A: L
            make_set(3, self.p, self.b, self.b, self.t),                 # vs B: L
            make_set(4, self.p, self.a, self.p, self.t,
                     pr_eligible=False),                                  # excluded
        ]
        results = get_head_to_head_results(self.p, sets)
        by_id = {r['opponent'].id: r for r in results}

        self.assertEqual(by_id[self.a.id]['wins'], 1)
        self.assertEqual(by_id[self.a.id]['losses'], 1)
        self.assertEqual(by_id[self.a.id]['count'], 2)
        self.assertEqual(by_id[self.a.id]['win_rate'], 50)
        self.assertTrue(by_id[self.a.id]['pr_notable'])

        self.assertEqual(by_id[self.b.id]['count'], 1)
        self.assertEqual(by_id[self.b.id]['losses'], 1)

        # Sorted by set count desc → A (2) before B (1)
        self.assertEqual(results[0]['opponent'].id, self.a.id)
        # The player themselves is never an opponent row
        self.assertNotIn(self.p.id, by_id)


class DataVersionCacheTests(TestCase):
    """The caching freshness guarantee: a new tournament/set MUST change the
    data-version token so cached pages can't serve stale data."""

    def setUp(self):
        cache.clear()
        self.p1 = Player.objects.create(name="P1")
        self.p2 = Player.objects.create(name="P2")
        self.t = make_tournament(1)

    def tearDown(self):
        cache.clear()

    def test_token_is_string_and_changes_on_new_set(self):
        v1 = _data_version()
        self.assertIsInstance(v1, str)
        make_set(1, self.p1, self.p2, self.p1, self.t)
        self.assertNotEqual(v1, _data_version(),
                            "data version must change when a Set is added")

    def test_token_changes_on_eligibility_change(self):
        v1 = _data_version()
        Player.objects.filter(id=self.p1.id).update(pr_eligible=True)
        self.assertNotEqual(v1, _data_version())

    def test_cached_partial_serves_then_invalidates(self):
        calls = {'n': 0}

        @cached_partial(timeout=900)
        def view(request):
            calls['n'] += 1
            return HttpResponse(f"hit {calls['n']}")

        rf = RequestFactory()
        r1 = view(rf.get('/x/'))
        r2 = view(rf.get('/x/'))
        self.assertEqual(r1.content, r2.content)
        self.assertEqual(calls['n'], 1, "second identical request must be cached")

        # New data → key changes → view recomputes
        make_set(99, self.p1, self.p2, self.p1, self.t)
        r3 = view(rf.get('/x/'))
        self.assertEqual(calls['n'], 2,
                         "cache must invalidate after data changes")

    def test_cached_partial_skips_non_get(self):
        calls = {'n': 0}

        @cached_partial(timeout=900)
        def view(request):
            calls['n'] += 1
            return HttpResponse("ok")

        rf = RequestFactory()
        view(rf.post('/x/'))
        view(rf.post('/x/'))
        self.assertEqual(calls['n'], 2, "POST must never be cached")


class SeasonResultMutationTests(TestCase):
    """Phase 2: inline rank edit + remove must persist, re-sort, and be
    locked to superusers."""

    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser('admin', 'a@x.com', 'pw')
        self.season = PRSeason.objects.create(name='S1')
        self.p1 = Player.objects.create(name='Aaa')
        self.p2 = Player.objects.create(name='Bbb')
        self.r1 = PRSeasonResult.objects.create(
            pr_season=self.season, player=self.p1, rank='10')
        self.r2 = PRSeasonResult.objects.create(
            pr_season=self.season, player=self.p2, rank='2')

    def test_update_persists_rank(self):
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse('update_pr_result', args=[self.r1.id]), {'rank': '1'})
        self.assertEqual(resp.status_code, 200)
        self.r1.refresh_from_db()
        self.assertEqual(self.r1.rank, '1')

    def test_blank_rank_is_ignored(self):
        self.client.force_login(self.admin)
        self.client.post(
            reverse('update_pr_result', args=[self.r1.id]), {'rank': '  '})
        self.r1.refresh_from_db()
        self.assertEqual(self.r1.rank, '10')  # unchanged

    def test_remove_deletes_only_target(self):
        self.client.force_login(self.admin)
        resp = self.client.post(reverse('remove_pr_result', args=[self.r1.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(PRSeasonResult.objects.filter(id=self.r1.id).exists())
        self.assertTrue(PRSeasonResult.objects.filter(id=self.r2.id).exists())

    def test_mutations_require_superuser(self):
        # not logged in → redirected, no change
        resp = self.client.post(
            reverse('update_pr_result', args=[self.r1.id]), {'rank': '1'})
        self.assertEqual(resp.status_code, 302)
        self.r1.refresh_from_db()
        self.assertEqual(self.r1.rank, '10')

        User = get_user_model()
        plain = User.objects.create_user('plain', 'p@x.com', 'pw')
        self.client.force_login(plain)
        resp = self.client.post(reverse('remove_pr_result', args=[self.r1.id]))
        self.assertEqual(resp.status_code, 403)   # logged in but not a superuser
        self.assertTrue(PRSeasonResult.objects.filter(id=self.r1.id).exists())


import csv as _csv
import os as _os
import tempfile as _tempfile
from io import StringIO as _StringIO
from unittest import mock as _mock
from django.core.management import call_command as _call_command


def _write_geo_csv(rows):
    fd, path = _tempfile.mkstemp(suffix='.csv')
    _os.close(fd)
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = _csv.DictWriter(f, fieldnames=[
            'id', 'name', 'city', 'state', 'lat', 'lng',
            'venue_name', 'venue_address', 'postal_code'])
        w.writeheader()
        for r in rows:
            w.writerow(r)
    return path


class ImportGeocodesTests(TestCase):
    """The import must only ever touch location columns, matched by id, so it
    is safe to run against a database whose other data has moved on."""

    def _run(self, rows, *args):
        path = _write_geo_csv(rows)
        self.addCleanup(_os.remove, path)
        out = _StringIO()
        _call_command('import_geocodes', path, *args, stdout=out)
        return out.getvalue()

    def _row(self, tid, **kw):
        base = dict(id=tid, name='CSV NAME', city='CSV City', state='ZZ',
                    lat=42.1, lng=-83.7, venue_name='Venue',
                    venue_address='1 Main St', postal_code='48104')
        base.update(kw)
        return base

    def test_only_location_columns_change(self):
        Tournament.objects.create(id=1, name='Keep Me', city='Ann Arbor', state='MI')
        Tournament.objects.create(id=2, name='Blank City')
        self._run([self._row(1), self._row(2)])
        t1, t2 = Tournament.objects.get(id=1), Tournament.objects.get(id=2)
        self.assertEqual((t1.lat, t1.lng, t1.venue_name), (42.1, -83.7, 'Venue'))
        self.assertEqual((t1.name, t1.city, t1.state), ('Keep Me', 'Ann Arbor', 'MI'))
        # blank city/state are filled, but names are never touched
        self.assertEqual((t2.city, t2.state, t2.name), ('CSV City', 'ZZ', 'Blank City'))

    def test_existing_coordinates_kept_unless_forced(self):
        Tournament.objects.create(id=3, name='T', lat=1.0, lng=2.0)
        self._run([self._row(3, lat=9.0, lng=9.0)])
        t = Tournament.objects.get(id=3)
        self.assertEqual((t.lat, t.lng), (1.0, 2.0))
        self._run([self._row(3, lat=9.0, lng=9.0)], '--force')
        t.refresh_from_db()
        self.assertEqual((t.lat, t.lng), (9.0, 9.0))

    def test_unknown_ids_and_bad_rows_are_skipped(self):
        Tournament.objects.create(id=4, name='T')
        out = self._run([self._row(999), self._row(4, lat='abc')])
        self.assertIn('id not in this database: 1', out)
        self.assertIn('bad CSV rows: 1', out)
        self.assertIsNone(Tournament.objects.get(id=4).lat)

    def test_dry_run_writes_nothing(self):
        Tournament.objects.create(id=6, name='T')
        out = self._run([self._row(6)], '--dry-run')
        self.assertIn('Would update 1', out)
        self.assertIsNone(Tournament.objects.get(id=6).lat)


class PullStartggLocationsSafetyTests(TestCase):
    """Production city/state may be hand-corrected: the Start.gg pull must not
    overwrite them unless explicitly asked."""

    PAYLOAD = {'data': {'event': {'tournament': {
        'lat': 42.0, 'lng': -83.0, 'venueName': 'V', 'venueAddress': 'A',
        'postalCode': '48000', 'addrState': 'OH', 'city': 'Start.gg City'}}}}

    def _run(self, *args):
        resp = _mock.Mock(status_code=200)
        resp.json.return_value = self.PAYLOAD
        base = 'main.management.commands.pull_startgg_locations'
        with _mock.patch.dict(_os.environ, {'SMASHGG_TOKEN': 'x'}), \
                _mock.patch('environ.Env.read_env'), \
                _mock.patch(base + '.requests.post', return_value=resp), \
                _mock.patch(base + '.time.sleep'):
            _call_command('pull_startgg_locations', *args, stdout=_StringIO())

    def test_city_state_not_overwritten_by_default(self):
        Tournament.objects.create(id=5, name='T', city='Hand Edited', state='MI')
        self._run()
        t = Tournament.objects.get(id=5)
        self.assertEqual((t.city, t.state), ('Hand Edited', 'MI'))
        self.assertEqual((t.lat, t.lng, t.venue_name), (42.0, -83.0, 'V'))

    def test_overwrite_text_flag_replaces_them(self):
        Tournament.objects.create(id=5, name='T', city='Hand Edited', state='MI')
        self._run('--overwrite-text')
        t = Tournament.objects.get(id=5)
        self.assertEqual((t.city, t.state), ('Start.gg City', 'OH'))


class SeasonAdminGatingTests(TestCase):
    """Admin-only season tools must send logged-out users to the login page
    (allauth's /accounts/login/) and refuse non-superusers."""

    def test_anonymous_redirected_to_login(self):
        resp = self.client.get('/seasons/')
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp['Location'].startswith('/accounts/login/'))
        self.assertIn('next=/seasons/', resp['Location'])

    def test_non_superuser_forbidden_superuser_allowed(self):
        User = get_user_model()
        plain = User.objects.create_user('plain2', 'p2@x.com', 'pw')
        self.client.force_login(plain)
        self.assertEqual(self.client.get('/seasons/').status_code, 403)
        admin = User.objects.create_superuser('admin2', 'a2@x.com', 'pw')
        self.client.force_login(admin)
        self.assertEqual(self.client.get('/seasons/').status_code, 200)


import datetime as _dt


class SyncMiTournamentsTests(TestCase):
    """The daily cron job crashed every run with "'datetime.date' object has
    no attribute 'timestamp'" (Tournament.date is a DateField). These lock in
    the default-date path plus the new --dry-run."""

    BASE = 'main.management.commands.sync_mi_tournaments'

    def _api(self, nodes):
        resp = _mock.Mock(status_code=200)
        resp.json.return_value = {'data': {'tournaments': {
            'pageInfo': {'totalPages': 1}, 'nodes': nodes}}}
        return resp

    def _node(self, event_id=777):
        return {
            'id': 1, 'name': 'Test Cup', 'slug': 'tournament/test-cup',
            'startAt': 1700000000, 'isOnline': False,
            'events': [{'id': event_id, 'name': 'Melee Singles',
                        'slug': 'tournament/test-cup/event/melee-singles',
                        'type': 1, 'numEntrants': 20, 'videogame': {'id': 1}}],
        }

    def _run(self, nodes, *args):
        out = _StringIO()
        enter = _mock.Mock()
        with _mock.patch.dict(_os.environ, {'SMASHGG_TOKEN': 'x'}), \
                _mock.patch('environ.Env.read_env'), \
                _mock.patch(self.BASE + '.requests.post', return_value=self._api(nodes)), \
                _mock.patch(self.BASE + '.time.sleep'), \
                _mock.patch(self.BASE + '.enter_tournament', enter):
            _call_command('sync_mi_tournaments', *args, stdout=out)
        return out.getvalue(), enter

    def test_default_after_date_uses_latest_tournament_without_crashing(self):
        Tournament.objects.create(id=1, name='Old', date=_dt.date(2026, 6, 29))
        out, _ = self._run([])
        self.assertIn('Using date from latest DB tournament: 2026-06-28', out)
        self.assertIn('Sync complete', out)

    def test_undated_tournaments_are_ignored_for_the_default_date(self):
        Tournament.objects.create(id=1, name='Undated')            # date NULL
        Tournament.objects.create(id=2, name='Dated', date=_dt.date(2026, 6, 29))
        out, _ = self._run([])
        self.assertIn('2026-06-28', out)

    def test_new_tournament_is_ingested_and_existing_one_skipped(self):
        Tournament.objects.create(id=1, name='Old', date=_dt.date(2026, 6, 29))
        out, enter = self._run([self._node(777)])
        enter.assert_called_once()
        self.assertEqual(enter.call_args[0][0],
                         'https://start.gg/tournament/test-cup/event/melee-singles')
        Tournament.objects.create(id=777, name='Test Cup', date=_dt.date(2026, 7, 1))
        out2, enter2 = self._run([self._node(777)])
        enter2.assert_not_called()
        self.assertIn('Already in database', out2)

    def test_dry_run_imports_nothing(self):
        Tournament.objects.create(id=1, name='Old', date=_dt.date(2026, 6, 29))
        out, enter = self._run([self._node(777)], '--dry-run')
        enter.assert_not_called()
        self.assertIn('[DRY RUN] Would ingest', out)
        self.assertIn('Dry run complete: 1 tournaments would be added', out)


class PublicPrSeasonPageOrderTests(TestCase):
    """/pr_season/<id> is public and its results had no ordering at all. Rank
    is a text column, so it must sort 1, 2 ... 10, then HM, then IM."""

    def test_members_are_sorted_numerically_then_hm_then_im(self):
        _Region.objects.create(id=7, name='Michigan')
        season = PRSeason.objects.create(name='Order Test', region_code_id=7)
        for i, rank in enumerate(['IM', '10', 'HM', '2', '1', '11']):
            PRSeasonResult.objects.create(
                pr_season=season, player=Player.objects.create(name=f'P{i}'), rank=rank)
        resp = self.client.get(f'/pr_season/{season.pk}')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([m.rank for m in resp.context['pr_members']],
                         ['1', '2', '10', '11', 'HM', 'IM'])


from main.models import Region as _Region, Character as _Character
from main.views import (
    _season_page_context as _season_ctx,
    _sorted_season_results as _sorted_results,
    _clean_player_tag as _clean_tag,
)


class CleanPlayerTagTests(SimpleTestCase):
    def test_strips_imported_ssbm_rank_suffix(self):
        self.assertEqual(_clean_tag('Ossify (#20, SSBM Rank 2025)'), 'Ossify')
        self.assertEqual(_clean_tag('ckyulmiqnudaetr (#29, SSBM Rank 2024)'), 'ckyulmiqnudaetr')

    def test_leaves_normal_and_odd_names_alone(self):
        self.assertEqual(_clean_tag('Negat!ve'), 'Negat!ve')
        self.assertEqual(_clean_tag('mACOMBFALCO13 (bozo jr)'), 'mACOMBFALCO13 (bozo jr)')
        self.assertEqual(_clean_tag(None), '')


class SeasonPageContextTests(TestCase):
    """Movement vs the previous season, season records, grouping, and the
    season picker for the public PR season page."""

    def setUp(self):
        _Region.objects.create(id=7, name='Michigan')
        self.prev = PRSeason.objects.create(
            name='Prev', start_date=_dt.date(2025, 1, 1), end_date=_dt.date(2025, 6, 30), region_code_id=7)
        self.cur = PRSeason.objects.create(
            name='Cur', start_date=_dt.date(2025, 7, 1), end_date=_dt.date(2025, 12, 31), region_code_id=7)
        fox = _Character.objects.create(name='Fox', icon_path='/static/fox.png')
        self.p = {n: Player.objects.create(name=n, main_char=fox if n == 'A' else None) for n in 'ABCDEF'}
        for player, rank in (('A', '1'), ('B', '2'), ('C', '3'), ('D', 'HM')):
            PRSeasonResult.objects.create(pr_season=self.prev, player=self.p[player], rank=rank)
        for player, rank in (('B', '1'), ('A', '2'), ('C', '3'), ('D', '4'), ('E', '5'), ('F', 'HM')):
            PRSeasonResult.objects.create(pr_season=self.cur, player=self.p[player], rank=rank)

    def _ctx(self):
        return _season_ctx(self.cur, _sorted_results(self.cur))

    def test_grouping_and_order(self):
        ctx = self._ctx()
        self.assertEqual([e['name'] for e in ctx['podium']], ['B', 'A', 'C'])
        self.assertEqual([e['name'] for e in ctx['ranked']], ['D', 'E'])
        self.assertEqual([e['name'] for e in ctx['honorable']], ['F'])
        self.assertEqual(ctx['inactive'], [])
        self.assertEqual(ctx['ranked_count'], 5)

    def test_movement_versus_previous_season(self):
        ctx = self._ctx()
        self.assertEqual(ctx['prev_season'], self.prev)
        b, a, c = ctx['podium']
        self.assertEqual((b['move']['kind'], b['move']['value']), ('up', 1))
        self.assertEqual((a['move']['kind'], a['move']['value']), ('down', 1))
        self.assertEqual(c['move']['kind'], 'same')
        d, e = ctx['ranked']
        self.assertEqual((d['move']['kind'], d['move']['label']), ('from', 'from HM'))
        self.assertEqual(e['move']['kind'], 'new')
        self.assertIsNone(ctx['honorable'][0]['move'])      # mentions never show movement

    def test_no_previous_season_means_no_movement(self):
        ctx = _season_ctx(self.prev, _sorted_results(self.prev))
        self.assertIsNone(ctx['prev_season'])
        self.assertTrue(all(e['move'] is None for e in ctx['podium']))

    def test_season_record_counts_only_eligible_sets_at_tagged_tournaments(self):
        t = Tournament.objects.create(id=1, name='T', date=_dt.date(2025, 8, 1), pr_season=self.cur)
        other = Tournament.objects.create(id=2, name='Other', date=_dt.date(2025, 2, 1), pr_season=self.prev)
        a, b = self.p['A'], self.p['B']
        make_set(1, b, a, b, t)                          # B beats A
        make_set(2, b, a, b, t)                          # B beats A
        make_set(3, a, b, a, t)                          # A beats B
        make_set(4, b, a, b, t, pr_eligible=False)       # not PR-eligible: ignored
        make_set(5, b, a, b, other)                      # different season: ignored
        ctx = self._ctx()
        by_name = {e['name']: e for e in ctx['podium']}
        self.assertEqual((by_name['B']['wins'], by_name['B']['losses'], by_name['B']['win_pct']), (2, 1, 67))
        self.assertEqual((by_name['A']['wins'], by_name['A']['losses']), (1, 2))
        self.assertEqual(by_name['B']['events'], 1)
        self.assertIsNone(by_name['C']['win_pct'])       # no sets: no record shown

    def test_character_icon_and_name_are_exposed(self):
        a = next(e for e in self._ctx()['podium'] if e['name'] == 'A')
        self.assertEqual((a['icon'], a['char']), ('/static/fox.png', 'Fox'))

    def test_picker_includes_current_season_even_when_it_has_no_results(self):
        empty = PRSeason.objects.create(
            name='Empty', start_date=_dt.date(2026, 1, 1), end_date=_dt.date(2026, 6, 30), region_code_id=7)
        ids = [s['id'] for s in _season_ctx(empty, [])['season_nav']]
        self.assertIn(empty.id, ids)
        self.assertIn(self.cur.id, ids)

    def test_page_renders_for_a_season_and_for_an_empty_one(self):
        self.assertEqual(self.client.get(f'/pr_season/{self.cur.pk}').status_code, 200)
        empty = PRSeason.objects.create(name='Empty', start_date=_dt.date(2026, 1, 1), end_date=_dt.date(2026, 6, 30), region_code_id=7)
        resp = self.client.get(f'/pr_season/{empty.pk}')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "haven't been published yet")


from types import SimpleNamespace as _NS
from main.views import _journey_pr_history, _json_for_script


class JsonForScriptTests(SimpleTestCase):
    def test_script_breakouts_are_escaped_but_still_valid_json(self):
        import json as _json
        out = _json_for_script({'name': '</script><b>&x'})
        self.assertNotIn('<', out)
        self.assertNotIn('>', out)
        self.assertNotIn('&', out)
        self.assertEqual(_json.loads(out)['name'], '</script><b>&x')


class AnalyticsScriptEscapingTests(TestCase):
    """Player and season names come from start.gg, so they must not be able to end a script tag."""
    EVIL = '</script><img src=x onerror=alert(1)>'

    def setUp(self):
        _Region.objects.create(id=7, name='Michigan')
        self.p1 = Player.objects.create(name=self.EVIL, region_code_id=7)
        self.p2 = Player.objects.create(name='Opp', region_code_id=7)
        t = Tournament.objects.create(id=901, name='T', date=_dt.date(2025, 4, 1), region_code_id=7)
        Set.objects.create(id=9001, player1=self.p1, player2=self.p2, player1_score=2, player2_score=0,
                           winner_id=self.p1.id, tournament=t)
        for i, name in enumerate(('A', 'B')):
            season = PRSeason.objects.create(name=name, start_date=_dt.date(2024 + i, 1, 1),
                                             end_date=_dt.date(2024 + i, 6, 30), region_code_id=7)
            PRSeasonResult.objects.create(pr_season=season, player=self.p1, rank='1')

    def test_pr_tab_script_data_cannot_break_out(self):
        import json as _json
        import re as _re
        html = self.client.get('/analytics/tab/pr/?min_sets=1').content.decode()
        for block in ('win-rate-data', 'activity-data', 'pr-history-data'):
            body = _re.search(rf'<script id="{block}" type="application/json">(.*?)</script>', html, _re.S)[1]
            self.assertNotIn('<', body)
            self.assertIn(self.EVIL, str(_json.loads(body)))   # still the real name once parsed
        self.assertNotIn(self.EVIL, html)


class JourneyDataViewTests(TestCase):
    """Year filter, year list, PR tracker and tournament placements for the
    journey data partial."""

    def setUp(self):
        _Region.objects.create(id=7, name='Michigan')
        self.me = Player.objects.create(name='Me (#7, SSBM Rank 2025)')
        self.opp = Player.objects.create(name='Opp')
        self.t = {}
        for tid, date in ((1, _dt.date(2024, 3, 1)), (2, _dt.date(2025, 4, 1)), (3, _dt.date(2025, 9, 1))):
            self.t[tid] = Tournament.objects.create(
                id=tid, name=f'T{tid}', date=date, lat=42.0 + tid, lng=-83.0, online=False)
            make_set(tid, self.me, self.opp, self.me, self.t[tid])
        # a tournament without coordinates must never appear on the map
        no_coords = Tournament.objects.create(id=9, name='NoCoords', date=_dt.date(2025, 5, 1))
        make_set(9, self.me, self.opp, self.me, no_coords)

    def _get(self, qs=''):
        results = [_NS(tournament_id=1, placement=3), _NS(tournament_id=3, placement=1)]
        with _mock.patch('main.views.TournamentResults') as tr:
            tr.objects.filter.return_value = results
            return self.client.get(f'/journey/data/?player={self.me.id}{qs}')

    def test_all_time_and_year_list(self):
        resp = self._get()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['journey_count'], 3)
        self.assertEqual(resp.context['years'], [{'year': 2024, 'count': 1}, {'year': 2025, 'count': 2}])
        self.assertIsNone(resp.context['selected_year'])
        self.assertEqual(resp.context['total_journey_count'], 3)

    def test_year_filter_narrows_the_journey_but_not_the_year_list(self):
        import json as _json
        resp = self._get('&year=2025')
        self.assertEqual(resp.context['selected_year'], 2025)
        self.assertEqual(resp.context['journey_count'], 2)
        self.assertEqual(resp.context['total_journey_count'], 3)
        self.assertEqual(len(resp.context['years']), 2)           # selector still shows every year
        payload = _json.loads(resp.context['journey_data'])
        self.assertEqual([d['name'] for d in payload], ['T2', 'T3'])
        self.assertTrue(all(d['date'].startswith('2025') for d in payload))

    def test_unknown_year_falls_back_to_all_time(self):
        resp = self._get('&year=1999')
        self.assertIsNone(resp.context['selected_year'])
        self.assertEqual(resp.context['journey_count'], 3)

    def test_placement_is_in_the_payload_for_the_wins_card(self):
        import json as _json
        payload = _json.loads(self._get().context['journey_data'])
        self.assertEqual({d['name']: d['placement'] for d in payload}, {'T1': 3, 'T2': None, 'T3': 1})

    def test_display_name_drops_the_imported_annotation(self):
        self.assertEqual(self._get().context['player_display_name'], 'Me')

    def test_renders_year_pills_and_no_pr_card_without_pr_history(self):
        resp = self._get('&year=2025')
        self.assertContains(resp, 'jy-btn')
        self.assertContains(resp, 'id="card-twins"')
        self.assertNotContains(resp, 'id="card-pr"')

    def test_renders_compact_pr_card_when_the_player_has_pr_history(self):
        season = PRSeason.objects.create(
            name='2025 Summer Power Rankings', start_date=_dt.date(2025, 4, 1),
            end_date=_dt.date(2025, 9, 30), region_code_id=7)
        PRSeasonResult.objects.create(pr_season=season, player=self.me, rank='2')
        resp = self._get()
        self.assertContains(resp, 'id="card-pr"')           # compact card, hidden until a PR season finishes
        self.assertContains(resp, '2025 Summer')                  # season name (" Power Rankings" trimmed) is in the PR data
        self.assertEqual(resp.context['pr_summary']['best']['label'], '#2')


class JourneyPrHistoryTests(TestCase):
    def setUp(self):
        _Region.objects.create(id=7, name='Michigan')
        self.p = Player.objects.create(name='P')
        self.seasons = [
            PRSeason.objects.create(name=n, start_date=s, end_date=e, region_code_id=7)
            for n, s, e in (('S1 Power Rankings', _dt.date(2023, 1, 1), _dt.date(2023, 6, 30)),
                            ('S2', _dt.date(2023, 7, 1), _dt.date(2023, 12, 31)),
                            ('S3', _dt.date(2024, 1, 1), _dt.date(2024, 6, 30)),
                            ('S4', _dt.date(2024, 7, 1), _dt.date(2024, 12, 31)))]

    def _rank(self, season, rank):
        PRSeasonResult.objects.create(pr_season=season, player=self.p, rank=rank)

    def test_no_history(self):
        self.assertEqual(_journey_pr_history(self.p), ([], None))

    def test_ordered_oldest_first_with_labels_and_tiers(self):
        self._rank(self.seasons[2], 'HM')
        self._rank(self.seasons[0], '1')
        self._rank(self.seasons[1], '5')
        seasons, _ = _journey_pr_history(self.p)
        self.assertEqual([s['short'] for s in seasons], ['S1', 'S2', 'S3'])
        self.assertEqual([s['label'] for s in seasons], ['#1', '#5', 'HM'])
        self.assertEqual([s['tier'] for s in seasons], ['gold', 'ranked', 'mention'])

    def test_best_latest_and_counts(self):
        self._rank(self.seasons[0], '4')
        self._rank(self.seasons[1], '2')
        self._rank(self.seasons[2], '2')
        self._rank(self.seasons[3], 'IM')
        _, summary = _journey_pr_history(self.p)
        self.assertEqual(summary['best']['short'], 'S3')          # tie on #2 -> the more recent season
        self.assertEqual(summary['latest']['label'], 'IM')
        self.assertEqual((summary['appearances'], summary['ranked_seasons'], summary['top3']), (4, 3, 2))
        self.assertEqual(summary['number_ones'], 0)

    def test_mention_only_player_has_no_best(self):
        self._rank(self.seasons[0], 'HM')
        _, summary = _journey_pr_history(self.p)
        self.assertIsNone(summary['best'])
        self.assertEqual(summary['ranked_seasons'], 0)

    def test_latest_is_current_only_for_the_newest_finished_michigan_season(self):
        self._rank(self.seasons[3], '3')
        self.assertTrue(_journey_pr_history(self.p)[1]['latest_is_current'])
        PRSeason.objects.create(name='S5', start_date=_dt.date(2025, 1, 1),
                                end_date=_dt.date(2025, 6, 30), region_code_id=7)
        self.assertFalse(_journey_pr_history(self.p)[1]['latest_is_current'])


class JourneyShellDeepLinkTests(TestCase):
    def test_deep_link_exposes_player_name_and_year(self):
        p = Player.objects.create(name='Link (#9, SSBM Rank 2024)')
        resp = self.client.get(f'/journey/?player={p.id}&year=2025')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['initial_player'], p.id)
        self.assertEqual(resp.context['initial_player_name'], 'Link')
        self.assertEqual(resp.context['initial_year'], 2025)
        self.assertContains(resp, f'loadJourney({p.id}, 2025)')

    def test_plain_page_and_unknown_player_do_not_autoload(self):
        self.assertNotIn('initial_player', self.client.get('/journey/').context)
        self.assertNotIn('initial_player', self.client.get('/journey/?player=999999').context)


import io as _io
import shutil as _shutil
import tempfile as _tempfile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings as _override


def _png_bytes(size=(40, 20), fmt='PNG'):
    from PIL import Image
    buf = _io.BytesIO()
    Image.new('RGB', size, (200, 30, 30)).save(buf, fmt)
    return buf.getvalue()


class SeasonGraphicTests(TestCase):
    """Per-season custom graphic: upload via the admin season form, hero on the
    public page, and a clean fallback to the normal hero when there is none."""

    def setUp(self):
        self._media = _tempfile.mkdtemp()
        self._ov = _override(MEDIA_ROOT=self._media)
        self._ov.enable()
        self.addCleanup(self._ov.disable)
        self.addCleanup(_shutil.rmtree, self._media, True)
        _Region.objects.create(id=7, name='Michigan')
        self.season = PRSeason.objects.create(
            name='2026 Dawn', start_date=_dt.date(2026, 1, 1), end_date=_dt.date(2026, 6, 29), region_code_id=7)

    def _form_data(self, **extra):
        data = {'name': '2026 Dawn', 'start_date': '2026-01-01', 'end_date': '2026-06-29', 'region_code': 7}
        data.update(extra)
        return data

    def _admin_post(self, upload):
        admin = get_user_model().objects.create_superuser('gadmin', 'g@x.com', 'pw')
        self.client.force_login(admin)
        return self.client.post(f'/seasons/manage/{self.season.pk}/edit/', self._form_data(graphic=upload))

    def test_page_without_graphic_uses_the_original_hero(self):
        resp = self.client.get(f'/pr_season/{self.season.pk}')
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.context['graphic'])
        self.assertNotContains(resp, 'pr-graphic-btn')
        self.assertNotContains(resp, 'og:image')
        self.assertNotContains(resp, 'id="pr-view-stats"')      # no toggle without a graphic
        self.assertContains(resp, 'class="pr-hero"')

    def test_page_with_graphic_shows_hero_and_share_preview(self):
        self.season.graphic.save('dawn.png', SimpleUploadedFile('dawn.png', _png_bytes((300, 200))))
        resp = self.client.get(f'/pr_season/{self.season.pk}')
        self.assertEqual((resp.context['graphic']['width'], resp.context['graphic']['height']), (300, 200))
        self.assertContains(resp, 'pr-graphic-btn')
        self.assertContains(resp, 'data-view="stats"')      # Graphic / Rankings toggle
        self.assertContains(resp, 'og:image')
        self.assertTrue(resp.context['graphic']['absolute_url'].startswith('http'))

    def test_missing_file_falls_back_instead_of_breaking_the_page(self):
        PRSeason.objects.filter(pk=self.season.pk).update(graphic='season_graphics/gone.png')
        resp = self.client.get(f'/pr_season/{self.season.pk}')
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.context['graphic'])
        self.assertNotContains(resp, 'pr-graphic-btn')

    def test_superuser_can_upload_any_aspect_ratio(self):
        tall = SimpleUploadedFile('tall.png', _png_bytes((100, 400)), content_type='image/png')
        self.assertEqual(self._admin_post(tall).status_code, 302)
        self.season.refresh_from_db()
        self.assertTrue(self.season.graphic.name.startswith('season_graphics/'))
        self.assertEqual((self.season.graphic.width, self.season.graphic.height), (100, 400))

    def test_webp_is_accepted(self):
        up = SimpleUploadedFile('w.webp', _png_bytes((50, 50), 'WEBP'), content_type='image/webp')
        self.assertEqual(self._admin_post(up).status_code, 302)
        self.season.refresh_from_db()
        self.assertTrue(self.season.graphic)

    def test_non_image_is_rejected(self):
        up = SimpleUploadedFile('x.png', b'not an image at all', content_type='image/png')
        resp = self._admin_post(up)
        self.assertEqual(resp.status_code, 200)               # form re-rendered with errors
        self.season.refresh_from_db()
        self.assertFalse(self.season.graphic)

    def test_oversize_image_is_rejected(self):
        with _mock.patch('main.forms.MAX_GRAPHIC_BYTES', 10):
            resp = self._admin_post(SimpleUploadedFile('big.png', _png_bytes((60, 60)), content_type='image/png'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'over 10 MB')
        self.season.refresh_from_db()
        self.assertFalse(self.season.graphic)

    def test_editing_other_fields_keeps_the_existing_graphic(self):
        self.season.graphic.save('keep.png', SimpleUploadedFile('keep.png', _png_bytes()))
        kept = self.season.graphic.name
        admin = get_user_model().objects.create_superuser('gadmin2', 'g2@x.com', 'pw')
        self.client.force_login(admin)
        resp = self.client.post(f'/seasons/manage/{self.season.pk}/edit/', self._form_data(name='Renamed'))
        self.assertEqual(resp.status_code, 302)
        self.season.refresh_from_db()
        self.assertEqual((self.season.name, self.season.graphic.name), ('Renamed', kept))


_MP4_BYTES = b'\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom' + b'\x00' * 64


class SeasonVideoTests(TestCase):
    """Seasons announced as a video: upload validation, the video player in
    the stage, and fallbacks."""

    def setUp(self):
        self._media = _tempfile.mkdtemp()
        self._ov = _override(MEDIA_ROOT=self._media)
        self._ov.enable()
        self.addCleanup(self._ov.disable)
        self.addCleanup(_shutil.rmtree, self._media, True)
        _Region.objects.create(id=7, name='Michigan')
        self.season = PRSeason.objects.create(
            name='2024 Summer', start_date=_dt.date(2024, 4, 14), end_date=_dt.date(2024, 10, 26), region_code_id=7)

    def _attach_video(self):
        self.season.graphic_video.save('s.mp4', SimpleUploadedFile('s.mp4', _MP4_BYTES))

    def _admin_post(self, video):
        admin = get_user_model().objects.create_superuser('vadmin', 'v@x.com', 'pw')
        self.client.force_login(admin)
        return self.client.post(f'/seasons/manage/{self.season.pk}/edit/', {
            'name': '2024 Summer', 'start_date': '2024-04-14', 'end_date': '2024-10-26',
            'region_code': 7, 'graphic_video': video})

    def test_video_only_season_shows_the_player_without_lightbox_or_preview_image(self):
        self._attach_video()
        resp = self.client.get(f'/pr_season/{self.season.pk}')
        self.assertTrue(resp.context['graphic']['video_url'])
        self.assertContains(resp, 'id="pr-video"')
        self.assertContains(resp, 'type="video/mp4"')
        self.assertContains(resp, '>Video</button>')
        self.assertNotContains(resp, 'id="pr-lightbox"')
        self.assertNotContains(resp, 'og:image')
        self.assertNotContains(resp, 'poster=')

    def test_video_with_image_uses_the_image_as_poster_and_share_preview(self):
        self._attach_video()
        self.season.graphic.save('p.png', SimpleUploadedFile('p.png', _png_bytes((80, 60))))
        resp = self.client.get(f'/pr_season/{self.season.pk}')
        self.assertContains(resp, 'poster=')
        self.assertContains(resp, 'og:image')

    def test_missing_video_file_falls_back_to_the_normal_page(self):
        PRSeason.objects.filter(pk=self.season.pk).update(graphic_video='season_videos/gone.mp4')
        resp = self.client.get(f'/pr_season/{self.season.pk}')
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.context['graphic'])
        self.assertNotContains(resp, 'id="pr-video"')

    def test_superuser_can_upload_an_mp4(self):
        up = SimpleUploadedFile('clip.mp4', _MP4_BYTES, content_type='video/mp4')
        self.assertEqual(self._admin_post(up).status_code, 302)
        self.season.refresh_from_db()
        self.assertTrue(self.season.graphic_video.name.startswith('season_videos/'))

    def test_webm_header_is_accepted(self):
        up = SimpleUploadedFile('clip.webm', b'\x1a\x45\xdf\xa3' + b'\x00' * 40, content_type='video/webm')
        self.assertEqual(self._admin_post(up).status_code, 302)

    def test_non_video_is_rejected(self):
        up = SimpleUploadedFile('clip.mp4', b'this is definitely not a video file', content_type='video/mp4')
        resp = self._admin_post(up)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'MP4 or WebM')
        self.season.refresh_from_db()
        self.assertFalse(self.season.graphic_video)

    def test_wrong_extension_is_rejected(self):
        up = SimpleUploadedFile('clip.exe', _MP4_BYTES, content_type='video/mp4')
        resp = self._admin_post(up)
        self.assertEqual(resp.status_code, 200)
        self.season.refresh_from_db()
        self.assertFalse(self.season.graphic_video)

    def test_oversize_video_is_rejected(self):
        with _mock.patch('main.forms.MAX_VIDEO_BYTES', 10):
            resp = self._admin_post(SimpleUploadedFile('clip.mp4', _MP4_BYTES, content_type='video/mp4'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'over 150 MB')


class AdminToolAccessTests(TestCase):
    """The tournament importer and duplicate merge change live data, so the
    server must refuse them. The menu only hiding their links is not enough."""

    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser('tooladmin', 't@x.com', 'pw')
        self.plain = User.objects.create_user('toolplain', 'tp@x.com', 'pw')
        self.main_player = Player.objects.create(id=9001, name='Main')
        self.duplicate = Player.objects.create(id=9002, name='Alt')

    def _assert_sent_to_login(self, resp):
        """Refused: anonymous users go to the login page, logged-in non-superusers get 403."""
        from django.conf import settings
        if resp.wsgi_request.user.is_authenticated:
            self.assertEqual(resp.status_code, 403)
            return
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp['Location'].startswith(settings.LOGIN_URL))

    def _post_import(self, **extra):
        return self.client.post(reverse('tournament_form'), {
            'tournament_url': 'https://www.start.gg/tournament/x/event/y',
            'is_pr_eligible': 'on',
            **extra,
        })

    def _post_merge(self):
        session = self.client.session
        session['main_account'] = str(self.main_player.id)
        session['duplicate_account'] = str(self.duplicate.id)
        session.save()
        return self.client.post(reverse('join_duplicate'), {
            'confirm_merge': 'on',
        })

    def test_forms_refuse_anonymous_and_non_superuser_gets(self):
        for name in ('tournament_form', 'join_duplicate'):
            with self.subTest(view=name, user='anonymous'):
                self._assert_sent_to_login(self.client.get(reverse(name)))
        self.client.force_login(self.plain)
        for name in ('tournament_form', 'join_duplicate'):
            with self.subTest(view=name, user='plain'):
                self._assert_sent_to_login(self.client.get(reverse(name)))

    def test_import_refused_without_superuser(self):
        with _mock.patch('main.views.enter_tournament') as sync_import, \
                _mock.patch('main.views.threading.Thread') as background:
            self._assert_sent_to_login(self._post_import())
            self._assert_sent_to_login(self._post_import(run_in_background='on'))
            self.client.force_login(self.plain)
            self._assert_sent_to_login(self._post_import())
            self._assert_sent_to_login(self._post_import(run_in_background='on'))
        sync_import.assert_not_called()
        background.assert_not_called()

    def test_merge_refused_without_superuser(self):
        with _mock.patch('main.views.merge_accounts') as merge:
            self._assert_sent_to_login(self._post_merge())
            self.client.force_login(self.plain)
            self._assert_sent_to_login(self._post_merge())
        merge.assert_not_called()
        self.assertTrue(Player.objects.filter(id=self.duplicate.id).exists())

    def test_superuser_can_use_both_tools(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('tournament_form')).status_code, 200)
        self.assertEqual(self.client.get(reverse('join_duplicate')).status_code, 200)
        with _mock.patch('main.views.enter_tournament',
                         return_value=HttpResponse('ok')) as sync_import:
            self.assertEqual(self._post_import().status_code, 200)
        sync_import.assert_called_once()
        with _mock.patch('main.views.merge_accounts') as merge:
            self.assertEqual(self._post_merge().status_code, 200)
        merge.assert_called_once_with(
            str(self.main_player.id), str(self.duplicate.id))


from django.contrib.auth import get_user_model as _get_user_model
from django.core.exceptions import ValidationError as _ValidationError
from django.template import Template, Context
from django.core.management.base import CommandError as _CommandError
from main.models import RankingListEntry, NATIONAL_REGION_CODE, MICHIGAN_REGION_CODE
from main.data_entry import michigan_season_for_date
from main.views import merge_accounts, _player_pr_standing
from main.templatetags.pr_badges import build_badge_map
from main.management.commands.import_pr_season import parse_wiki_rows, parse_wiki_period


WIKI_PAGE = """{{Infobox Ranking
|period         = December 16th, 2024 - December 14th, 2025
|region         = Global
}}
{{PowerRankingsRow| 1|Zain                | 1|{{Head|Marth|g=SSBM|s=20px}}|USA|score=100}}
{{PowerRankingsRow| 2|Ossify              | 7|{{Head|Fox|g=SSBM|s=20px}}|USA|score=99.21}}
{{PowerRankingsRow|3|Blue             |66| {{head|Fox|g=SSBM|s=20px}}|USA|location=Indiana|score=&mdash;}}
{{PowerRankingsRow|4|Twin|5|{{Head|Fox}}|USA|score=50}}
{{PowerRankingsRow|5|[[Smasher:Fresh|Fresh]]|-|{{Head|Fox}}|USA|score=49}}
"""


class WikiParsingTests(SimpleTestCase):
    def test_reads_rank_tag_previous_and_score(self):
        rows = parse_wiki_rows(WIKI_PAGE)
        self.assertEqual([r['tag'] for r in rows], ['Zain', 'Ossify', 'Blue', 'Twin', 'Fresh'])
        self.assertEqual(rows[1]['rank'], '2')
        self.assertEqual(rows[1]['previous_rank'], '7')
        self.assertEqual(rows[1]['score'], 99.21)

    def test_non_numeric_score_is_empty_and_raw_row_is_kept(self):
        row = parse_wiki_rows(WIKI_PAGE)[2]
        self.assertIsNone(row['score'])
        self.assertIn('location=Indiana', row['raw_row'])

    def test_period(self):
        self.assertEqual(parse_wiki_period(WIKI_PAGE),
                         (_dt.date(2024, 12, 16), _dt.date(2025, 12, 14)))


class ImportPrSeasonTests(TestCase):
    def setUp(self):
        _Region.objects.create(id=NATIONAL_REGION_CODE, name='National')
        _Region.objects.create(id=MICHIGAN_REGION_CODE, name='Michigan')
        self.zain = Player.objects.create(name='Zain (#1, SSBMRank 2025)')
        self.zain_alt = Player.objects.create(name='Zain')
        self.ossify = Player.objects.create(name='Ossify (#2, SSBM Rank 2025)')
        self.twin_a = Player.objects.create(name='Twin')
        self.twin_b = Player.objects.create(name='Twin')

    def run_import(self, *extra, name='SSBMRank 2025', region='National', page=WIKI_PAGE):
        out = _StringIO()
        with _mock.patch('main.management.commands.import_pr_season.fetch_wikitext', return_value=page):
            _call_command('import_pr_season', '--region', region, '--name', name,
                          '--wiki-page', 'SSBMRank_2025', *extra, stdout=out)
        return out.getvalue()

    def overrides_file(self, text):
        handle = _tempfile.NamedTemporaryFile('w', suffix='.csv', delete=False, encoding='utf-8')
        handle.write(text)
        handle.close()
        self.addCleanup(_os.unlink, handle.name)
        return handle.name

    def test_dry_run_writes_nothing_and_reports_problems(self):
        output = self.run_import('--dry-run')
        self.assertFalse(PRSeason.objects.filter(name='SSBMRank 2025').exists())
        self.assertFalse(RankingListEntry.objects.exists())
        self.assertIn('Ambiguous', output)
        self.assertIn('Not found', output)

    def test_every_row_is_stored_but_only_matches_get_results(self):
        self.run_import()
        season = PRSeason.objects.get(name='SSBMRank 2025')
        self.assertEqual(season.region_code_id, NATIONAL_REGION_CODE)
        self.assertFalse(season.is_active)
        self.assertEqual(season.start_date, _dt.date(2024, 12, 16))
        self.assertEqual(RankingListEntry.objects.filter(pr_season=season).count(), 5)
        self.assertEqual(
            set(PRSeasonResult.objects.filter(pr_season=season).values_list('player_id', 'rank')),
            {(self.zain.id, '1'), (self.ossify.id, '2')})
        self.assertIsNone(RankingListEntry.objects.get(source_tag='Blue').player_id)
        self.assertIsNone(RankingListEntry.objects.get(source_tag='Twin').player_id)

    def test_duplicate_accounts_resolve_to_the_annotated_one(self):
        self.run_import()
        self.assertEqual(RankingListEntry.objects.get(source_tag='Zain').player_id, self.zain.id)

    def test_rerun_is_idempotent(self):
        self.run_import()
        self.run_import()
        self.assertEqual(RankingListEntry.objects.count(), 5)
        self.assertEqual(PRSeasonResult.objects.count(), 2)
        self.assertEqual(PRSeason.objects.filter(name='SSBMRank 2025').count(), 1)

    def test_override_settles_ambiguous_tag_on_rerun(self):
        self.run_import()
        path = self.overrides_file(f'tag,player_id\nTwin,{self.twin_b.id}\n')
        self.run_import('--overrides', path)
        self.assertEqual(RankingListEntry.objects.get(source_tag='Twin').player_id, self.twin_b.id)
        self.assertTrue(PRSeasonResult.objects.filter(player=self.twin_b, rank='4').exists())

    def test_override_for_unknown_player_is_refused(self):
        path = self.overrides_file('tag,player_id\nTwin,999999\n')
        with self.assertRaises(_CommandError):
            self.run_import('--overrides', path)

    def test_existing_result_is_never_overwritten(self):
        self.run_import()
        PRSeasonResult.objects.filter(player=self.ossify).update(rank='9')
        self.assertIn('Left as is', self.run_import())
        self.assertEqual(PRSeasonResult.objects.get(player=self.ossify).rank, '9')

    def test_regionless_season_is_reused_and_dates_kept_unless_asked(self):
        season = PRSeason.objects.create(name='SSBMRank 2025', start_date=_dt.date(2023, 8, 8),
                                         end_date=_dt.date(2023, 8, 8))
        self.run_import()
        season.refresh_from_db()
        self.assertEqual(season.region_code_id, NATIONAL_REGION_CODE)
        self.assertEqual(season.start_date, _dt.date(2023, 8, 8))
        self.run_import('--update-dates')
        season.refresh_from_db()
        self.assertEqual(season.end_date, _dt.date(2025, 12, 14))

    def test_season_in_another_region_is_refused(self):
        PRSeason.objects.create(name='SSBMRank 2025', region_code_id=MICHIGAN_REGION_CODE)
        with self.assertRaises(_CommandError):
            self.run_import()

    def test_csv_source_works_for_a_regional_season(self):
        _Region.objects.create(id=50, name='Indiana')
        path = self.overrides_file('rank,tag,score\n1,Ossify,10\nHM,Nobody,\n')
        _call_command('import_pr_season', '--region', 'Indiana', '--name', 'Indiana Spring',
                      '--csv', path, '--start', '2025-01-01', '--end', '2025-04-30', stdout=_StringIO())
        season = PRSeason.objects.get(name='Indiana Spring')
        self.assertEqual(season.region_code_id, 50)
        self.assertEqual(RankingListEntry.objects.filter(pr_season=season).count(), 2)
        self.assertEqual(PRSeasonResult.objects.get(pr_season=season).player_id, self.ossify.id)


class NationalSeasonIsolationTests(TestCase):
    """National lists live in pr_season but must not affect anything Michigan."""

    def setUp(self):
        _Region.objects.create(id=MICHIGAN_REGION_CODE, name='Michigan')
        _Region.objects.create(id=NATIONAL_REGION_CODE, name='National')
        self.mi = PRSeason.objects.create(
            name='2025 MI', region_code_id=MICHIGAN_REGION_CODE,
            start_date=_dt.date(2025, 1, 1), end_date=_dt.date(2025, 6, 30))
        self.national = PRSeason.objects.create(
            name='SSBMRank 2025', region_code_id=NATIONAL_REGION_CODE,
            start_date=_dt.date(2024, 12, 16), end_date=_dt.date(2025, 12, 14))
        self.summer = PRSeason.objects.create(
            name='SSBMRank Summer 2026', region_code_id=NATIONAL_REGION_CODE,
            start_date=_dt.date(2025, 12, 15), end_date=_dt.date(2026, 7, 12))
        self.player = Player.objects.create(name='Ossify (#20, SSBM Rank 2025)')
        self.other = Player.objects.create(name='Rival')
        PRSeasonResult.objects.create(pr_season=self.mi, player=self.player, rank='5')
        PRSeasonResult.objects.create(pr_season=self.national, player=self.player, rank='20')
        PRSeasonResult.objects.create(pr_season=self.summer, player=self.player, rank='11')

    def test_new_tournaments_only_land_in_michigan_seasons(self):
        self.assertEqual(michigan_season_for_date(_dt.date(2025, 3, 1)), self.mi)
        self.assertIsNone(michigan_season_for_date(_dt.date(2025, 10, 1)))

    def test_public_page_404s_for_national(self):
        self.assertEqual(self.client.get(f'/pr_season/{self.national.pk}').status_code, 404)
        self.assertEqual(self.client.get(f'/pr_season/{self.mi.pk}').status_code, 200)

    def test_season_management_list_leaves_national_out(self):
        admin = _get_user_model().objects.create_superuser('boss', password='x')
        self.client.force_login(admin)
        PRSeason.objects.create(name='Indiana', region_code_id=None)
        for view, expected in (('mi', {'2025 MI'}), ('other', {'Indiana'})):
            resp = self.client.get(reverse('pr_season_list'), {'view': view})
            self.assertEqual({s.name for s in resp.context['seasons']}, expected)

    def test_player_pr_history_is_michigan_only(self):
        seasons, summary = _journey_pr_history(self.player)
        self.assertEqual([s['name'] for s in seasons], ['2025 MI'])
        self.assertEqual(summary['appearances'], 1)

    def test_analytics_h2h_ranks_are_michigan_only(self):
        resp = self.client.get(reverse('analytics_h2h'), {'p1': self.player.id, 'p2': self.other.id})
        self.assertEqual(resp.context['p1_stats']['current_pr'].rank, '5')
        self.assertEqual(resp.context['p1_stats']['best_rank'], 5)

    def test_national_season_cannot_be_active(self):
        self.national.is_active = True
        with self.assertRaises(_ValidationError):
            self.national.full_clean()

    def test_one_badge_prefers_the_year_end_national_placement(self):
        badge = build_badge_map()[self.player.id]
        self.assertEqual(badge['text'], '#20 SSBMRank 2025')
        self.assertTrue(badge['current'])

    def test_older_placement_is_marked_not_current(self):
        newer = PRSeason.objects.create(
            name='2026 MI', region_code_id=MICHIGAN_REGION_CODE, start_date=_dt.date(2026, 1, 1))
        PRSeasonResult.objects.create(pr_season=newer, player=self.other, rank='HM')
        PRSeasonResult.objects.create(pr_season=self.mi, player=Player.objects.create(name='Old', id=900), rank='3')
        badges = build_badge_map()
        self.assertFalse(badges[900]['current'])
        self.assertEqual(badges[900]['text'], 'MI #3')
        self.assertEqual(badges[self.other.id]['text'], 'MI HM')
        self.assertTrue(badges[self.other.id]['current'])

    def test_other_regions_do_not_get_badges(self):
        indiana = PRSeason.objects.create(name='Indiana', region_code_id=None)
        PRSeasonResult.objects.create(pr_season=indiana, player=self.other, rank='1')
        self.assertNotIn(self.other.id, build_badge_map())

    def test_badge_lookup_runs_once_per_request(self):
        request = _NS()
        template = Template('{% load pr_badges %}{% pr_badges a %}{% pr_badges a %}{% pr_badges b %}')
        with self.assertNumQueries(1):
            html = template.render(Context({'request': request, 'a': self.player, 'b': self.other}))
        self.assertEqual(html.count('#20 SSBMRank 2025'), 2)

    def test_badges_replace_typed_rank_on_the_h2h_list(self):
        tournament = Tournament.objects.create(id=1, name='T', date=_dt.date(2025, 2, 1), pr_season=self.mi)
        Set.objects.create(id=1, player1=self.other, player2=self.player, player1_score=2,
                           player2_score=0, winner_id=self.other.id, tournament=tournament)
        url = reverse('player_detail', args=[self.other.id])
        headers = {'HX-Request': 'true'}
        # tournament_results is an unmanaged table with no test schema.
        with _mock.patch('main.views.TournamentResults'):
            normal = self.client.get(url, headers=headers)
        self.assertNotContains(normal, 'MI #5')
        self.assertContains(normal, '#20 SSBMRank 2025')
        self.assertRegex(normal.content.decode(), r'>\s*Ossify\s*</a>')

    def test_active_season_is_not_a_completed_pr(self):
        active = PRSeason.objects.create(name='Now', region_code_id=MICHIGAN_REGION_CODE,
                                         start_date=_dt.date(2026, 7, 1), is_active=True)
        PRSeasonResult.objects.create(pr_season=active, player=self.other, rank='1')
        self.assertNotIn(self.other.id, build_badge_map())
        self.assertEqual(_player_pr_standing(self.other), [])

    def test_standing_shows_current_then_highest_for_each_list(self):
        older_mi = PRSeason.objects.create(name='2024 MI', region_code_id=MICHIGAN_REGION_CODE,
                                           start_date=_dt.date(2024, 1, 1))
        PRSeasonResult.objects.create(pr_season=older_mi, player=self.player, rank='2')
        older_national = PRSeason.objects.create(name='SSBMRank 2023', region_code_id=NATIONAL_REGION_CODE,
                                                 start_date=_dt.date(2022, 12, 19))
        PRSeasonResult.objects.create(pr_season=older_national, player=self.player, rank='35')
        standing = [(s['heading'], s['rank'], s['season']) for s in _player_pr_standing(self.player)]
        self.assertEqual(standing, [
            ('Current MI PR', '#5', '2025 MI'),
            ('Current & Highest National', '#20', 'SSBMRank 2025'),
            ('Highest MI PR', '#2', '2024 MI'),
        ])

    def test_only_michigan_tiles_link_to_their_season(self):
        tiles = {s['heading']: s['url'] for s in _player_pr_standing(self.player)}
        self.assertEqual(tiles['Current & Highest MI PR'], f'/pr_season/{self.mi.pk}')
        self.assertIsNone(tiles['Current & Highest National'])

    def test_edit_profile_is_for_admins_only(self):
        url = reverse('player_detail', args=[self.player.id])
        edit_link = reverse('admin:main_player_change', args=[self.player.id])
        with _mock.patch('main.views.TournamentResults'):
            public = self.client.get(url)
            self.client.force_login(_get_user_model().objects.create_superuser('boss', password='x'))
            admin = self.client.get(url)
        self.assertNotContains(public, edit_link)
        self.assertContains(admin, edit_link)

    def test_not_on_the_latest_list_means_no_current_tile(self):
        newer = PRSeason.objects.create(name='2026 MI', region_code_id=MICHIGAN_REGION_CODE,
                                        start_date=_dt.date(2026, 1, 1))
        PRSeasonResult.objects.create(pr_season=newer, player=self.other, rank='1')
        headings = [s['heading'] for s in _player_pr_standing(self.player)]
        self.assertNotIn('Current MI PR', headings)
        self.assertIn('Highest MI PR', headings)

    def test_inactive_listing_is_current_but_never_highest(self):
        PRSeasonResult.objects.create(pr_season=self.mi, player=self.other, rank='IM')
        standing = [(s['heading'], s['rank']) for s in _player_pr_standing(self.other)]
        self.assertEqual(standing, [('Current MI PR', 'IM')])

    def test_tied_rank_on_an_older_list_keeps_the_newest_as_highest(self):
        older = PRSeason.objects.create(name='2024 MI', region_code_id=MICHIGAN_REGION_CODE,
                                        start_date=_dt.date(2024, 1, 1))
        PRSeasonResult.objects.create(pr_season=older, player=self.player, rank='5')
        headings = [s['heading'] for s in _player_pr_standing(self.player)]
        self.assertEqual(headings.count('Current & Highest MI PR'), 1)
        self.assertNotIn('Highest MI PR', headings)

    def test_merge_moves_ranking_rows_and_keeps_main_accounts_placement(self):
        duplicate = Player.objects.create(name='Ossify')
        RankingListEntry.objects.create(pr_season=self.national, player=duplicate, source_tag='Ossify', rank='20')
        PRSeasonResult.objects.create(pr_season=self.mi, player=duplicate, rank='9')
        other_season = PRSeason.objects.create(name='Old', region_code_id=MICHIGAN_REGION_CODE)
        PRSeasonResult.objects.create(pr_season=other_season, player=duplicate, rank='3')

        # tournament_results is an unmanaged table with no test schema.
        with _mock.patch('main.views.TournamentResults'):
            merge_accounts(self.player.id, duplicate.id)

        self.assertEqual(RankingListEntry.objects.get(source_tag='Ossify').player_id, self.player.id)
        self.assertEqual(PRSeasonResult.objects.get(pr_season=self.mi, player=self.player).rank, '5')
        self.assertEqual(PRSeasonResult.objects.get(pr_season=other_season).player_id, self.player.id)


from django.db import connection as _connection
from main.views import _ordinal, _round_sort_key
from main.management.commands.backfill_event_info import build_query, clean_slug
from main.data_entry import fetch_player_slugs


class RoundSortKeyTests(SimpleTestCase):
    def test_bracket_path_order(self):
        rounds = ['Grand Final Reset', 'Losers Final', 'Winners Semi-Final', 'Grand Final',
                  'Losers Round 2', 'Winners Round 1', 'Winners Final', 'Losers Quarter-Final']
        self.assertEqual(sorted(rounds, key=_round_sort_key), [
            'Winners Round 1', 'Winners Semi-Final', 'Winners Final', 'Losers Round 2',
            'Losers Quarter-Final', 'Losers Final', 'Grand Final', 'Grand Final Reset'])

    def test_missing_round_does_not_crash(self):
        self.assertEqual(_round_sort_key(None), (1, 0, 0))

    def test_ordinal(self):
        self.assertEqual([_ordinal(n) for n in (1, 2, 3, 4, 11, 13, 21, 33)],
                         ['1st', '2nd', '3rd', '4th', '11th', '13th', '21st', '33rd'])


class TournamentPagesTestBase(TestCase):
    """`tournament_results` is unmanaged, so these tests create it themselves."""

    @classmethod
    def setUpTestData(cls):
        with _connection.cursor() as cur:
            cur.execute('CREATE TABLE tournament_results ('
                        'tournament_id integer, player_id integer, name varchar, placement integer)')
        cls.michigan = _Region.objects.create(id=7, name='Michigan')
        cls.ana = Player.objects.create(id=1, name='Ana', region_code=cls.michigan)
        cls.bo = Player.objects.create(id=2, name='Bo')
        cls.cy = Player.objects.create(id=3, name='Cy')

    @staticmethod
    def add_result(tournament_id, player_id, placement):
        with _connection.cursor() as cur:
            cur.execute('INSERT INTO tournament_results (tournament_id, player_id, placement) '
                        'VALUES (%s, %s, %s)', [tournament_id, player_id, placement])


class TournamentListPageTests(TournamentPagesTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.season = PRSeason.objects.create(name='S1')
        for i in range(1, 31):
            Tournament.objects.create(
                id=i, name=f'Weekly {i:02d}', date=_dt.date(2026, 1, 1) + _dt.timedelta(days=i),
                entrant_count=i, city='Ann Arbor' if i % 2 else 'Detroit', pr_season=cls.season)

    def test_page_links_keep_search_season_and_sort(self):
        resp = self.client.get(reverse('tournaments'),
                               {'q': 'Weekly', 'pr_season': self.season.id, 'sort': 'name'})
        self.assertContains(resp, f'q=Weekly&amp;pr_season={self.season.id}&amp;sort=name&page=2')

    def test_search_also_matches_city(self):
        resp = self.client.get(reverse('tournaments'), {'q': 'detroit'})
        self.assertEqual(resp.context['page_obj'].paginator.count, 15)

    def test_bad_filters_do_not_error(self):
        resp = self.client.get(reverse('tournaments'), {'pr_season': 'abc', 'sort': 'password'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['page_obj'][0].id, 30)

    def test_sort_and_toggle(self):
        resp = self.client.get(reverse('tournaments'), {'sort': 'entrants'})
        self.assertEqual(resp.context['page_obj'][0].id, 1)
        self.assertEqual(resp.context['sort_links']['entrants']['url'], '?sort=-entrants')

    def test_winner_shown_and_missing_winner_is_not_none(self):
        self.add_result(30, self.ana.id, 1)
        resp = self.client.get(reverse('tournaments'))
        self.assertContains(resp, 'Ana')
        self.assertNotContains(resp, 'None')

    def test_several_first_places_show_a_count(self):
        self.add_result(30, self.ana.id, 1)
        self.add_result(30, self.bo.id, 1)
        self.assertContains(self.client.get(reverse('tournaments')), '+1')

    def test_query_count_does_not_grow_with_winners(self):
        for i in range(10, 31):
            self.add_result(i, self.ana.id, 1)
        # Count, page, winners, badges, season dropdown, series dropdown, Elo tiers,
        # and two from the site-wide context processor.
        with self.assertNumQueries(9):
            self.client.get(reverse('tournaments'))


class TournamentDetailPageTests(TournamentPagesTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.tournament = Tournament.objects.create(
            id=100, name='Big One', date=_dt.date(2026, 2, 1), entrant_count=99, slug='big-one')
        Set.objects.create(id=1, player1=cls.ana, player2=cls.bo, player1_score=3, player2_score=1,
                           winner_id=cls.ana.id, tournament=cls.tournament, location='Losers Final')
        Set.objects.create(id=2, player1=cls.bo, player2=cls.ana, player1_score=2, player2_score=3,
                           winner_id=cls.ana.id, tournament=cls.tournament, location='Winners Round 1')
        Set.objects.create(id=3, player1=cls.cy, player2=cls.ana, player1_score=-1, player2_score=0,
                           winner_id=cls.ana.id, tournament=cls.tournament, location='Grand Final')
        cls.add_result(100, cls.ana.id, 1)
        cls.add_result(100, cls.bo.id, 2)
        cls.url = reverse('tournament_details', args=[100])

    def test_viewing_does_not_change_entrant_count(self):
        self.client.get(self.url)
        self.tournament.refresh_from_db()
        self.assertEqual(self.tournament.entrant_count, 99)

    def test_placed_players_first_then_unplaced(self):
        standings = list(self.client.get(self.url).context['page_obj'])
        self.assertEqual([r['player'].name for r in standings], ['Ana', 'Bo', 'Cy'])
        self.assertIsNone(standings[2]['placement'])

    def test_record_excludes_dqs(self):
        ana = self.client.get(self.url).context['page_obj'][0]
        self.assertEqual((ana['wins'], ana['losses']), (2, 0))

    def test_michigan_view_filters_players(self):
        standings = list(self.client.get(self.url, {'michigan_view': 'on'}).context['page_obj'])
        self.assertEqual([r['player'].name for r in standings], ['Ana'])

    def test_edit_links_only_for_staff(self):
        admin_url = reverse('admin:main_tournament_change', args=[100])
        self.assertNotContains(self.client.get(self.url), admin_url)
        self.client.force_login(get_user_model().objects.create_superuser('s', 's@x.com', 'pw'))
        self.assertContains(self.client.get(self.url), admin_url)

    def test_player_sets_from_that_players_side_in_bracket_order(self):
        resp = self.client.get(reverse('tournament_player_sets', args=[100, self.bo.id]))
        rows = resp.context['rows']
        self.assertEqual([r['round'] for r in rows], ['Winners Round 1', 'Losers Final'])
        self.assertEqual([r['score'] for r in rows], ['2 - 3', '1 - 3'])
        self.assertEqual([r['result'] for r in rows], ['L', 'L'])

    def test_player_sets_label_dq_instead_of_minus_one(self):
        resp = self.client.get(reverse('tournament_player_sets', args=[100, self.cy.id]))
        self.assertEqual(resp.context['rows'][0]['result'], 'DQ')
        self.assertIsNone(resp.context['rows'][0]['score'])
        self.assertNotContains(resp, '-1')

    def test_set_edit_links_only_for_staff(self):
        sets_url = reverse('tournament_player_sets', args=[100, self.bo.id])
        self.assertNotContains(self.client.get(sets_url), 'Edit')
        self.client.force_login(get_user_model().objects.create_superuser('s', 's@x.com', 'pw'))
        self.assertContains(self.client.get(sets_url), 'Edit')


class BackfillEventInfoTests(TestCase):
    def setUp(self):
        Tournament.objects.create(id=1, name='No slug', date=_dt.date(2026, 1, 1), entrant_count=15)
        Tournament.objects.create(id=2, name='Has slug', date=_dt.date(2026, 1, 2), entrant_count=9, slug='kept')

    def _run(self, *args):
        reply = _mock.Mock(status_code=200)
        reply.json.return_value = {'data': {
            'e1': {'numEntrants': 7, 'tournament': {'slug': 'tournament/new-slug'}},
            'e2': {'numEntrants': 8, 'tournament': {'slug': 'tournament/other'}},
        }}
        module = 'main.management.commands.backfill_event_info'
        with _mock.patch(f'{module}.requests.post', return_value=reply), \
                _mock.patch(f'{module}.time.sleep'), \
                _mock.patch(f'{module}.environ.Env') as env:
            env.return_value.return_value = 'token'
            _call_command('backfill_event_info', *args, stdout=_StringIO())

    def test_fills_only_missing_slugs_and_leaves_counts_by_default(self):
        self._run()
        first, second = Tournament.objects.get(id=1), Tournament.objects.get(id=2)
        self.assertEqual((first.slug, first.entrant_count), ('new-slug', 15))
        self.assertEqual((second.slug, second.entrant_count), ('kept', 9))

    def test_entrants_flag_corrects_counts_but_never_replaces_a_slug(self):
        self._run('--entrants')
        self.assertEqual(Tournament.objects.get(id=1).entrant_count, 7)
        second = Tournament.objects.get(id=2)
        self.assertEqual((second.slug, second.entrant_count), ('kept', 8))

    def test_dry_run_saves_nothing(self):
        self._run('--entrants', '--dry-run')
        first = Tournament.objects.get(id=1)
        self.assertEqual((first.slug, first.entrant_count), (None, 15))

    def test_helpers(self):
        self.assertEqual(clean_slug('tournament/abc'), 'abc')
        self.assertIn('e5: event(id: 5)', build_query([5]))


class PlayerStartggLinkTests(TournamentPagesTestBase):
    def _api_reply(self, data):
        reply = _mock.Mock(status_code=200)
        reply.json.return_value = {'data': data}
        return reply

    def test_url_only_when_slug_is_known(self):
        self.assertIsNone(Player(name='x').startgg_url)
        self.assertEqual(Player(name='x', startgg_slug='ab12').startgg_url, 'https://www.start.gg/user/ab12')

    def test_player_page_links_to_start_gg_only_with_a_slug(self):
        url = reverse('player_detail', args=[self.bo.id])
        self.assertNotContains(self.client.get(url), 'View on start.gg')
        Player.objects.filter(id=self.bo.id).update(startgg_slug='ab12')
        self.assertContains(self.client.get(url), 'https://www.start.gg/user/ab12')

    def test_fetch_strips_prefix_and_skips_players_without_accounts(self):
        reply = self._api_reply({'p1': {'user': {'slug': 'user/ab12'}}, 'p2': {'user': None}, 'p3': None})
        with _mock.patch('main.data_entry.requests.post', return_value=reply):
            self.assertEqual(fetch_player_slugs('t', [1, 2, 3]), {1: 'ab12'})

    def test_fetch_returns_none_on_failure(self):
        with _mock.patch('main.data_entry.requests.post', return_value=_mock.Mock(status_code=500)):
            self.assertIsNone(fetch_player_slugs('t', [1]))

    def _backfill(self, *args):
        module = 'main.management.commands.backfill_player_slugs'
        with _mock.patch(f'{module}.fetch_player_slugs', return_value={1: 'new'}) as fetch, \
                _mock.patch(f'{module}.time.sleep'), \
                _mock.patch(f'{module}.environ.Env') as env:
            env.return_value.return_value = 'token'
            _call_command('backfill_player_slugs', *args, stdout=_StringIO())
        return fetch

    def test_backfill_never_touches_an_existing_slug(self):
        Player.objects.filter(id=self.bo.id).update(startgg_slug='kept')
        fetch = self._backfill()
        self.assertEqual(fetch.call_args.args[1], [1, 3])
        self.assertEqual(Player.objects.get(id=1).startgg_slug, 'new')
        self.assertEqual(Player.objects.get(id=2).startgg_slug, 'kept')

    def test_backfill_dry_run_saves_nothing(self):
        self._backfill('--dry-run')
        self.assertIsNone(Player.objects.get(id=1).startgg_slug)


import importlib as _importlib
from django.apps import apps as _apps


class AttendanceBreakdownTests(TestCase):
    def setUp(self):
        _Region.objects.create(id=MICHIGAN_REGION_CODE, name='Michigan')
        _Region.objects.create(id=10, name='Out of State')
        self.player = Player.objects.create(name='Ana')
        self.other = Player.objects.create(name='Ben')
        self.season = PRSeason.objects.create(name='S', region_code_id=MICHIGAN_REGION_CODE)
        regions = [MICHIGAN_REGION_CODE, MICHIGAN_REGION_CODE, 10, None]
        for i, region in enumerate(regions, start=1):
            tournament = Tournament.objects.create(
                id=i, name=f'T{i}', date=_dt.date(2025, 1, i), region_code_id=region,
                pr_season=self.season if i == 1 else None)
            Set.objects.create(id=i * 10, player1=self.player, player2=self.other, player1_score=2,
                               player2_score=0, winner_id=self.player.id, tournament=tournament)

    def attendance(self, **params):
        with _mock.patch('main.views.TournamentResults'):
            return self.client.get(reverse('player_detail', args=[self.player.id]), params).context['attendance']

    def test_splits_michigan_from_everything_else(self):
        self.assertEqual(self.attendance(), {'michigan': 2, 'out_of_state': 2, 'total': 4})

    def test_follows_the_season_filter(self):
        self.assertEqual(self.attendance(pr_season=self.season.id),
                         {'michigan': 1, 'out_of_state': 0, 'total': 1})


class FillMichiganRegionsMigrationTests(TestCase):
    def test_fills_only_blank_regions_with_a_michigan_state(self):
        _Region.objects.create(id=MICHIGAN_REGION_CODE, name='Michigan')
        _Region.objects.create(id=10, name='Out of State')
        Tournament.objects.create(id=1, name='Blank MI', state='MI')
        Tournament.objects.create(id=2, name='Blank OH', state='OH')
        Tournament.objects.create(id=3, name='Set elsewhere', state='MI', region_code_id=10)
        Tournament.objects.create(id=4, name='No state')

        migration = _importlib.import_module('main.migrations.0052_fill_michigan_tournament_regions')
        migration.fill_michigan_regions(_apps, None)

        regions = dict(Tournament.objects.values_list('id', 'region_code_id'))
        self.assertEqual(regions, {1: MICHIGAN_REGION_CODE, 2: None, 3: 10, 4: None})


class JourneyLandingTests(TestCase):
    def test_starts_as_a_landing_page_with_a_description(self):
        resp = self.client.get(reverse('journey'))
        self.assertContains(resp, 'class="journey-hero is-landing"')
        self.assertContains(resp, "An animated trip through a player's tournament history", html=False)

    def test_a_link_to_a_player_skips_the_landing_page(self):
        player = Player.objects.create(name='Ana')
        resp = self.client.get(reverse('journey'), {'player': player.id})
        self.assertContains(resp, 'class="journey-hero"')
        self.assertNotContains(resp, 'class="journey-hero is-landing"')


# --- Elo -----------------------------------------------------------------------

from main import elo as _elo
from main.models import (EloSeedOverride as _EloSeedOverride, EloTier as _EloTier,
                         PlayerRating as _PlayerRating, RankingListEntry as _RankingListEntry,
                         SetRating as _SetRating)


class EloMathTests(SimpleTestCase):
    def test_expected_score_is_even_for_equal_ratings_and_symmetric(self):
        self.assertAlmostEqual(_elo.expected_score(1500, 1500), 0.5)
        self.assertAlmostEqual(_elo.expected_score(1900, 1500) + _elo.expected_score(1500, 1900), 1.0)
        # A 400-point gap is 10:1 odds.
        self.assertAlmostEqual(_elo.expected_score(1900, 1500), 10 / 11)

    def test_margin_rewards_sweeps_and_is_neutral_on_odd_scores(self):
        m = _elo.margin_multiplier
        self.assertLess(m(3, 2), m(2, 1))
        self.assertLess(m(2, 1), m(3, 1))
        self.assertLess(m(3, 1), m(3, 0))
        self.assertEqual(m(2, 0), m(3, 0))
        self.assertAlmostEqual(m(2, 1), 1.0)
        for odd in ((1, 0), (0, 3), (1, 1), (0, 0), (None, 2), (3, -1)):
            self.assertEqual(m(*odd), 1.0, odd)

    def test_provisional_boost_fades_to_one(self):
        self.assertAlmostEqual(_elo.provisional_multiplier(0), 1 + _elo.PROVISIONAL_BOOST)
        self.assertAlmostEqual(_elo.provisional_multiplier(_elo.PROVISIONAL_SETS), 1.0)
        self.assertAlmostEqual(_elo.provisional_multiplier(500), 1.0)

    def test_parse_rank(self):
        self.assertEqual(_elo.parse_rank('12'), 12)
        self.assertEqual(_elo.parse_rank('=7'), 7)
        self.assertIsNone(_elo.parse_rank('HM'))
        self.assertIsNone(_elo.parse_rank(''))

    def test_seed_from_rank_decreases_with_rank(self):
        self.assertGreater(_elo.seed_from_rank(1), _elo.seed_from_rank(10))
        self.assertGreater(_elo.seed_from_rank(100), _elo.DEFAULT_RATING)

    def test_tier_precedence(self):
        tiers = [_EloTier(name=str(mn), min_entrants=mn, k_multiplier=k)
                 for mn, k in ((0, 1.0), (16, 1.1), (33, 1.25), (65, 1.5), (400, 1.75))]
        f = _elo.tournament_k_multiplier
        self.assertEqual(f(8, None, None, tiers), 1.0)
        self.assertEqual(f(16, None, None, tiers), 1.1)
        self.assertEqual(f(64, None, None, tiers), 1.25)
        self.assertEqual(f(1000, None, None, tiers), 1.75)
        self.assertEqual(f(None, None, None, tiers), 1.0)
        # An assigned tier beats entrant count; an explicit multiplier beats both.
        self.assertEqual(f(20, tiers[4], None, tiers), 1.75)
        self.assertEqual(f(20, tiers[4], 0.6, tiers), 0.6)
        self.assertEqual(f(20, None, None, []), 1.0)


class EloEngineTests(SimpleTestCase):
    def _set(self, sid, p1, p2, winner, s1=2, s2=0, k=1.0):
        return _elo.SetInput(sid, _dt.date(2025, 1, 1), p1, p2, winner, s1, s2, k)

    def test_equal_k_update_is_zero_sum(self):
        o = _elo.Engine().play(self._set(1, 1, 2, 1))
        self.assertAlmostEqual((o.p1_after - o.p1_before) + (o.p2_after - o.p2_before), 0.0)
        self.assertGreater(o.p1_after, o.p1_before)

    def test_major_and_sweep_move_ratings_more(self):
        def gain(**kw):
            return _elo.Engine().play(self._set(1, 1, 2, 1, **kw)).p1_after - _elo.DEFAULT_RATING
        self.assertGreater(gain(k=1.75), gain(k=1.0))
        self.assertGreater(gain(s1=3, s2=0), gain(s1=3, s2=2))

    def test_upset_moves_more_than_expected_win(self):
        seeds = {1: _elo.Seed(2500, 'test', provisional_credit=999)}
        fav = _elo.Engine(seeds=dict(seeds)).play(self._set(1, 1, 2, 1))
        upset = _elo.Engine(seeds=dict(seeds)).play(self._set(1, 1, 2, 2))
        self.assertLess(fav.p1_after - fav.p1_before, upset.p1_before - upset.p1_after)

    def test_seeded_player_starts_from_seed_with_less_provisional_k(self):
        o = _elo.Engine(seeds={1: _elo.Seed(2800, 'SSBMRank #10')}).play(self._set(1, 1, 2, 2))
        self.assertEqual(o.p1_before, 2800)
        # Seeded player 1 loses less than unseeded player 2 gains.
        self.assertLess(o.p1_before - o.p1_after, o.p2_after - o.p2_before)

    def test_unratable_and_excluded_sets_are_skipped(self):
        e = _elo.Engine()
        self.assertIsNone(e.play(self._set(1, 1, 1, 1)))        # same player
        self.assertIsNone(e.play(self._set(2, 1, 2, 99)))       # winner not in set
        self.assertIsNone(e.play(self._set(3, 1, None, 1)))
        self.assertIsNone(e.play(self._set(4, 1, 2, 1, k=0)))   # tournament excluded
        self.assertEqual(e.players, {})

    def test_choose_seed_rank_prefers_latest_prior_list_and_limits_lookahead(self):
        d = _dt.date
        entries = [(d(2023, 12, 17), 30, 'A'), (d(2024, 12, 15), 12, 'B'), (d(2025, 12, 14), 5, 'C')]
        self.assertEqual(_elo.choose_seed_rank(d(2025, 3, 1), entries), (12, 'B'))
        self.assertEqual(_elo.choose_seed_rank(d(2023, 6, 1), entries), (30, 'A'))
        # First seen long before any list: don't seed from a much later one.
        self.assertIsNone(_elo.choose_seed_rank(d(2021, 1, 1), entries))

    def test_spearman(self):
        self.assertAlmostEqual(_elo.spearman([1, 2, 3, 4], [10, 20, 30, 40]), 1.0)
        self.assertAlmostEqual(_elo.spearman([1, 2, 3, 4], [40, 30, 20, 10]), -1.0)
        self.assertIsNone(_elo.spearman([1, 2], [1, 2]))


class EloRecomputeTests(TestCase):
    """The rebuild reads only PR-eligible sets and is repeatable."""

    def setUp(self):
        for name, mn, k in (('Small weekly', 0, 1.0), ('Large weekly', 16, 1.1), ('Major', 400, 1.75)):
            _EloTier.objects.create(name=name, min_entrants=mn, k_multiplier=k)
        self.a = Player.objects.create(id=1, name='A')
        self.b = Player.objects.create(id=2, name='B')
        self.c = Player.objects.create(id=3, name='C')
        self.weekly = Tournament.objects.create(id=10, name='Weekly', date=_dt.date(2025, 3, 1), entrant_count=12)
        self.major = Tournament.objects.create(id=11, name='Major', date=_dt.date(2025, 4, 1), entrant_count=900)

    def _set(self, sid, t, p1, p2, winner, s1=2, s2=0, eligible=True):
        return Set.objects.create(id=sid, tournament=t, player1=p1, player2=p2, winner_id=winner.id,
                                  player1_score=s1, player2_score=s2, pr_eligible=eligible)

    def test_only_pr_eligible_sets_are_rated(self):
        self._set(1, self.weekly, self.a, self.b, self.a)
        self._set(2, self.weekly, self.a, self.c, self.a, -1, 0, eligible=False)
        stats = _elo.recompute_ratings()
        self.assertEqual(stats['rated'], 1)
        self.assertEqual(set(_SetRating.objects.values_list('set_id', flat=True)), {1})
        self.assertFalse(_PlayerRating.objects.filter(player=self.c).exists())
        a = _PlayerRating.objects.get(player=self.a)
        self.assertEqual((a.sets_played, a.wins, a.losses), (1, 1, 0))
        self.assertGreater(a.rating, _elo.DEFAULT_RATING)

    def test_tier_override_and_exclusion_reach_the_history(self):
        self._set(1, self.weekly, self.a, self.b, self.a)
        self._set(2, self.major, self.a, self.b, self.a)
        _elo.recompute_ratings()
        self.assertEqual(_SetRating.objects.get(set_id=1).tournament_k, 1.0)
        self.assertEqual(_SetRating.objects.get(set_id=2).tournament_k, 1.75)

        self.weekly.elo_tier = _EloTier.objects.get(name='Major')
        self.weekly.save()
        self.major.elo_k_multiplier = 0
        self.major.save()
        _elo.recompute_ratings()
        self.assertEqual(_SetRating.objects.get(set_id=1).tournament_k, 1.75)
        self.assertFalse(_SetRating.objects.filter(set_id=2).exists())

    def test_rebuild_is_repeatable(self):
        self._set(1, self.weekly, self.a, self.b, self.a, 2, 1)
        self._set(2, self.major, self.b, self.c, self.c, 1, 3)
        _elo.recompute_ratings()
        first = dict(_PlayerRating.objects.values_list('player_id', 'rating'))
        _elo.recompute_ratings()
        self.assertEqual(first, dict(_PlayerRating.objects.values_list('player_id', 'rating')))
        self.assertEqual(_SetRating.objects.count(), 2)

    def test_sets_replay_in_date_order(self):
        # The weekly set has the higher id but the earlier date, so it goes first.
        self._set(5, self.major, self.a, self.b, self.a)
        self._set(9, self.weekly, self.a, self.b, self.a)
        _elo.recompute_ratings()
        self.assertEqual(_SetRating.objects.get(set_id=9).player1_before, _elo.DEFAULT_RATING)

    def test_seeds_from_national_list_and_manual_override(self):
        nat = _Region.objects.create(id=100, name='National')
        season = PRSeason.objects.create(name='SSBMRank 2024', region_code=nat,
                                         start_date=_dt.date(2023, 12, 18), end_date=_dt.date(2024, 12, 15))
        _RankingListEntry.objects.create(pr_season=season, player=self.a, source_tag='A', rank='10')
        _EloSeedOverride.objects.create(player=self.b, rating=2222, note='luckystats')
        self._set(1, self.weekly, self.a, self.b, self.a)
        _elo.recompute_ratings()
        a = _PlayerRating.objects.get(player=self.a)
        b = _PlayerRating.objects.get(player=self.b)
        self.assertAlmostEqual(a.seed_rating, _elo.seed_from_rank(10))
        self.assertEqual(a.seed_source, 'SSBMRank 2024 #10')
        self.assertEqual(b.seed_rating, 2222)
        self.assertEqual(b.seed_source, 'Manual: luckystats')

    def test_command_dry_run_writes_nothing(self):
        self._set(1, self.weekly, self.a, self.b, self.a)
        out = _StringIO()
        _call_command('recompute_elo', '--dry-run', '--report', '--top', '3', stdout=out)
        self.assertIn('[DRY RUN] Rated 1 sets', out.getvalue())
        self.assertEqual(_PlayerRating.objects.count(), 0)
        _call_command('recompute_elo', stdout=_StringIO())
        self.assertEqual(_PlayerRating.objects.count(), 2)


class SyncRecomputesEloTests(SyncMiTournamentsTests):
    """The nightly sync rebuilds Elo only when it imported something."""

    def test_recompute_runs_after_an_import_and_not_otherwise(self):
        Tournament.objects.create(id=1, name='Old', date=_dt.date(2026, 6, 29))
        with _mock.patch('main.elo.recompute_ratings', return_value={'rated': 0, 'players': 0}) as rec:
            out, _ = self._run([self._node(777)])
            rec.assert_called_once()
            self.assertIn('Elo recomputed', out)
            rec.reset_mock()
            self._run([])
            rec.assert_not_called()

    def test_recompute_failure_is_logged_not_raised(self):
        from main.models import SyncErrorLog
        Tournament.objects.create(id=1, name='Old', date=_dt.date(2026, 6, 29))
        with _mock.patch('main.elo.recompute_ratings', side_effect=RuntimeError('boom')):
            out, _ = self._run([self._node(777)])
        self.assertIn('Elo recompute failed: boom', out)
        self.assertTrue(SyncErrorLog.objects.filter(tournament_name='Elo recompute').exists())


class EloAdminTests(TestCase):
    def setUp(self):
        _EloTier.objects.create(name='Small weekly', min_entrants=0, k_multiplier=1.0)
        _EloTier.objects.create(name='Major', min_entrants=400, k_multiplier=1.75)
        Tournament.objects.create(id=1, name='Big One', date=_dt.date(2025, 1, 1), entrant_count=900)
        Tournament.objects.create(id=2, name='Tiny One', date=_dt.date(2025, 1, 2), entrant_count=9)
        self.admin = get_user_model().objects.create_superuser('eloadmin', 'e@x.com', 'pw')

    def test_tournament_list_shows_effective_k_and_filters_by_effective_tier(self):
        self.client.force_login(self.admin)
        resp = self.client.get('/admin/main/tournament/')
        self.assertContains(resp, 'x1.75')
        major = _EloTier.objects.get(name='Major')
        resp = self.client.get('/admin/main/tournament/', {'effective_tier': major.pk})
        self.assertContains(resp, 'Big One')
        self.assertNotContains(resp, 'Tiny One')

    def test_ratings_are_read_only_and_staff_only(self):
        self.assertEqual(self.client.get('/admin/main/playerrating/').status_code, 302)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get('/admin/main/playerrating/').status_code, 200)
        self.assertEqual(self.client.get('/admin/main/playerrating/add/').status_code, 403)

    def test_player_with_a_rating_can_still_be_deleted_in_admin(self):
        p = Player.objects.create(id=50, name='Dupe')
        _PlayerRating.objects.create(player=p, rating=1500, peak_rating=1500, sets_played=1, wins=1, losses=0,
                                     updated_at=_dt.datetime(2025, 1, 1, tzinfo=_dt.timezone.utc))
        self.client.force_login(self.admin)
        resp = self.client.post(f'/admin/main/player/{p.pk}/delete/', {'post': 'yes'})
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(Player.objects.filter(pk=50).exists())


from django.test import override_settings as _override_settings


class EloManualTierTests(SimpleTestCase):
    def test_manual_only_tiers_are_never_picked_from_entrants(self):
        tiers = [_EloTier(name='Weekly', min_entrants=0, k_multiplier=1.0),
                 _EloTier(name='Major', min_entrants=400, k_multiplier=1.5),
                 _EloTier(name='National invitational', min_entrants=None, k_multiplier=1.6),
                 _EloTier(name='Supermajor', min_entrants=900, k_multiplier=1.75)]
        self.assertEqual(_elo.auto_tier(16, tiers).name, 'Weekly')
        self.assertEqual(_elo.auto_tier(500, tiers).name, 'Major')
        self.assertEqual(_elo.auto_tier(2000, tiers).name, 'Supermajor')
        # Pinned by hand, an invitational of 16 players counts at 1.6.
        self.assertEqual(_elo.tournament_k_multiplier(16, tiers[2], None, tiers), 1.6)


@_override_settings(ELO_AUTO_RECOMPUTE=True)
class EloAutoRecomputeTests(TestCase):
    """Changes that affect ratings queue exactly one background rebuild."""

    def setUp(self):
        self.weekly = _EloTier.objects.create(name='Small weekly', min_entrants=0, k_multiplier=1.0)
        self.invit = _EloTier.objects.create(name='Michigan invitational', min_entrants=None, k_multiplier=1.4)
        self.a = Player.objects.create(id=1, name='A')
        self.b = Player.objects.create(id=2, name='B')
        self.t = Tournament.objects.create(id=10, name='Weekly', date=_dt.date(2025, 3, 1), entrant_count=12)
        self.s1 = Set.objects.create(id=1, tournament=self.t, player1=self.a, player2=self.b, winner_id=1,
                                     player1_score=2, player2_score=0, pr_eligible=True)
        self.s2 = Set.objects.create(id=2, tournament=self.t, player1=self.a, player2=self.b, winner_id=2,
                                     player1_score=-1, player2_score=0, pr_eligible=False)
        self.admin = get_user_model().objects.create_superuser('autoelo', 'ae@x.com', 'pw')
        self.client.force_login(self.admin)
        patcher = _mock.patch('main.elo.start_background_recompute')
        self.start = patcher.start()
        self.addCleanup(patcher.stop)

    def test_many_requests_in_one_transaction_start_one_rebuild(self):
        with self.captureOnCommitCallbacks(execute=True):
            _elo.request_recompute()
            _elo.request_recompute()
        self.start.assert_called_once()

    @_override_settings(ELO_AUTO_RECOMPUTE=False)
    def test_switched_off_by_setting(self):
        with self.captureOnCommitCallbacks(execute=True):
            _elo.request_recompute()
        self.start.assert_not_called()

    def test_tournament_actions_flip_eligibility_and_rebuild(self):
        url = '/admin/main/tournament/'
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url, {'action': 'mark_tournaments_pr_ineligible', '_selected_action': [self.t.pk]})
        self.assertFalse(Set.objects.filter(pr_eligible=True).exists())
        self.start.assert_called_once()

    # Each test checks one request: Django's captureOnCommitCallbacks leaves run
    # callbacks in the connection's queue, so a second request in the same test
    # would be deduplicated against the first. In production the queue empties
    # at commit.
    def test_mark_eligible_restores_valid_sets_only(self):
        Set.objects.update(pr_eligible=False)
        url = '/admin/main/tournament/'
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url, {'action': 'mark_tournaments_pr_eligible', '_selected_action': [self.t.pk]})
        self.assertTrue(Set.objects.get(id=1).pr_eligible)
        self.assertFalse(Set.objects.get(id=2).pr_eligible)   # the -1 score stays out
        self.start.assert_called_once()

    def _change_tournament(self, **overrides):
        data = {'id': self.t.pk, 'name': self.t.name, 'date': '2025-03-01', 'entrant_count': 12, 'elo_tier': '',
                'elo_k_multiplier': ''}
        data.update(overrides)
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(f'/admin/main/tournament/{self.t.pk}/change/', data)

    def test_a_rename_does_not_rebuild(self):
        self.assertEqual(self._change_tournament(name='Renamed').status_code, 302)
        self.start.assert_not_called()

    def test_tier_change_rebuilds(self):
        self.assertEqual(self._change_tournament(elo_tier=self.invit.pk).status_code, 302)
        self.start.assert_called_once()

    def test_set_eligibility_edit_rebuilds(self):
        data = {'id': 1, 'player1': 1, 'player2': 2, 'player1_score': 2, 'player2_score': 0, 'winner_id': 1,
                'tournament': self.t.pk, 'location': '', 'played': 'unknown'}
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post('/admin/main/set/1/change/', data)   # pr_eligible unticked
        self.assertEqual(resp.status_code, 302, getattr(resp, 'context', None) and resp.context['adminform'].errors)
        self.assertFalse(Set.objects.get(id=1).pr_eligible)
        self.start.assert_called_once()

    def test_tier_edit_rebuilds(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(f'/admin/main/elotier/{self.weekly.pk}/change/',
                             {'name': 'Small weekly', 'min_entrants': 0, 'k_multiplier': 1.05})
        self.start.assert_called_once()

    def test_seed_edit_rebuilds(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post('/admin/main/eloseedoverride/add/', {'player': 1, 'rating': 2400, 'note': 'x'})
        self.start.assert_called_once()

    def test_merge_rebuilds_and_keeps_the_seed(self):
        dupe = Player.objects.create(id=3, name='A2')
        Set.objects.create(id=3, tournament=self.t, player1=dupe, player2=self.b, winner_id=3,
                           player1_score=2, player2_score=1, pr_eligible=True)
        _EloSeedOverride.objects.create(player=dupe, rating=2500, note='luckystats')
        # tournament_results is unmanaged and has no table in the test DB.
        with self.captureOnCommitCallbacks(execute=True), _mock.patch('main.views.TournamentResults'):
            merge_accounts(self.a.id, dupe.id)
        self.assertEqual(Set.objects.get(id=3).player1_id, self.a.id)
        self.assertEqual(_EloSeedOverride.objects.get().player_id, self.a.id)
        self.start.assert_called_once()

    def test_effective_tier_filter_handles_manual_tiers(self):
        self.t.elo_tier = self.invit
        self.t.save()
        Tournament.objects.create(id=11, name='Other weekly', date=_dt.date(2025, 3, 2), entrant_count=10)
        resp = self.client.get('/admin/main/tournament/', {'effective_tier': self.invit.pk})
        self.assertContains(resp, '>Weekly<')
        self.assertContains(resp, '1/2')   # PR sets column: 1 of 2 sets eligible
        self.assertNotContains(resp, 'Other weekly')
        resp = self.client.get('/admin/main/tournament/', {'effective_tier': self.weekly.pk})
        self.assertContains(resp, 'Other weekly')
        self.assertNotContains(resp, '>Weekly<')


class EloOpponentConfidenceTests(SimpleTestCase):
    """Damping for sets against thin opponents. Off by default (see elo.py)."""

    def test_off_by_default(self):
        self.assertEqual(_elo.CONFIDENCE_SETS, 0)
        self.assertEqual(_elo.opponent_confidence(100, 0), 1.0)

    def test_damps_only_the_more_established_player(self):
        with _mock.patch.object(_elo, 'CONFIDENCE_SETS', 10), _mock.patch.object(_elo, 'CONFIDENCE_FLOOR', 0.25):
            self.assertEqual(_elo.opponent_confidence(100, 5), 0.5)
            self.assertEqual(_elo.opponent_confidence(100, 0), 0.25)    # floor
            self.assertEqual(_elo.opponent_confidence(100, 50), 1.0)    # cap
            self.assertEqual(_elo.opponent_confidence(3, 100), 1.0)     # newcomer keeps full K
            self.assertEqual(_elo.opponent_confidence(2, 2), 1.0)       # two newcomers

    def test_engine_moves_a_veteran_less_against_a_visitor(self):
        veteran = {1: _elo.Seed(2000, 'test', provisional_credit=100)}
        visitor_win = _elo.SetInput(1, _dt.date(2025, 1, 1), 1, 2, 2, 0, 2, 1.0)
        plain = _elo.Engine(seeds=dict(veteran)).play(visitor_win)
        with _mock.patch.object(_elo, 'CONFIDENCE_SETS', 10):
            damped = _elo.Engine(seeds=dict(veteran)).play(visitor_win)
        self.assertLess(damped.p1_before - damped.p1_after, plain.p1_before - plain.p1_after)
        # The visitor's own gain is unchanged.
        self.assertAlmostEqual(damped.p2_after - damped.p2_before, plain.p2_after - plain.p2_before)


class EloRegionalNoteTests(SimpleTestCase):
    def test_parses_the_three_tag_shapes(self):
        p = _elo.parse_regional_note
        self.assertEqual(p('Raymond (#6, Chicagoland 2025 Act 3)'), (6, 'Chicagoland 2025 Act 3', 2025))
        self.assertEqual(p('Mulan (#6 Cincinnati, Summer 2024)'), (6, 'Cincinnati, Summer 2024', 2024))
        self.assertEqual(p('Jada (Pittsburgh #2)'), (2, 'Pittsburgh', None))

    def test_tolerates_odd_typing_and_honorable_mentions(self):
        p = _elo.parse_regional_note
        self.assertEqual(p('Charlie Wu (#4, Columbus 2025 Jul-Dec))')[0], 4)
        self.assertEqual(p('Conflict (#15, New England / #6 Conn)')[0], 15)
        self.assertEqual(p('NetherCole (#HM, Indiana Jan-Apr 2024)')[0], _elo.REGIONAL_HM_RANK)

    def test_ignores_national_michigan_and_plain_tags(self):
        p = _elo.parse_regional_note
        for tag in ('Ossify (#20, SSBM Rank 2025)', 'SFAT (SSBMRank 2022 #27)', 'X (#3, Michigan 2024)',
                    'Y (#3, MI Summer 2024)', 'Zain', 'Team | Name', 'Odd (#1)', '', None):
            self.assertIsNone(p(tag), tag)

    def test_dated_notes_only_apply_to_recent_arrivals(self):
        lb = _elo.REGIONAL_LOOKBACK_YEARS
        self.assertTrue(_elo.regional_note_applies(_dt.date(2025, 5, 1), 2025))
        self.assertTrue(_elo.regional_note_applies(_dt.date(2025 - lb, 1, 1), 2025))
        self.assertFalse(_elo.regional_note_applies(_dt.date(2025 - lb - 1, 12, 31), 2025))
        self.assertTrue(_elo.regional_note_applies(_dt.date(2015, 1, 1), None))

    def test_regional_seeds_sit_below_national_ones(self):
        self.assertLess(_elo.seed_from_regional_rank(1), _elo.seed_from_rank(100))
        self.assertGreater(_elo.seed_from_regional_rank(_elo.REGIONAL_HM_RANK), _elo.DEFAULT_RATING)


class EloSeedPrecedenceTests(TestCase):
    """Manual beats national, national beats a regional tag."""

    def setUp(self):
        _EloTier.objects.create(name='Small weekly', min_entrants=0, k_multiplier=1.0)
        self.t = Tournament.objects.create(id=10, name='W', date=_dt.date(2025, 3, 1), entrant_count=12)
        self.reg = Player.objects.create(id=1, name='Raymond (#6, Chicagoland 2025 Act 3)')
        self.both = Player.objects.create(id=2, name='Star (#1, Chicagoland 2025)')
        self.manual = Player.objects.create(id=3, name='Visitor (Pittsburgh #2)')
        self.old = Player.objects.create(id=4, name='Veteran (#3, Ohio 2025)')
        self.local = Player.objects.create(id=5, name='Local')
        nat = _Region.objects.create(id=100, name='National')
        season = PRSeason.objects.create(name='SSBMRank 2024', region_code=nat,
                                         start_date=_dt.date(2023, 12, 18), end_date=_dt.date(2024, 12, 15))
        _RankingListEntry.objects.create(pr_season=season, player=self.both, source_tag='Star', rank='40')
        _EloSeedOverride.objects.create(player=self.manual, rating=2600, note='luckystats')
        sid = 1
        for p in (self.reg, self.both, self.manual):
            Set.objects.create(id=sid, tournament=self.t, player1=p, player2=self.local, winner_id=p.id,
                               player1_score=2, player2_score=0)
            sid += 1
        # The veteran first played here long before the dated note.
        old_t = Tournament.objects.create(id=11, name='Old', date=_dt.date(2019, 1, 1), entrant_count=12)
        Set.objects.create(id=sid, tournament=old_t, player1=self.old, player2=self.local, winner_id=self.old.id,
                           player1_score=2, player2_score=0)

    def test_precedence_and_date_rule(self):
        seeds = _elo.build_seeds(_elo.first_set_dates())
        self.assertEqual(seeds[1].source, 'Regional: Chicagoland 2025 Act 3 #6')
        self.assertAlmostEqual(seeds[1].rating, _elo.seed_from_regional_rank(6))
        self.assertEqual(seeds[2].source, 'SSBMRank 2024 #40')
        self.assertEqual(seeds[3].rating, 2600)
        self.assertNotIn(4, seeds)
        self.assertNotIn(5, seeds)

    def test_calibrate_command_reports_both_curves(self):
        out = _StringIO()
        _call_command('recompute_elo', '--calibrate-seeds', stdout=out)
        self.assertIn('National (SSBMRank)', out.getvalue())
        self.assertIn('Regional (rank in tag)', out.getvalue())

    def test_snapshot_for_now_uses_final_ratings(self):
        snaps = _elo.snapshot_ratings([_dt.date.max], seeds={})
        self.assertEqual(snaps[_dt.date.max][1][1], 1)   # player 1 has one set


# --- Site feature switches (foundation) ----------------------------------------

class SiteSettingsTests(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    def _set(self, **kw):
        from main.models import SiteSettings
        s, _ = SiteSettings.objects.get_or_create(pk=1)
        for k, v in kw.items():
            setattr(s, k, v)
        s.save()

    def test_new_features_default_off_and_existing_pages_public(self):
        from main.site_settings import get_site_settings
        s = get_site_settings()
        for name in ('elo_player_tile', 'elo_player_tab', 'elo_page', 'elo_journey', 'elo_analytics',
                     'stage_analytics', 'replays_public', 'replay_downloads'):
            self.assertEqual(getattr(s, name), 'off', name)
        self.assertEqual(s.journey_access, 'public')
        self.assertEqual(s.analytics_access, 'public')
        self.assertFalse(s.journey_v2)
        self.assertFalse(s.replay_upload)

    def test_saving_is_seen_at_once_and_stays_single_row(self):
        from main.models import SiteSettings
        from main.site_settings import feature_enabled
        self.assertFalse(feature_enabled('elo_page'))
        SiteSettings(elo_page='public').save()  # no pk given: still row 1
        self.assertTrue(feature_enabled('elo_page'))
        self.assertEqual(SiteSettings.objects.count(), 1)

    def test_feature_enabled_per_user(self):
        from django.contrib.auth.models import AnonymousUser
        from main.site_settings import feature_enabled
        user = get_user_model().objects.create_user('u', password='x')
        self._set(replays_public='login')
        self.assertTrue(feature_enabled('replays_public'))
        self.assertFalse(feature_enabled('replays_public', AnonymousUser()))
        self.assertTrue(feature_enabled('replays_public', user))

    def test_feature_required_off_login_public(self):
        from django.contrib.auth.models import AnonymousUser
        from django.http import Http404
        from main.site_settings import feature_required

        @feature_required('elo_page')
        def view(request):
            return HttpResponse('ok')

        request = RequestFactory().get('/x')
        request.user = AnonymousUser()
        with self.assertRaises(Http404):
            view(request)
        self._set(elo_page='login')
        response = view(request)
        self.assertEqual(response.status_code, 302)
        self.assertIn('next=/x', response['Location'])
        htmx = RequestFactory().get('/x', HTTP_HX_REQUEST='true')
        htmx.user = AnonymousUser()
        self.assertIn('HX-Redirect', view(htmx))
        request.user = get_user_model().objects.create_user('u', password='x')
        self.assertEqual(view(request).content, b'ok')
        self._set(elo_page='public')
        request.user = AnonymousUser()
        self.assertEqual(view(request).content, b'ok')

    def test_plain_switches_still_gate(self):
        from django.contrib.auth.models import AnonymousUser
        from django.http import Http404
        from main.site_settings import feature_required

        @feature_required('replay_upload')
        def view(request):
            return HttpResponse('ok')
        request = RequestFactory().get('/x')
        request.user = AnonymousUser()
        with self.assertRaises(Http404):
            view(request)
        self._set(replay_upload=True)
        self.assertEqual(view(request).content, b'ok')

    def test_nav_links_follow_switches_and_login(self):
        html = self.client.get('/').content.decode()
        self.assertNotIn('href="/elo/"', html)
        self.assertNotIn('href="/replays/"', html)
        self._set(elo_page='public', replays_public='login')
        html = self.client.get('/').content.decode()
        self.assertIn('href="/elo/"', html)
        get_user_model().objects.create_user('u', password='x')
        self.client.login(username='u', password='x')
        self.assertIn('href="/replays/"', self.client.get('/').content.decode())

    def test_feature_locks_only_for_anonymous(self):
        from django.contrib.auth.models import AnonymousUser
        from main.site_settings import feature_locks
        self._set(replays_public='login', elo_page='public')
        self.assertEqual(feature_locks(AnonymousUser()), {'replays_public': True})
        self.assertEqual(feature_locks(get_user_model().objects.create_user('u', password='x')), {})

    def test_toggling_a_switch_changes_the_cache_version(self):
        import time
        v1 = _data_version()
        time.sleep(1.1)  # the token uses whole seconds
        self._set(elo_page='public')
        self.assertNotEqual(v1, _data_version())

    def test_daily_quota(self):
        from django.contrib.auth.models import AnonymousUser
        from main.site_settings import use_quota
        User = get_user_model()
        user = User.objects.create_user('u', password='x')
        staff = User.objects.create_user('s', password='x', is_staff=True)
        self._set(replay_daily_download_limit=2)
        self.assertEqual(use_quota(user, 'replay_downloads'), (True, 1))
        self.assertEqual(use_quota(user, 'replay_downloads'), (True, 0))
        self.assertEqual(use_quota(user, 'replay_downloads'), (False, 0))
        self.assertEqual(use_quota(staff, 'replay_downloads'), (True, None))
        self.assertEqual(use_quota(AnonymousUser(), 'replay_downloads'), (False, 0))
        self._set(replay_daily_download_limit=0)
        self.assertEqual(use_quota(user, 'replay_downloads'), (True, None))

    def test_upload_permission_helper(self):
        from django.contrib.auth.models import Permission
        from main.site_settings import can_upload_replays
        User = get_user_model()
        plain = User.objects.create_user('plain', password='x')
        staff = User.objects.create_user('staff', password='x', is_staff=True)
        to = User.objects.create_user('to', password='x')
        to.user_permissions.add(Permission.objects.get(codename='upload_replays'))
        to = User.objects.get(pk=to.pk)  # drop the permission cache
        self.assertFalse(can_upload_replays(plain))
        self.assertTrue(can_upload_replays(staff))
        self.assertTrue(can_upload_replays(to))


class EloQueriesTests(TestCase):
    def test_series_and_rollup_from_one_players_side(self):
        import datetime
        from main.elo_queries import player_elo_series, player_elo_by_tournament
        from main.models import SetRating
        a = Player.objects.create(name='A')
        b = Player.objects.create(name='B')
        t = make_tournament(1)
        s1 = make_set(1, a, b, a, t)
        s2 = make_set(2, b, a, b, t)
        d = datetime.date(2026, 1, 1)
        SetRating.objects.create(set=s1, date=d, player1_before=1500, player1_after=1520, player2_before=1500,
                                 player2_after=1480, player1_expected=0.5, tournament_k=1, margin_k=1)
        SetRating.objects.create(set=s2, date=d, player1_before=1480, player1_after=1495, player2_before=1520,
                                 player2_after=1505, player1_expected=0.47, tournament_k=1, margin_k=1)
        series = player_elo_series(a.id)
        self.assertEqual([x['after'] for x in series], [1520, 1505])
        self.assertEqual(series[1]['delta'], -15)
        self.assertFalse(series[1]['won'])
        self.assertAlmostEqual(series[1]['expected'], 0.53)
        self.assertEqual(series[1]['opponent_id'], b.id)
        roll = player_elo_by_tournament(a.id, series)
        self.assertEqual(roll[t.id]['before'], 1500)
        self.assertEqual(roll[t.id]['after'], 1505)
        self.assertEqual(roll[t.id]['sets'], 2)


# --- Elo surfaces: boards, movers, pages and fragments ------------------------

class _EloSurfaceData(TestCase):
    """Small real dataset rated by the engine, so SetRating, PlayerRating and
    snapshots all agree.

    m1, m2, m3 are Michigan; o1 is out of state; n1 has no region.
    Old event (500 days ago): m1 beats o1 twice, m3 beats n1 twice, m2 beats m1 once.
    Recent event (30 days ago): m1 beats m2 twelve times.
    """

    def setUp(self):
        from main.models import Region, EloTier
        cache.clear()
        Region.objects.create(id=MICHIGAN_REGION_CODE, name='Michigan')
        Region.objects.create(id=10, name='Out of State')
        EloTier.objects.create(name='Small weekly', min_entrants=0, k_multiplier=1.0)
        today = _dt.date.today()
        self.old_date = today - _dt.timedelta(days=500)
        self.recent_date = today - _dt.timedelta(days=30)
        self.m1 = Player.objects.create(id=101, name='Mone', region_code_id=MICHIGAN_REGION_CODE)
        self.m2 = Player.objects.create(id=102, name='Mtwo', region_code_id=MICHIGAN_REGION_CODE)
        self.m3 = Player.objects.create(id=103, name='Mthree', region_code_id=MICHIGAN_REGION_CODE)
        self.o1 = Player.objects.create(id=104, name='Visitor', region_code_id=10)
        self.n1 = Player.objects.create(id=105, name='Nobody')
        self.old = make_tournament(1, 'Old', self.old_date)
        self.recent = make_tournament(2, 'Recent', self.recent_date)
        sid = iter(range(1, 1000))
        for _ in range(2):
            make_set(next(sid), self.m1, self.o1, self.m1, self.old)
            make_set(next(sid), self.m3, self.n1, self.m3, self.old)
        make_set(next(sid), self.m2, self.m1, self.m2, self.old, s1=2, s2=1)
        for _ in range(12):
            make_set(next(sid), self.m1, self.m2, self.m1, self.recent)
        from main import elo
        elo.recompute_ratings()

    def tearDown(self):
        cache.clear()

    def switches(self, **levels):
        from main.models import SiteSettings
        SiteSettings(**levels).save()
        cache.clear()


# --- Stage and character data (games_import, startgg_ids, game_stats, views_stages) ---

def _startgg_set_node(set_id, e1, pl1, e2, pl2, games):
    """A start.gg set node as GAMES_QUERY returns it. games: [(game_id, order, winner_entrant,
    (stage_id, stage_name) or None, char_for_e1, char_for_e2)]"""
    return {
        'id': set_id,
        'slots': [{'entrant': {'id': e1, 'participants': [{'player': {'id': pl1}}]}},
                  {'entrant': {'id': e2, 'participants': [{'player': {'id': pl2}}]}}],
        'games': None if games is None else [{
            'id': gid, 'orderNum': order, 'winnerId': winner,
            'stage': {'id': st[0], 'name': st[1]} if st else None,
            # start.gg lists selections in no fixed order; entrant 2 first proves it doesn't matter.
            'selections': [s for s in (
                {'selectionType': 'CHARACTER', 'selectionValue': c2, 'entrant': {'id': e2}} if c2 else None,
                {'selectionType': 'CHARACTER', 'selectionValue': c1, 'entrant': {'id': e1}} if c1 else None) if s],
        } for gid, order, winner, st, c1, c2 in games],
    }


def _startgg_page(nodes, total_pages=1):
    return {'data': {'event': {'id': 900, 'sets': {'pageInfo': {'total': len(nodes), 'totalPages': total_pages},
                                                    'nodes': nodes}}}, 'extensions': {'queryComplexity': 120}}


# Shape of start.gg's videogame(id: 1) { characters stages } reply. The ids are sample values.
STARTGG_IDS_PAYLOAD = {'data': {'videogame': {
    'id': 1, 'name': 'Super Smash Bros. Melee',
    'characters': [{'id': 1006, 'name': 'Fox'}, {'id': 1005, 'name': 'Falco'}, {'id': 1014, 'name': 'Marth'},
                   {'id': 1016, 'name': 'Mr. Game & Watch'}, {'id': 1099, 'name': 'Random Character'}],
    'stages': [{'id': 3, 'name': 'Battlefield'}, {'id': 6, 'name': 'Dream Land N64'},
               {'id': 19, 'name': 'Pokemon Stadium'}, {'id': 27, 'name': "Yoshi's Story"},
               {'id': 11, 'name': 'Final Destination'}, {'id': 12, 'name': 'Fountain of Dreams'},
               {'id': 40, 'name': "Yoshi's Island N64"}]}}}


class StageDataBase(TestCase):
    """Characters and stages with start.gg ids, two players and a Michigan tournament."""

    def setUp(self):
        from main.models import Character, Region, Stage
        cache.clear()
        Region.objects.get_or_create(id=7, defaults={'name': 'Michigan'})
        self.fox = Character.objects.create(name='Fox', melee_id=2, startgg_id=1006)
        self.falco = Character.objects.create(name='Falco', melee_id=20, startgg_id=1005)
        self.marth = Character.objects.create(name='Marth', melee_id=9, startgg_id=1014)
        self.bf = Stage.objects.create(id=31, name='Battlefield', short_name='BF', is_legal=True, startgg_id=3)
        self.ys = Stage.objects.create(id=8, name="Yoshi's Story", short_name='YS', is_legal=True, startgg_id=27)
        self.ps = Stage.objects.create(id=3, name='Pokémon Stadium', short_name='PS', is_legal=True)  # no start.gg id
        self.a = Player.objects.create(id=501, name='Alpha', pr_eligible=True)
        self.b = Player.objects.create(id=502, name='Bravo', pr_eligible=True)
        self.t = Tournament.objects.create(id=900, name='Weekly', date='2025-03-01', region_code_id=7)

    def tearDown(self):
        cache.clear()

    def switches(self, **levels):
        from main.models import SiteSettings
        SiteSettings(**levels).save()
        cache.clear()


class EloLeaderboardQueryTests(_EloSurfaceData):
    def ids(self, board):
        return [r['player_id'] for r in board['rows']]

    def test_board_defaults_to_michigan(self):
        from main import elo
        from main.elo_queries import Board, leaderboard
        b = Board()
        self.assertEqual((b.region, b.region_id), ('mi', MICHIGAN_REGION_CODE))
        self.assertEqual(b.min_sets, elo.PROVISIONAL_SETS)
        self.assertEqual(b.active_days, 365)
        self.assertEqual(Board.from_params({}), b)
        rows = leaderboard(min_sets=0, active_days=0)['rows']
        self.assertEqual(set(r['player_id'] for r in rows), {self.m1.id, self.m2.id, self.m3.id})
        self.assertEqual([r['rank'] for r in rows], [1, 2, 3])
        self.assertEqual(rows[0]['player_id'], self.m1.id)

    def test_running_season_reads_current_ratings_not_a_future_date(self):
        from main.elo_queries import Board, leaderboard
        today = _dt.date.today()
        running = PRSeason.objects.create(name='Running', start_date=today, end_date=today + _dt.timedelta(days=200),
                                          region_code_id=MICHIGAN_REGION_CODE)
        done = PRSeason.objects.create(name='Done', start_date=today - _dt.timedelta(days=400),
                                       end_date=today - _dt.timedelta(days=60), region_code_id=MICHIGAN_REGION_CODE)
        self.assertEqual(Board(season_id=running.id).as_of(), (None, None))
        self.assertEqual(Board(year=today.year).as_of(), (None, None))
        self.assertEqual(Board(season_id=done.id).as_of(), (done.end_date, 'end of Done'))
        self.assertEqual(self.ids(leaderboard(season_id=running.id)), self.ids(leaderboard()))

    def test_region_filters(self):
        from main.elo_queries import leaderboard
        self.assertEqual(set(self.ids(leaderboard(region='all', min_sets=0, active_days=0))),
                         {101, 102, 103, 104, 105})
        self.assertEqual(self.ids(leaderboard(region='10', min_sets=0, active_days=0)), [104])

    def test_min_sets_and_active_filters(self):
        from main.elo_queries import leaderboard
        # Only m1 (14 sets) and m2 (13) reach 10 sets; m3 played only 500 days ago.
        self.assertEqual(set(self.ids(leaderboard(min_sets=10, active_days=0))), {101, 102})
        self.assertEqual(set(self.ids(leaderboard(min_sets=0, active_days=365))), {101, 102})
        self.assertEqual(set(self.ids(leaderboard(min_sets=0, active_days=0))), {101, 102, 103})

    def test_search_keeps_true_rank(self):
        from main.elo_queries import leaderboard
        board = leaderboard(min_sets=0, active_days=0, search='two')
        self.assertEqual(self.ids(board), [102])
        full = leaderboard(min_sets=0, active_days=0)
        self.assertEqual(board['rows'][0]['rank'], [r['rank'] for r in full['rows'] if r['player_id'] == 102][0])

    def test_row_fields_match_player_rating(self):
        from main.elo_queries import leaderboard
        from main.models import PlayerRating
        row = leaderboard(min_sets=0, active_days=0)['rows'][0]
        pr = PlayerRating.objects.get(pk=row['player_id'])
        self.assertEqual(row['rating'], round(pr.rating, 1))
        self.assertEqual((row['wins'], row['losses'], row['sets']), (pr.wins, pr.losses, pr.sets_played))
        self.assertEqual(row['last_active'], self.recent_date)
        self.assertFalse(row['provisional'])
        self.assertGreater(row['trend'], 0)  # m1 won all twelve recent sets

    def test_as_of_season_equals_snapshot(self):
        from main import elo
        from main.elo_queries import leaderboard
        end = self.old_date + _dt.timedelta(days=1)
        season = PRSeason.objects.create(name='Old season', start_date=self.old_date - _dt.timedelta(days=10),
                                         end_date=end, region_code_id=MICHIGAN_REGION_CODE)
        board = leaderboard(region='all', season_id=season.id, min_sets=0, active_days=0)
        self.assertEqual(board['as_of'], end)
        snap = elo.snapshot_ratings([end])[end]
        self.assertEqual({r['player_id']: r['rating'] for r in board['rows']},
                         {pid: round(v[0], 1) for pid, v in snap.items()})
        m1 = [r for r in board['rows'] if r['player_id'] == 101][0]
        self.assertEqual((m1['wins'], m1['losses'], m1['sets']), (2, 1, 3))  # recent sets not counted yet
        self.assertEqual(m1['last_active'], self.old_date)

    def test_as_of_year_end(self):
        from main.elo_queries import leaderboard
        board = leaderboard(region='all', year=self.old_date.year - 1, min_sets=0, active_days=0)
        self.assertEqual(board['rows'], [])
        board = leaderboard(region='all', year=self.old_date.year, min_sets=0, active_days=0)
        self.assertIn(101, self.ids(board))

    def test_player_board_rank(self):
        from main.elo_queries import player_board_rank
        self.assertEqual(player_board_rank(101), 1)
        self.assertIsNone(player_board_rank(103))  # inactive and provisional
        self.assertIsNone(player_board_rank(104))  # not Michigan


class EloInsightQueryTests(_EloSurfaceData):
    def test_movers_sign(self):
        from main.elo_queries import top_movers
        movers = top_movers(days=90, region='mi', min_sets=0)
        self.assertEqual([m['player_id'] for m in movers['up']], [101])
        self.assertEqual([m['player_id'] for m in movers['down']], [102])
        self.assertGreater(movers['up'][0]['delta'], 0)
        self.assertLess(movers['down'][0]['delta'], 0)
        # A window ending before the recent event has no Michigan movement from it.
        early = top_movers(days=90, region='mi', min_sets=0, end=self.recent_date - _dt.timedelta(days=1))
        self.assertEqual(early, {'up': [], 'down': []})

    def test_biggest_upset_is_lowest_winner_expectation(self):
        from main.elo_queries import biggest_upsets
        from main.models import SetRating
        upsets = biggest_upsets(limit=50, region='all')
        probs = [u['winner_expected'] for u in upsets]
        self.assertEqual(probs, sorted(probs))
        worst = min(
            (sr.player1_expected if sr.set.winner_id == sr.set.player1_id else 1 - sr.player1_expected)
            for sr in SetRating.objects.select_related('set'))
        self.assertAlmostEqual(upsets[0]['winner_expected'], round(worst, 3))

    def test_event_gains(self):
        from main.elo_queries import biggest_event_gains
        gains = biggest_event_gains(limit=5, region='all', established_only=False)
        self.assertEqual((gains[0]['player_id'], gains[0]['tournament_id']), (101, 2))
        self.assertAlmostEqual(gains[0]['after'] - gains[0]['before'], gains[0]['gain'], places=0)
        # Established only: m1's first 10 sets are 3 old + 7 recent, so 5 recent sets count.
        est = biggest_event_gains(limit=5, region='mi')
        self.assertEqual((est[0]['player_id'], est[0]['sets']), (101, 5))

    def test_distribution_counts_every_player(self):
        from main.elo_queries import rating_distribution
        bins = rating_distribution(region='all', min_sets=0, active_days=0)
        self.assertEqual(sum(b['count'] for b in bins), 5)
        self.assertTrue(all(b['hi'] - b['lo'] == 100 for b in bins))

    def test_elo_vs_pr_orders_by_rank_and_correlates(self):
        from main.elo_queries import elo_vs_pr
        season = PRSeason.objects.create(name='S', start_date=self.old_date, end_date=_dt.date.today(),
                                         region_code_id=MICHIGAN_REGION_CODE, is_active=True)
        for pid, rank in ((102, 'HM'), (101, '1'), (103, '10'), (104, '2')):
            PRSeasonResult.objects.create(player_id=pid, pr_season=season, rank=rank)
        out = elo_vs_pr()
        self.assertEqual(out['season'], season)
        self.assertEqual([r['pr_rank'] for r in out['rows']], ['1', '2', '10', 'HM'])
        self.assertIsNone(out['rows'][-1]['elo_rank'])
        self.assertEqual(out['compared'], 3)
        self.assertEqual(out['rows'][0]['elo_rank'], 1)
        self.assertIsNotNone(out['spearman'])

    def test_h2h_prediction(self):
        from main.elo_queries import h2h_prediction
        p = h2h_prediction(101, 102)
        self.assertEqual(p['p1_pct'] + p['p2_pct'], 100)
        self.assertGreater(p['p1_pct'], 50)
        self.assertIsNone(h2h_prediction(101, 999))


class EloPageAccessTests(_EloSurfaceData):
    URLS = ('/elo/', '/elo/player/101/chart/', '/player/101/elo/tile/', '/player/101/elo/',
            '/analytics/tab/elo/')

    def test_404_when_switches_off(self):
        for url in self.URLS:
            self.assertEqual(self.client.get(url).status_code, 404, url)

    def test_login_level_redirects_anonymous(self):
        self.switches(elo_page='login')
        resp = self.client.get('/elo/')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('next=', resp['Location'])
        User = get_user_model()
        User.objects.create_user('viewer', password='x')
        self.client.login(username='viewer', password='x')
        self.assertEqual(self.client.get('/elo/').status_code, 200)

    def test_all_render_when_public(self):
        self.switches(elo_page='public', elo_player_tile='public', elo_player_tab='public', elo_analytics='public')
        for url in self.URLS:
            self.assertEqual(self.client.get(url).status_code, 200, url)


class EloPageRenderTests(_EloSurfaceData):
    def setUp(self):
        super().setUp()
        self.switches(elo_page='public', elo_player_tile='public', elo_player_tab='public', elo_analytics='public')

    def test_tile_with_and_without_rating(self):
        from main.models import PlayerRating
        html = self.client.get('/player/101/elo/tile/').content.decode()
        self.assertIn(str(round(PlayerRating.objects.get(pk=101).rating)), html)
        self.assertIn('MI #1', html)
        self.assertIn('href="/elo/"', html)
        self.assertIn('<polyline', html)
        html = self.client.get('/player/103/elo/tile/').content.decode()
        self.assertIn('Provisional', html)
        nobody = Player.objects.create(id=999, name='Unrated')
        resp = self.client.get(f'/player/{nobody.id}/elo/tile/')
        self.assertEqual((resp.status_code, resp.content.decode().strip()), (200, ''))

    def test_tile_hides_leaderboard_link_when_page_off(self):
        self.switches(elo_player_tile='public')
        html = self.client.get('/player/101/elo/tile/').content.decode()
        self.assertNotIn('href="/elo/"', html)

    def test_tab_with_and_without_rating(self):
        html = self.client.get('/player/101/elo/').content.decode()
        self.assertIn('Rating over time', html)
        self.assertIn('elo-player-data', html)
        self.assertIn('href="/player/102/"', html)  # opponent link in the set rows
        nobody = Player.objects.create(id=999, name='Unrated')
        html = self.client.get(f'/player/{nobody.id}/elo/').content.decode()
        self.assertIn('No Elo rating yet', html)
        self.assertEqual(self.client.get('/player/424242/elo/').status_code, 404)

    def test_leaderboard_page_and_htmx_board(self):
        html = self.client.get('/elo/').content.decode()
        self.assertIn('Elo Ratings', html)
        self.assertIn('Mone', html)
        self.assertNotIn('Visitor', html.split('id="elo-board"')[1].split('elo-side')[0])
        self.assertIn('How Elo works here', html)
        resp = self.client.get('/elo/?region=all&min_sets=0&active=0&sort=name&dir=asc',
                               HTTP_HX_REQUEST='true', HTTP_HX_TARGET='elo-board')
        body = resp.content.decode()
        self.assertNotIn('<html', body)
        self.assertIn('hx-swap-oob="true"', body)  # movers panel follows the filters
        order = [body.index(n) for n in ('Mone', 'Mthree', 'Mtwo', 'Nobody', 'Visitor')]
        self.assertEqual(order, sorted(order))

    def test_leaderboard_bad_params_fall_back(self):
        resp = self.client.get('/elo/?region=<x>&min_sets=abc&active=-5&season=zz&sort=nope&page=99')
        self.assertEqual(resp.status_code, 200)

    def test_analytics_elo_tab(self):
        PRSeason.objects.create(name='S', start_date=self.old_date, end_date=_dt.date.today(),
                                region_code_id=MICHIGAN_REGION_CODE, is_active=True)
        html = self.client.get('/analytics/tab/elo/').content.decode()
        for text in ('Rating distribution', 'Elo rank vs PR rank', 'Biggest upsets', 'Biggest single-event gains'):
            self.assertIn(text, html)
        shell = self.client.get('/analytics/?tab=elo').content.decode()
        self.assertIn('id="btn-elo"', shell)
        self.assertIn('hx-get="/analytics/tab/elo/"', shell)

    def test_h2h_shows_elo_only_when_on(self):
        html = self.client.get('/analytics/tab/h2h/?p1=101&p2=102').content.decode()
        self.assertIn('id="h2h-elo"', html)
        self.switches()
        html = self.client.get('/analytics/tab/h2h/?p1=101&p2=102').content.decode()
        self.assertNotIn('id="h2h-elo"', html)
        shell = self.client.get('/analytics/?tab=elo').content.decode()
        self.assertNotIn('id="btn-elo"', shell)


class AnalyticsAccessTests(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    def test_analytics_follows_access_level(self):
        from main.models import SiteSettings
        self.assertEqual(self.client.get('/analytics/').status_code, 200)
        SiteSettings(analytics_access='login').save()
        for url in ('/analytics/', '/analytics/tab/records/', '/analytics/tab/pr/', '/analytics/tab/h2h/'):
            self.assertEqual(self.client.get(url).status_code, 302, url)
        SiteSettings(analytics_access='off').save()
        self.assertEqual(self.client.get('/analytics/').status_code, 404)


# --- Viewer accounts (django-allauth) -----------------------------------------------

from django.urls import include as _acct_include, path as _acct_path
from django.test import override_settings as _acct_override


def _acct_gated_view(request):
    return HttpResponse('gated content')


def _acct_gated_urls():
    from main.site_settings import feature_required
    return [
        _acct_path('gated-feature/', feature_required('replays_public')(_acct_gated_view)),
        _acct_path('', _acct_include('melee.urls')),
    ]


class _AccountTestUrls:
    """URLconf: one 'login'-level feature view on top of the real site."""
    urlpatterns = _acct_gated_urls()


class AccountTestBase(TestCase):
    password = 'Sup3r-Secret-pw!'

    def setUp(self):
        cache.clear()   # allauth rate limits and the site settings both live in the cache
        self.User = get_user_model()

    def _make_user(self, username='viewer', email='viewer@example.com', **extra):
        from allauth.account.models import EmailAddress
        user = self.User.objects.create_user(username, email, self.password, **extra)
        EmailAddress.objects.create(user=user, email=email, primary=True, verified=True)
        return user

    def _signup(self, **overrides):
        data = {'username': 'newbie', 'email': 'newbie@example.com',
                'password1': self.password, 'password2': self.password}
        data.update(overrides)
        return self.client.post(reverse('account_signup'), data)

    def _settings(self, **levels):
        from main.models import SiteSettings
        s, _ = SiteSettings.objects.get_or_create(pk=1)
        for k, v in levels.items():
            setattr(s, k, v)
        s.save()
        cache.clear()


class AccountLoginTests(AccountTestBase):
    def test_signup_is_closed(self):
        before = self.User.objects.count()
        resp = self.client.get(reverse('account_signup'))
        self.assertContains(resp, 'New accounts are closed')
        self.assertNotContains(resp, 'name="password1"')
        # Valid data, posted straight to the address: no user, no email row, not logged in.
        resp = self._signup()
        self.assertContains(resp, 'New accounts are closed')
        self.assertTemplateUsed(resp, 'account/signup_closed.html')
        self.assertEqual(self.User.objects.count(), before)
        self.assertFalse(self.User.objects.filter(username='newbie').exists())
        from allauth.account.models import EmailAddress
        self.assertFalse(EmailAddress.objects.exists())
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_the_signup_test_data_is_valid(self):
        # Guards the test above: with sign-up open, the same post does make a user.
        with _mock.patch('main.adapters.ClosedSignupAdapter.is_open_for_signup', return_value=True):
            self.assertEqual(self._signup().status_code, 302)
        self.assertTrue(self.User.objects.filter(username='newbie').exists())

    def test_no_page_offers_signup(self):
        for url in ('/', reverse('account_login'), reverse('account_signup'), reverse('account_reset_password')):
            html = self.client.get(url).content.decode().lower()
            for text in ('/accounts/signup/', 'sign up', 'free account'):
                self.assertNotIn(text, html, url)

    def test_profile_is_made_on_first_access(self):
        from main.accounts import get_profile
        from main.models import UserProfile
        user = self._make_user()
        self.assertFalse(UserProfile.objects.filter(user=user).exists())
        profile = get_profile(user)
        self.assertEqual(profile.user, user)
        self.assertEqual(get_profile(user).pk, profile.pk)    # made once
        # The account page also creates it.
        other = self._make_user('other', 'other@example.com')
        self.client.force_login(other)
        self.client.get(reverse('account_profile'))
        self.assertTrue(UserProfile.objects.filter(user=other).exists())

    def test_user_made_by_staff_in_admin_can_log_in(self):
        self.client.force_login(self.User.objects.create_superuser('boss', 'boss@example.com', self.password))
        data = {'username': 'organizer', 'password1': self.password, 'password2': self.password,
                'usable_password': 'true',
                'profile-TOTAL_FORMS': '1', 'profile-INITIAL_FORMS': '0', 'profile-0-player': ''}
        self.client.post('/admin/auth/user/add/', data)
        self.assertTrue(self.User.objects.filter(username='organizer').exists())
        self.client.logout()
        resp = self.client.post(reverse('account_login'), {'login': 'organizer', 'password': self.password})
        self.assertEqual(resp.status_code, 302)
        self.assertIn('_auth_user_id', self.client.session)

    @_override_settings(ALLAUTH_TRUSTED_CLIENT_IP_HEADER='X-Real-IP')
    def test_login_works_behind_nginx_unix_socket(self):
        # gunicorn on a unix socket has no REMOTE_ADDR; nginx sends X-Real-IP instead.
        self._make_user()
        behind_nginx = {'REMOTE_ADDR': '', 'HTTP_X_REAL_IP': '203.0.113.9'}
        url = reverse('account_login')
        wrong = self.client.post(url, {'login': 'viewer', 'password': 'nope'}, **behind_nginx)
        self.assertContains(wrong, 'not correct')
        right = self.client.post(url, {'login': 'viewer', 'password': self.password}, **behind_nginx)
        self.assertEqual(right.status_code, 302)

    def test_login_by_username_and_by_email(self):
        self._make_user()
        for login in ('viewer', 'viewer@example.com'):
            with self.subTest(login=login):
                resp = self.client.post(reverse('account_login'), {'login': login, 'password': self.password})
                self.assertEqual(resp.status_code, 302)
                self.assertIn('_auth_user_id', self.client.session)
                self.client.logout()

    def test_wrong_password_does_not_log_in(self):
        self._make_user()
        resp = self.client.post(reverse('account_login'), {'login': 'viewer', 'password': 'nope'})
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_next_redirect_and_unsafe_next_ignored(self):
        self._make_user()
        resp = self.client.post(reverse('account_login') + '?next=/tournaments',
                                {'login': 'viewer', 'password': self.password, 'next': '/tournaments'})
        self.assertRedirects(resp, '/tournaments', fetch_redirect_response=False)
        self.client.logout()
        resp = self.client.post(reverse('account_login'),
                                {'login': 'viewer', 'password': self.password, 'next': 'https://evil.example/'})
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn('evil.example', resp['Location'])

    def test_logout_needs_post_and_goes_home(self):
        user = self._make_user()
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse('account_logout')).status_code, 200)   # confirm page
        self.assertIn('_auth_user_id', self.client.session)
        resp = self.client.post(reverse('account_logout'))
        self.assertRedirects(resp, '/', fetch_redirect_response=False)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_password_reset_page_says_ask_an_admin_without_email(self):
        resp = self.client.get(reverse('account_reset_password'))
        self.assertContains(resp, 'contact a site admin')


@_acct_override(ROOT_URLCONF=_AccountTestUrls)
class AccountFeatureGateTests(AccountTestBase):
    def test_login_level_feature_sends_anonymous_to_login_and_back(self):
        self._settings(replays_public='login')
        resp = self.client.get('/gated-feature/')
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp['Location'].startswith('/accounts/login/'))
        self.assertIn('next=/gated-feature/', resp['Location'])
        login_page = self.client.get(resp['Location'])
        self.assertContains(login_page, 'value="/gated-feature/"')     # next carried in the form
        self._make_user()
        resp = self.client.post(resp['Location'], {'login': 'viewer', 'password': self.password,
                                                   'next': '/gated-feature/'})
        self.assertRedirects(resp, '/gated-feature/', fetch_redirect_response=False)
        self.assertContains(self.client.get('/gated-feature/'), 'gated content')

    def test_htmx_request_gets_hx_redirect_to_allauth_login(self):
        self._settings(replays_public='login')
        resp = self.client.get('/gated-feature/', HTTP_HX_REQUEST='true',
                               HTTP_HX_CURRENT_URL='http://testserver/player/5/?tab=replays')
        self.assertTrue(resp['HX-Redirect'].startswith('/accounts/login/?next='))

    def test_login_teaser_points_back_to_current_page(self):
        from django.contrib.auth.models import AnonymousUser
        from main.context_processors import site_features
        self._settings(replays_public='login')
        tpl = Template("{% load account_extras %}{% if feature_locks.replays_public %}"
                       "{% include 'main/partials/login_teaser.html' with message='Log in to watch replays' %}"
                       "{% endif %}|{% login_url_next %}|{% login_url_next '/replays/' %}")
        request = RequestFactory().get('/player/5/', {'tab': 'replays'})
        request.user = AnonymousUser()
        out = tpl.render(Context({'request': request, **site_features(request)}))
        self.assertIn('Log in to watch replays', out)
        self.assertIn('/accounts/login/?next=%2Fplayer%2F5%2F%3Ftab%3Dreplays', out)
        self.assertNotIn('/accounts/signup/', out)
        self.assertIn('|/accounts/login/?next=%2Freplays%2F', out)
        # In an HTMX fragment, next is the page in the address bar.
        request = RequestFactory().get('/player/5/replays/', HTTP_HX_REQUEST='true',
                                       HTTP_HX_CURRENT_URL='http://testserver/player/5/?tab=replays')
        request.user = AnonymousUser()
        out = Template('{% load account_extras %}{% login_url_next %}').render(Context({'request': request}))
        self.assertEqual(out, '/accounts/login/?next=%2Fplayer%2F5%2F%3Ftab%3Dreplays')


class AccountAdminPagesTests(AccountTestBase):
    PAGES = ('/pr-table/', '/tournament_form', '/join_duplicate', '/seasons/')

    def test_anonymous_sent_to_allauth_login(self):
        for url in self.PAGES:
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 302)
                self.assertTrue(resp['Location'].startswith('/accounts/login/?next='))

    def test_plain_user_refused_without_a_loop(self):
        self.client.force_login(self._make_user())
        for url in self.PAGES:
            with self.subTest(url=url):
                resp = self.client.get(url, follow=True)
                self.assertEqual(resp.status_code, 403)
                self.assertEqual(resp.redirect_chain, [])

    def test_ask_tom_still_superuser_only(self):
        self.client.force_login(self._make_user())
        self.assertEqual(self.client.get(reverse('ask_tom')).status_code, 403)

    def test_superuser_allowed_and_can_log_in_either_way(self):
        admin = self.User.objects.create_superuser('boss', 'boss@example.com', self.password)
        resp = self.client.post(reverse('account_login'), {'login': 'boss', 'password': self.password})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.client.get('/pr-table/').status_code, 200)
        self.client.logout()
        resp = self.client.post('/admin/login/', {'username': 'boss', 'password': self.password,
                                                  'next': '/admin/'})
        self.assertRedirects(resp, '/admin/', fetch_redirect_response=False)
        self.assertEqual(self.client.get('/admin/auth/user/').status_code, 200)
        self.assertEqual(self.client.get(f'/admin/auth/user/{admin.pk}/change/').status_code, 200)

    def test_plain_user_at_admin_gets_admin_login_not_a_loop(self):
        self.client.force_login(self._make_user())
        resp = self.client.get('/admin/', follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.request['PATH_INFO'], '/admin/login/')


class AccountNavTests(AccountTestBase):
    def test_anonymous_sees_login_but_no_signup_or_admin(self):
        resp = self.client.get('/')
        self.assertContains(resp, 'id="nav-login"')
        self.assertNotContains(resp, 'id="nav-signup"')
        self.assertNotContains(resp, 'id="nav-admin"')

    def test_plain_user_sees_account_menu_not_admin(self):
        self.client.force_login(self._make_user())
        resp = self.client.get('/')
        self.assertContains(resp, 'id="nav-user"')
        self.assertContains(resp, 'My account')
        self.assertNotContains(resp, 'id="nav-admin"')
        self.assertNotContains(resp, 'Site Switches')
        self.assertNotContains(resp, 'id="nav-login"')

    def test_superuser_sees_admin_button_and_switches(self):
        self.client.force_login(self.User.objects.create_superuser('boss', 'b@example.com', 'pw'))
        resp = self.client.get('/')
        self.assertContains(resp, 'id="nav-admin"')
        self.assertContains(resp, 'Site Switches')
        self.assertContains(resp, 'id="nav-user"')


class AccountPageTests(AccountTestBase):
    def test_account_page_needs_login(self):
        resp = self.client.get(reverse('account_profile'))
        self.assertTrue(resp['Location'].startswith('/accounts/login/?next=/accounts/profile/'))

    def test_account_page_shows_usage_and_limits(self):
        from main.site_settings import use_quota
        self._settings(replay_daily_game_limit=20, replay_daily_download_limit=0)
        user = self._make_user()
        for _ in range(3):
            use_quota(user, 'replay_games')
        self.client.force_login(user)
        resp = self.client.get(reverse('account_profile'))
        self.assertContains(resp, 'viewer@example.com')
        usage = {row['key']: row for row in resp.context['usage']}
        self.assertEqual((usage['replay_games']['used'], usage['replay_games']['limit']), (3, 20))
        self.assertEqual(usage['replay_games']['remaining'], 17)
        self.assertIsNone(usage['replay_downloads']['limit'])     # 0 means no limit
        self.assertContains(resp, 'No limit')
        self.assertContains(resp, 'None yet')                     # no linked player

    def test_account_page_shows_linked_player(self):
        from main.accounts import get_profile
        user = self._make_user()
        player = Player.objects.create(id=4242, name='Linked Guy')
        profile = get_profile(user)
        profile.player = player
        profile.save()
        self.client.force_login(user)
        resp = self.client.get(reverse('account_profile'))
        self.assertContains(resp, 'Linked Guy')
        self.assertContains(resp, reverse('player_detail', args=[player.id]))

    def test_delete_account(self):
        from main.models import DailyUsage, UserProfile
        from main.site_settings import use_quota
        user = self._make_user()
        use_quota(user, 'replay_games')
        self.client.force_login(user)
        self.client.get(reverse('account_profile'))
        # Wrong password, or no confirmation tick: nothing happens.
        resp = self.client.post(reverse('account_delete'), {'password': 'wrong', 'confirm': 'on'})
        self.assertEqual(resp.status_code, 200)
        resp = self.client.post(reverse('account_delete'), {'password': self.password})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(self.User.objects.filter(pk=user.pk).exists())
        resp = self.client.post(reverse('account_delete'), {'password': self.password, 'confirm': 'on'})
        self.assertRedirects(resp, '/', fetch_redirect_response=False)
        self.assertFalse(self.User.objects.filter(pk=user.pk).exists())
        self.assertFalse(UserProfile.objects.filter(user_id=user.pk).exists())
        self.assertFalse(DailyUsage.objects.filter(user_id=user.pk).exists())
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_staff_cannot_self_delete_here(self):
        staff = self._make_user('staffer', 'staff@example.com', is_staff=True)
        self.client.force_login(staff)
        resp = self.client.post(reverse('account_delete'), {'password': self.password, 'confirm': 'on'})
        self.assertContains(resp, "be deleted here")
        self.assertTrue(self.User.objects.filter(pk=staff.pk).exists())

    def test_user_admin_lists_filters_and_shows_profile(self):
        self.client.force_login(self.User.objects.create_superuser('boss', 'b@example.com', 'pw'))
        viewer = self._make_user()
        resp = self.client.get('/admin/auth/user/', {'is_staff__exact': '0', 'q': 'viewer'})
        self.assertContains(resp, 'viewer@example.com')
        resp = self.client.get('/admin/auth/user/', {'has_player': 'yes'})
        self.assertEqual(resp.status_code, 200)
        resp = self.client.get(f'/admin/auth/user/{viewer.pk}/change/')
        self.assertContains(resp, 'Tournament Organizers')
        self.assertContains(resp, 'this is me')


# --- Replay backend: archive, matching, ingest, upload -------------------------------

import io as _io
import json as _json


# --- Replay viewer and pages (main/views_replays.py) ---------------------------------

import gzip as _gzip
import io as _io
import os as _os
import shutil as _shutil
import tempfile as _tempfile
import zipfile as _zipfile
from unittest import mock as _mock

from main.replays import archive as _archive
from main.replays import matching as _matching
from main.replays import storage as _storage


def _fake_slp(spec):
    """A file that passes the Slippi header check; the JSON after it drives the fake analyser."""
    return _archive.SLP_HEADER + _json.dumps(spec).encode()


def _fake_analyze(paths, *args, **kwargs):
    out = {}
    for path in paths:
        with open(path, 'rb') as f:
            raw = f.read()[len(_archive.SLP_HEADER):]
        try:
            spec = _json.loads(raw)
        except ValueError:
            out[path] = {'path': path, 'ok': False, 'error': 'bad file'}
            continue
        win = spec['winner']
        out[path] = {
            'path': path, 'ok': True, 'stats_version': 1,
            'settings': {'stage_id': spec.get('stage', 31), 'slp_version': '3.17.0',
                         'players': [{'port': p, 'character_id': c, 'costume': 0, 'display_name': n, 'nametag': '',
                                      'connect_code': ''} for p, c, n in spec['players']]},
            'metadata': {'start_at': '2026-12-11T00:44:12.585Z', 'last_frame': 4000},
            'game_end': {'method': 2, 'lras_port': None, 'placements': [], 'winner_port': win},
            'duration_frames': 4039,
            'players': [{'port': p, 'won': p == win, 'stocks_remaining': 2 if p == win else 0,
                         'kills': 4 if p == win else 2, 'l_cancel_success': 5, 'l_cancel_fail': 1}
                        for p, c, n in spec['players']],
            'stats': {'overall': [], 'stocks': [], 'conversions': []},
            'highlights': [{'type': 'kill', 'port': win, 'start_frame': 100, 'end_frame': 200, 'label': 'x',
                            'kill': True}],
        }
    return out


def _zip_bytes(entries, compression=_zipfile.ZIP_DEFLATED):
    buf = _io.BytesIO()
    with _zipfile.ZipFile(buf, 'w', compression) as z:
        for name, data in entries:
            z.writestr(name, data)
    return buf.getvalue()


def _set_zip(games):
    """games: [(file name, spec or raw text)]"""
    return _zip_bytes([(n, _fake_slp(s) if isinstance(s, dict) else s) for n, s in games])


class ReplayNormAndRoundTests(SimpleTestCase):
    def test_norm(self):
        n = _matching.norm
        self.assertEqual(n('Team | Keaton'), 'keaton')
        self.assertEqual(n('Walrus (#20, SSBM Rank 2025)'), 'walrus')
        self.assertEqual(n('Ｎｅｇａｔ！ｖｅ'), 'negatve')
        self.assertEqual(n('emergency broadcast'), 'emergencybroadcast')
        self.assertEqual(n(None), '')

    def test_round_codes(self):
        rc = _matching.round_code
        self.assertEqual(rc('Winners Round 1'), 'WR1')
        self.assertEqual(rc('Losers Round 5'), 'LR5')
        self.assertEqual(rc('Winners Quarter-Final'), 'WQF')
        self.assertEqual(rc('Losers Semi-Final'), 'LSF')
        self.assertEqual(rc('Winners Final'), 'WF')
        self.assertEqual(rc('Grand Final Reset'), 'GF')

    def test_set_and_game_names(self):
        p = _archive.parse_set_title('Melee Singles WSF - Keaton (Marth) vs Walrus (Sheik)')
        self.assertEqual((p['bracket'], p['round'], p['p1_tag'], p['p2_chars']),
                         ('Melee Singles', 'WSF', 'Keaton', 'Sheik'))
        self.assertEqual(_archive.parse_set_title('AM Bracket LR1 - a b (DK, Falcon) vs c (Fox)')['p1_chars'],
                         'DK, Falcon')
        self.assertIsNone(_archive.parse_set_title('random folder'))
        g = _archive.parse_game_name("2 - Keaton (Marth), TrevMoney (Falco) - Pokémon Stadium.slp")
        self.assertEqual((g['number'], g['tag_b'], g['chars_b']), (2, 'TrevMoney', 'Falco'))
        self.assertEqual(_matching.char_ids('DK, Falcon'), {1, 0})
        self.assertTrue(_matching.is_side_bracket_name('AM Bracket'))
        self.assertTrue(_matching.is_side_bracket_name('Redemption Bracket'))
        self.assertFalse(_matching.is_side_bracket_name('Melee Singles'))


class ReplayMatcherTests(SimpleTestCase):
    def site(self):
        S = _matching.SiteSet
        return [S(1, 'Winners Semi-Final', 10, 'Walrus', 11, 'Keaton', 1, 2),
                S(2, 'Losers Round 1', 12, 'Soph', 13, 'Baron', 2, 0),
                S(3, 'Winners Round 1', 11, 'Keaton', 14, 'TrevMoney', 2, 0)]

    def test_exact_and_swapped(self):
        C = _matching.Candidate
        m, learned = _matching.match_sets([C('a', 'Melee Singles', 'WSF', 'Keaton', 'Walrus'),
                                           C('b', 'Melee Singles', 'WR1', 'Keaton', 'TrevMoney')], self.site())
        self.assertEqual(m['a'].site_set.id, 1)
        self.assertTrue(m['a'].flipped)
        self.assertEqual((m['a'].player1_id, m['a'].player2_id), (11, 10))
        self.assertEqual(m['a'].site_score(), (2, 1))
        self.assertFalse(m['b'].flipped)
        self.assertEqual(m['b'].step, 0)
        self.assertEqual(learned, [])

    def test_alias_pass_finds_renamed_player(self):
        C = _matching.Candidate
        m, learned = _matching.match_sets([C('x', 'Melee Singles', 'LR1', 'FalcoYaoi', 'Baron')], self.site())
        self.assertEqual(m['x'].site_set.id, 2)
        self.assertEqual(m['x'].step, 1)
        self.assertEqual(learned, [('falcoyaoi', 'FalcoYaoi', 12)])
        # Known alias: matched on the first pass.
        m, learned = _matching.match_sets([C('x', 'Melee Singles', 'LR1', 'FalcoYaoi', 'Baron')], self.site(),
                                          aliases={'falcoyaoi': {12}})
        self.assertEqual(m['x'].step, 0)
        self.assertEqual(learned, [])

    def test_wrong_round_or_taken_set_not_matched(self):
        C = _matching.Candidate
        m, _ = _matching.match_sets([C('x', 'Melee Singles', 'LR2', 'Soph', 'Baron')], self.site())
        self.assertEqual(m, {})
        m, _ = _matching.match_sets([C('x', 'Melee Singles', 'LR1', 'Soph', 'Baron')], self.site(), used_set_ids={2})
        self.assertEqual(m, {})

    def test_side_brackets(self):
        C = _matching.Candidate
        cands = [C('a', 'Melee Singles', 'WSF', 'Keaton', 'Walrus'),
                 C('b', 'AM Bracket', 'LR1', 'Foo', 'Bar'),
                 C('c', 'Low Tier Bracket', 'WR1', 'Keaton', 'Nobody')]
        matches, side, learned, main = _matching.classify(cands, self.site())
        self.assertEqual(set(matches), {'a'})
        self.assertEqual(side, {'b', 'c'})   # a keyword; and a bracket with no exact match
        self.assertEqual(main, {'Melee Singles'})

    def test_score_mismatch(self):
        from main.replays.ingest import plan_is_good
        wins = _matching.score_from_games([(1, {1: 0, 2: 1}), (2, {1: 0, 2: 1}), (2, {1: 0, 2: 1})])
        self.assertEqual(wins, [1, 2])
        self.assertTrue(plan_is_good({'status': 'auto', 'site_score': (1, 2), 'score': wins}))
        self.assertFalse(plan_is_good({'status': 'auto', 'site_score': (2, 1), 'score': wins}))
        self.assertFalse(plan_is_good({'status': 'unmatched', 'site_score': None, 'score': wins}))
        self.assertTrue(plan_is_good({'status': 'side', 'site_score': None, 'score': wins}))

    def test_port_mapping(self):
        mp = _matching.map_ports
        norms = ({'keaton'}, {'walrus'})
        chars = ({9}, {19})
        players = [{'port': 1, 'character_id': 19, 'display_name': 'Walrus'},
                   {'port': 4, 'character_id': 9, 'display_name': 'Keaton'}]
        self.assertEqual(mp(players, norms, chars), ({1: 1, 4: 0}, 'name'))
        # A display name cut to 15 characters still counts.
        long = [{'port': 1, 'character_id': 9, 'display_name': 'SHINOBININJAMAS'},
                {'port': 2, 'character_id': 19, 'display_name': ''}]
        self.assertEqual(mp(long, ({'shinobininjamaster4'}, {'x'}), chars), ({1: 0, 2: 1}, 'name'))
        nameless = [{'port': 1, 'character_id': 19, 'display_name': ''}, {'port': 2, 'character_id': 9}]
        info = _archive.parse_game_name('1 - Walrus (Sheik), Keaton (Marth) - Battlefield.slp')
        self.assertEqual(mp(nameless, norms, chars, info), ({1: 1, 2: 0}, 'filename'))
        self.assertEqual(mp(nameless, norms, chars), ({1: 1, 2: 0}, 'characters'))
        ditto = [{'port': 1, 'character_id': 9}, {'port': 2, 'character_id': 9}]
        self.assertEqual(mp(ditto, norms, ({9}, {9})), ({1: 0, 2: 1}, 'port-order'))


class ReplayArchiveSafetyTests(SimpleTestCase):
    def setUp(self):
        self.dir = _tempfile.mkdtemp()
        self.work = _os.path.join(self.dir, 'work')
        _os.makedirs(self.work)

    def tearDown(self):
        _shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, name, data):
        path = _os.path.join(self.dir, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def read(self, path, **kw):
        reader, gen = _archive.iter_sets(path, self.work, **kw)
        sets = []
        for s in gen:
            games = []
            for g in s.games:
                with open(g.path, 'rb') as f:
                    games.append((g.game_number, g.name, f.read()[:11]))
            sets.append((s.title, games))
        return sets, reader.report

    def test_nested_zips_enforcer_skipped_and_games_ordered(self):
        spec = {'players': [], 'winner': 1}
        inner = _set_zip([('2 - A (Fox), B (Falco) - Battlefield.slp', spec),
                          ('1 - A (Fox), B (Falco) - Final Destination.slp', spec),
                          ('notes.txt', 'hello')])
        path = self.write('export.zip', _zip_bytes([
            ('Event/enforcer.csv', 'player,flag\nsecret,1\n'),
            ('Event/Melee Singles WR1 - A (Fox) vs B (Falco).zip', inner)]))
        with _mock.patch.object(_zipfile.ZipFile, 'open', autospec=True, side_effect=_zipfile.ZipFile.open) as zopen:
            sets, report = self.read(path)
        opened = [getattr(c.args[1], 'filename', c.args[1]) for c in zopen.call_args_list]
        self.assertFalse(any('enforcer' in n for n in opened))
        self.assertEqual(len(sets), 1)
        title, games = sets[0]
        self.assertEqual(title, 'Melee Singles WR1 - A (Fox) vs B (Falco)')
        self.assertEqual([g[0] for g in games], [1, 2])
        self.assertTrue(games[0][1].startswith('1 - '))
        self.assertEqual(report.skipped_other, 2)   # enforcer.csv and notes.txt, never read
        self.assertEqual(report.skipped_bad, [])
        self.assertEqual(_os.listdir(self.work), [])  # scratch copies removed

    def test_traversal_names_refused(self):
        spec = {'players': [], 'winner': 1}
        path = self.write('x.zip', _zip_bytes([('../../evil.slp', _fake_slp(spec)),
                                               ('/abs/evil2.slp', _fake_slp(spec)),
                                               ('ok/1 - good.slp', _fake_slp(spec))]))
        sets, report = self.read(path)
        self.assertEqual([t for t, _g in sets], ['ok'])
        self.assertEqual(sorted(r for _n, r in report.skipped_bad), ['unsafe path', 'unsafe path'])
        self.assertFalse(_os.path.exists(_os.path.join(self.dir, '..', 'evil.slp')))

    def test_bad_header_refused(self):
        path = self.write('x.zip', _zip_bytes([('s/1 - a.slp', b'not a replay at all'),
                                               ('s/2 - b.slp', _fake_slp({'winner': 1}))]))
        sets, report = self.read(path)
        self.assertEqual(len(sets[0][1]), 1)
        self.assertIn('bad header', report.skipped_bad[0][1])

    def test_zip_bomb_ratio_refused(self):
        bomb = _archive.SLP_HEADER + b'\0' * (3 * 1024 * 1024)
        path = self.write('x.zip', _zip_bytes([('s/1 - bomb.slp', bomb)]))
        sets, report = self.read(path)
        self.assertEqual(sets, [])
        self.assertIn('ratio', report.skipped_bad[0][1])

    def test_size_limits_count_real_bytes(self):
        data = _fake_slp({'winner': 1, 'pad': 'x' * 5000})
        path = self.write('x.zip', _zip_bytes([('s/1 - a.slp', data)], compression=_zipfile.ZIP_STORED))
        with _mock.patch.object(_archive, 'MAX_SLP_BYTES', 1000):
            sets, report = self.read(path)
        self.assertEqual(sets, [])
        self.assertIn('larger than', report.skipped_bad[0][1])
        with _mock.patch.object(_archive, 'MAX_TOTAL_BYTES', 1000):
            with self.assertRaises(_archive.ArchiveError):
                self.read(path)
        with _mock.patch.object(_archive, 'MAX_ENTRIES', 0):
            with self.assertRaises(_archive.ArchiveError):
                self.read(path)

    def test_folder_of_loose_slp_and_set_zips(self):
        spec = {'winner': 1}
        folder = _os.path.join(self.dir, 'export')
        _os.makedirs(_os.path.join(folder, 'Melee Singles WF - A (Fox) vs B (Falco)'))
        with open(_os.path.join(folder, 'Melee Singles WF - A (Fox) vs B (Falco)', 'Game 1.slp'), 'wb') as f:
            f.write(_fake_slp(spec))
        with open(_os.path.join(folder, 'Melee Singles GF - A (Fox) vs C (Puff).zip'), 'wb') as f:
            f.write(_set_zip([('1 - x.slp', spec), ('2 - y.slp', spec)]))
        with open(_os.path.join(folder, 'readme.txt'), 'w') as f:
            f.write('x')
        sets, report = self.read(folder)
        self.assertEqual(sorted((t, len(g)) for t, g in sets),
                         [('Melee Singles GF - A (Fox) vs C (Puff)', 2), ('Melee Singles WF - A (Fox) vs B (Falco)', 1)])
        self.assertEqual(report.skipped_other, 1)

    def test_not_a_zip(self):
        path = self.write('x.zip', b'plain text')
        with self.assertRaises(_archive.ArchiveError):
            self.read(path)


class ReplayStorageTests(SimpleTestCase):
    def test_paths_and_gzip_roundtrip(self):
        import gzip
        root = _tempfile.mkdtemp()
        try:
            with self.settings(REPLAY_ROOT=root):
                sha = 'ab' * 32
                self.assertEqual(_storage.game_relpath(1710680, sha), f'1710680/{sha}.slp.gz')
                with self.assertRaises(ValueError):
                    _storage.game_relpath(1, '../x')
                with self.assertRaises(ValueError):
                    _storage.abspath('../outside')
                src = _os.path.join(root, 'g.slp')
                with open(src, 'wb') as f:
                    f.write(_fake_slp({'winner': 1}))
                rel, size = _storage.store_game(5, src, sha)
                self.assertEqual(_storage.abspath(rel), _os.path.join(_os.path.abspath(root), '5', f'{sha}.slp.gz'))
                with gzip.open(_storage.abspath(rel)) as f:
                    self.assertTrue(f.read().startswith(_archive.SLP_HEADER))
                self.assertEqual(_storage.store_game(5, src, sha), (rel, size))   # already there: no-op
        finally:
            _shutil.rmtree(root, ignore_errors=True)


class ReplayIngestTests(TestCase):
    """Ingest with the Node analyser mocked out."""

    def setUp(self):
        from main.models import Character, Stage
        self.root = _tempfile.mkdtemp()
        self.override = self.settings(REPLAY_ROOT=self.root)
        self.override.enable()
        self.t = make_tournament(500, name='Zams')
        self.keaton = Player.objects.create(name='Keaton')
        self.walrus = Player.objects.create(name='Walrus')
        self.soph = Player.objects.create(name='Soph')
        self.baron = Player.objects.create(name='Baron')
        # Site order differs from the replay's on purpose (Walrus first).
        self.wsf = Set.objects.create(id=9001, player1=self.walrus, player2=self.keaton, player1_score=1,
                                      player2_score=2, winner_id=self.keaton.id, tournament=self.t,
                                      location='Winners Semi-Final')
        self.lr1 = Set.objects.create(id=9002, player1=self.soph, player2=self.baron, player1_score=2,
                                      player2_score=0, winner_id=self.soph.id, tournament=self.t,
                                      location='Losers Round 1')
        self.spare = Set.objects.create(id=9003, player1=self.keaton, player2=self.baron, player1_score=2,
                                        player2_score=0, winner_id=self.keaton.id, tournament=self.t,
                                        location='Winners Round 1')
        for mid, name in ((9, 'Marth'), (19, 'Sheik'), (20, 'Falco'), (13, 'Pikachu'), (2, 'Fox')):
            Character.objects.create(name=name, melee_id=mid)
        Stage.objects.create(id=31, name='Battlefield', is_legal=True)
        Stage.objects.create(id=10, name='Mute City')
        kw = [(1, 9, 'Keaton'), (2, 19, 'Walrus')]
        fp = [(1, 20, 'FalcoYaoi'), (3, 13, 'Baron')]
        self.zip_path = _os.path.join(self.root, 'export.zip')
        with open(self.zip_path, 'wb') as f:
            f.write(_zip_bytes([
                ('enforcer.csv', 'private'),
                ('Melee Singles WSF - Keaton (Marth) vs Walrus (Sheik).zip', _set_zip([
                    ('1 - Keaton (Marth), Walrus (Sheik) - Battlefield.slp', {'players': kw, 'winner': 1}),
                    ('3 - Keaton (Marth), Walrus (Sheik) - Mute City.slp', {'players': kw, 'winner': 1, 'stage': 10}),
                    ('2 - Keaton (Marth), Walrus (Sheik) - Battlefield.slp', {'players': kw, 'winner': 2, 'n': 2}),
                ])),
                ('Melee Singles LR1 - FalcoYaoi (Falco) vs Baron (Pikachu).zip', _set_zip([
                    ('1 - FalcoYaoi (Falco), Baron (Pikachu) - Battlefield.slp', {'players': fp, 'winner': 1}),
                    ('2 - FalcoYaoi (Falco), Baron (Pikachu) - Battlefield.slp', {'players': fp, 'winner': 1, 'n': 2}),
                ])),
                ('AM Bracket LR1 - Keaton (Fox) vs Stranger (Fox).zip', _set_zip([
                    ('1 - Keaton (Fox), Stranger (Fox) - Battlefield.slp',
                     {'players': [(1, 2, 'Keaton'), (2, 2, 'Stranger')], 'winner': 2}),
                ])),
            ]))
        self.patch = _mock.patch('main.replays.ingest.analyze_paths', side_effect=_fake_analyze)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.override.disable()
        _shutil.rmtree(self.root, ignore_errors=True)

    def ingest(self, **kw):
        from main.replays.ingest import ingest_archive
        return ingest_archive(self.zip_path, self.t, **kw)

    def test_ingest_matches_maps_and_is_idempotent(self):
        from main.models import Game, PlayerTagAlias, ReplayGame, ReplayPlayerGame, ReplaySet
        res = self.ingest(publish=True)
        self.assertEqual((res.sets, res.games, res.matched, res.same_score, res.side), (3, 6, 2, 2, 1))
        wsf = ReplaySet.objects.get(set=self.wsf)
        self.assertEqual(wsf.match_status, 'auto')
        self.assertEqual((wsf.player1, wsf.player2), (self.keaton, self.walrus))
        self.assertEqual((wsf.p1_score, wsf.p2_score), (2, 1))
        self.assertTrue(wsf.is_published)
        self.assertEqual([g.game_number for g in wsf.games.all()], [1, 2, 3])
        mute = wsf.games.get(game_number=3)
        self.assertEqual(mute.stage_id, 10)
        self.assertTrue(_os.path.exists(_storage.abspath(mute)))
        self.assertEqual(mute.stats['mapping'], {'ports': {'1': 0, '2': 1}, 'method': 'name'})
        self.assertEqual(mute.highlights[0]['type'], 'kill')
        rpg = ReplayPlayerGame.objects.get(game=mute, port=1)
        self.assertEqual((rpg.player, rpg.character_id, rpg.won, rpg.l_cancel_success), (self.keaton, 9, True, 5))
        # The renamed player is found through the alias pass, and remembered.
        lr1 = ReplaySet.objects.get(set=self.lr1)
        self.assertEqual(lr1.player1, self.soph)
        self.assertTrue(PlayerTagAlias.objects.filter(alias='falcoyaoi', player=self.soph).exists())
        side = ReplaySet.objects.get(match_status='side')
        self.assertIsNone(side.set)
        self.assertEqual(side.player1, self.keaton)   # confident: a tournament entrant
        self.assertIsNone(side.player2)
        # Game rows follow Set.player1/2 (Walrus is the site's player 1 here).
        g1 = Game.objects.get(set=self.wsf, game_number=1)
        self.assertEqual((g1.source, g1.replay_game.game_number, g1.stage_id), ('replay', 1, 31))
        self.assertEqual((g1.player1_character.name, g1.player2_character.name), ('Sheik', 'Marth'))
        self.assertEqual((g1.winner, g1.player1_stocks, g1.player2_stocks), (self.keaton, 0, 2))
        self.assertEqual(Game.objects.filter(source='replay').count(), 5)

        counts = (ReplaySet.objects.count(), ReplayGame.objects.count(), ReplayPlayerGame.objects.count(),
                  Game.objects.count(), PlayerTagAlias.objects.count())
        res2 = self.ingest(publish=True)
        self.assertEqual((res2.created_sets, res2.updated_sets, res2.created_games), (0, 3, 0))
        self.assertEqual(counts, (ReplaySet.objects.count(), ReplayGame.objects.count(),
                                  ReplayPlayerGame.objects.count(), Game.objects.count(),
                                  PlayerTagAlias.objects.count()))

    def test_dry_run_writes_nothing(self):
        from main.models import ReplayGame, ReplaySet
        res = self.ingest(dry_run=True)
        self.assertEqual(res.matched, 2)
        self.assertEqual((ReplaySet.objects.count(), ReplayGame.objects.count()), (0, 0))
        self.assertFalse(_os.path.exists(_os.path.join(self.root, '500')))
        self.assertTrue(any('Mute City' in line for line in res.lines))

    def test_games_count_only_while_published(self):
        """Unreviewed uploads must not reach the stage and character stats."""
        from main.models import Game, ReplaySet
        from main.replays import review
        Game.objects.create(set=self.wsf, game_number=1, source='startgg', stage_id=10)
        self.ingest()
        self.assertEqual(list(Game.objects.values_list('source', 'stage_id')), [('startgg', 10)])   # untouched
        rs = ReplaySet.objects.get(set=self.wsf)
        review.set_published(rs, True)
        self.assertEqual(Game.objects.filter(set=self.wsf, source='replay').count(), 3)
        review.set_published(rs, False)
        self.assertFalse(Game.objects.filter(source='replay').exists())

    def test_replay_data_overrides_startgg_game_rows(self):
        from main.models import Game
        Game.objects.create(set=self.wsf, game_number=1, source='startgg', stage_id=10)
        self.ingest(publish=True)
        g = Game.objects.get(set=self.wsf, game_number=1)
        self.assertEqual((g.source, g.stage_id), ('replay', 31))

    def test_review_changes_keep_game_rows_in_step(self):
        from main.models import Game, ReplaySet
        from main.replays import review
        self.ingest()
        rs = ReplaySet.objects.get(set=self.wsf)
        review.mark_ignored(rs)
        self.assertFalse(Game.objects.filter(set=self.wsf).exists())
        rs.refresh_from_db()
        self.assertEqual(rs.match_status, 'unmatched')
        review.match_to_set(rs, self.wsf)
        rs.refresh_from_db()
        self.assertEqual((rs.match_status, rs.player1, rs.p1_score), ('manual', self.keaton, 2))
        review.set_published(rs, True)
        self.assertEqual(Game.objects.filter(set=self.wsf, source='replay').count(), 3)
        # Swapping ports on game 1 flips its winner and the set score.
        review.swap_ports(rs.games.get(game_number=1))
        rs.refresh_from_db()
        self.assertEqual((rs.p1_score, rs.p2_score), (1, 2))
        self.assertEqual(Game.objects.get(set=self.wsf, game_number=1).winner, self.walrus)
        # A hand match and a hand mapping survive a re-upload.
        self.ingest()
        rs.refresh_from_db()
        self.assertEqual(rs.match_status, 'manual')
        self.assertEqual(rs.games.get(game_number=1).stats['mapping']['method'], 'manual')
        review.mark_side(rs)
        self.assertFalse(Game.objects.filter(replay_game__replay_set=rs).exists())


class ReplayUploadPageTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import Permission
        from main.models import SiteSettings
        cache.clear()
        self.root = _tempfile.mkdtemp()
        self.override = self.settings(REPLAY_ROOT=self.root)
        self.override.enable()
        SiteSettings(replay_upload=True, replays_public='public').save()
        User = get_user_model()
        perm = Permission.objects.get(codename='upload_replays')
        self.plain = User.objects.create_user('plain', password='x')
        self.staff = User.objects.create_user('staff', password='x', is_staff=True)
        self.to = User.objects.create_user('to', password='x')
        self.to.user_permissions.add(perm)
        self.other_to = User.objects.create_user('to2', password='x')
        self.other_to.user_permissions.add(perm)
        self.t = make_tournament(600, name='Gotta Gacha')

    def tearDown(self):
        self.override.disable()
        _shutil.rmtree(self.root, ignore_errors=True)
        cache.clear()

    def test_access(self):
        url = reverse('replay_upload')
        self.assertEqual(self.client.get(url).status_code, 302)   # anonymous: log in
        self.client.force_login(self.plain)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.to)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(url).status_code, 200)
        r = self.client.get(reverse('replay_upload_tournament_search'), {'q': 'gacha'})
        self.assertContains(r, 'Gotta Gacha')

    def test_switch_off_is_404(self):
        from main.models import SiteSettings
        SiteSettings(replay_upload=False).save()
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse('replay_upload')).status_code, 404)
        self.assertEqual(self.client.get(reverse('replay_upload_list')).status_code, 404)

    def test_upload_streams_to_disk_and_starts_ingest(self):
        import hashlib
        from main.models import ReplayUpload
        self.client.force_login(self.to)
        data = _zip_bytes([('s/1 - a.slp', _fake_slp({'winner': 1}))])
        f = _io.BytesIO(data)
        f.name = 'export.zip'
        with _mock.patch('main.replays.jobs.start_background_ingest') as start, \
                self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(reverse('replay_upload'), {'tournament': self.t.id, 'archive': f})
        up = ReplayUpload.objects.get()
        self.assertRedirects(r, reverse('replay_upload_detail', args=[up.pk]))
        start.assert_called_once_with(up.pk)
        self.assertEqual((up.uploaded_by, up.tournament, up.original_name, up.status),
                         (self.to, self.t, 'export.zip', 'pending'))
        self.assertTrue(up.archive_path.startswith('uploads/'))
        with open(_storage.abspath(up.archive_path), 'rb') as saved:
            self.assertEqual(saved.read(), data)
        self.assertEqual(up.sha256, hashlib.sha256(data).hexdigest())
        # Their own upload is visible; another TO's is not; staff see all.
        self.assertEqual(self.client.get(reverse('replay_upload_detail', args=[up.pk])).status_code, 200)
        self.client.force_login(self.other_to)
        self.assertEqual(self.client.get(reverse('replay_upload_detail', args=[up.pk])).status_code, 404)
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse('replay_upload_list')), 'export.zip')

    def test_upload_rejects_non_zip_and_too_big(self):
        from main.models import ReplayUpload
        self.client.force_login(self.staff)
        f = _io.BytesIO(b'hello')
        f.name = 'x.zip'
        r = self.client.post(reverse('replay_upload'), {'tournament': self.t.id, 'archive': f})
        self.assertEqual(r.status_code, 400)
        f = _io.BytesIO(b'x' * (3 * 1024 * 1024))
        f.name = 'big.zip'
        with self.settings(REPLAY_MAX_UPLOAD_MB=1):
            r = self.client.post(reverse('replay_upload'), {'tournament': self.t.id, 'archive': f})
        self.assertEqual(r.status_code, 413)
        self.assertEqual(ReplayUpload.objects.count(), 0)
        self.assertEqual(_os.listdir(_storage.uploads_dir()), [])

    def test_review_page_and_actions(self):
        from main.models import ReplaySet, ReplayUpload
        p1 = Player.objects.create(name='A')
        p2 = Player.objects.create(name='B')
        s = make_set(7001, p1, p2, p1, self.t)
        up = ReplayUpload.objects.create(tournament=self.t, uploaded_by=self.to, status='review')
        rs = ReplaySet.objects.create(upload=up, tournament=self.t, bracket='Melee Singles', round_code='WR1',
                                      p1_tag='A', p2_tag='B', match_status='unmatched')
        self.client.force_login(self.to)
        r = self.client.get(reverse('replay_upload_detail', args=[up.pk]))
        self.assertContains(r, 'Pool: A vs B')   # the free site set is offered
        r = self.client.post(reverse('replay_set_match', args=[up.pk, rs.pk]), {'match': str(s.id)})
        self.assertEqual(r.status_code, 302)
        rs.refresh_from_db()
        self.assertEqual((rs.set, rs.match_status, rs.player1), (s, 'manual', p1))
        self.client.post(reverse('replay_upload_publish', args=[up.pk]))
        rs.refresh_from_db()
        self.assertTrue(rs.is_published)
        self.client.post(reverse('replay_upload_unpublish', args=[up.pk]))
        rs.refresh_from_db()
        self.assertFalse(rs.is_published)
        self.client.force_login(self.plain)
        self.assertEqual(self.client.post(reverse('replay_upload_publish', args=[up.pk])).status_code, 403)


from unittest import mock as _rmock

from django.test import override_settings as _override_settings


class _ReplayFixture(TestCase):
    """Two players, one linked published set (2 games), an unpublished side set and
    a published set at an out-of-state event."""

    def setUp(self):
        from main.models import Region, ReplayPlayerGame, ReplaySet, SiteSettings
        cache.clear()
        self.root = _tempfile.mkdtemp()
        self.zips = _tempfile.mkdtemp()
        self.addCleanup(_shutil.rmtree, self.root)
        self.addCleanup(_shutil.rmtree, self.zips)
        patcher = _override_settings(REPLAY_ROOT=self.root, SLIPPILAB_ZIPS_ROOT=self.zips)
        patcher.enable()
        self.addCleanup(patcher.disable)
        Region.objects.create(id=7, name='Michigan')
        Region.objects.create(id=10, name='Out of state')
        self.settings_row, _ = SiteSettings.objects.get_or_create(pk=1)
        self._level(replays_public='public')
        User = get_user_model()
        self.staff = User.objects.create_user('staff', password='x', is_staff=True)
        self.user = User.objects.create_user('viewer', password='x')
        self.alpha = Player.objects.create(name='Alpha')
        self.bravo = Player.objects.create(name='Bravo')
        self.t = Tournament.objects.create(id=500, name="Zam's Club 10", date='2026-03-14', region_code_id=7,
                                           slug='zams-club-10')
        self.other_t = Tournament.objects.create(id=501, name='Ohio Weekly', date='2026-03-20', region_code_id=10)
        self.set = Set.objects.create(id=9001, player1=self.alpha, player2=self.bravo, player1_score=2,
                                      player2_score=1, winner_id=self.alpha.id, tournament=self.t,
                                      location='Winners Semi-Final')
        self.rs = ReplaySet.objects.create(
            tournament=self.t, set=self.set, bracket='Melee Singles', round_code='WSF',
            source_name='Melee Singles WSF - Alpha (Fox) vs Bravo (Marth)', p1_tag='Alpha', p1_chars='Fox',
            p2_tag='Bravo', p2_chars='Marth', player1=self.alpha, player2=self.bravo, p1_score=2, p2_score=1,
            match_status='auto', is_published=True)
        self.raw = {}
        self.games = []
        for n, stage in ((1, 31), (2, 10)):
            g = self._game(self.rs, n, stage, highlights=[
                {'type': 'kill', 'port': 0, 'start_frame': 1200, 'end_frame': 1350, 'label': 'Kill combo',
                 'damage': 72.4, 'kill': True},
                {'type': 'combo', 'port': 1, 'start_frame': 600, 'end_frame': 700, 'label': '5-hit combo',
                 'damage': 44.0},
                {'bogus': True}, 'not a dict'])
            ReplayPlayerGame.objects.create(game=g, port=0, player=self.alpha, character_id=2, won=(n == 1),
                                            kills=4, conversions=12, openings_per_kill=3.0, neutral_wins=12,
                                            l_cancel_success=9, l_cancel_fail=1, inputs_per_minute=300.0)
            ReplayPlayerGame.objects.create(game=g, port=1, player=self.bravo, character_id=9, won=(n == 2))
            self.games.append(g)
        self.side = ReplaySet.objects.create(
            tournament=self.t, bracket='AM Bracket', round_code='LR1', p1_tag='Charlie', p2_tag='Delta',
            match_status='side', is_published=False)
        self.side_game = self._game(self.side, 1, 8, highlights=[])
        self.other_rs = ReplaySet.objects.create(
            tournament=self.other_t, bracket='Singles', round_code='GF', p1_tag='Echo', p2_tag='Foxtrot',
            match_status='side', is_published=True)
        self._game(self.other_rs, 1, 32, highlights=[])

    def _game(self, rs, n, stage, highlights):
        from main.models import ReplayGame
        raw = f'SLP {rs.id} game {n} '.encode() * 50
        sha = f'{rs.id:032d}{n:032d}'
        rel = f'{rs.tournament_id}/{sha}.slp.gz'
        _os.makedirs(_os.path.join(self.root, str(rs.tournament_id)), exist_ok=True)
        with open(_os.path.join(self.root, rel), 'wb') as f:
            f.write(_gzip.compress(raw))
        self.raw[sha] = raw
        return ReplayGame.objects.create(replay_set=rs, game_number=n, sha256=sha, file_path=rel,
                                         raw_size=len(raw), stage_id=stage, duration_frames=4000,
                                         stats={} if n == 2 else {'overall': []}, highlights=highlights)

    def _level(self, **kw):
        for k, v in kw.items():
            setattr(self.settings_row, k, v)
        self.settings_row.save()

    def _get(self, url):
        """client.get for file responses the test doesn't read. The open file is closed
        before the temp folder goes: Windows can't delete a file that is still open."""
        response = self.client.get(url)
        self.addCleanup(response.close)
        return response


class ReplayFileViewTests(_ReplayFixture):
    def test_serves_gzip_as_stored(self):
        g = self.games[0]
        response = self.client.get(reverse('replay_file', args=[g.id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Encoding'], 'gzip')
        self.assertEqual(response['Content-Type'], 'application/octet-stream')
        self.assertIn('max-age', response['Cache-Control'])
        self.assertEqual(response['ETag'], f'"{g.sha256}"')
        body = b''.join(response.streaming_content)
        self.assertEqual(_gzip.decompress(body), self.raw[g.sha256])

    def test_etag_gives_not_modified(self):
        g = self.games[0]
        response = self.client.get(reverse('replay_file', args=[g.id]), HTTP_IF_NONE_MATCH=f'"{g.sha256}"')
        self.assertEqual(response.status_code, 304)

    def test_unpublished_is_staff_only(self):
        url = reverse('replay_file', args=[self.side_game.id])
        self.assertEqual(self._get(url).status_code, 404)
        self.client.force_login(self.user)
        self.assertEqual(self._get(url).status_code, 404)
        self.client.force_login(self.staff)
        response = self._get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])

    def test_path_traversal_is_refused(self):
        secret = _os.path.join(_os.path.dirname(self.root), 'secret.slp.gz')
        g = self.games[0]
        for bad in ('../' + _os.path.basename(secret), secret, '', '500/../../etc/passwd'):
            g.file_path = bad
            g.save()
            self.assertEqual(self.client.get(reverse('replay_file', args=[g.id])).status_code, 404, bad)

    def test_missing_file_is_404(self):
        g = self.games[0]
        g.file_path = '500/missing.slp.gz'
        g.save()
        self.assertEqual(self.client.get(reverse('replay_file', args=[g.id])).status_code, 404)

    def test_daily_watch_limit(self):
        from main.models import DailyUsage
        self._level(replay_daily_game_limit=1)
        url = reverse('replay_file', args=[self.games[0].id])
        # Anonymous viewers of a public feature are not counted.
        self.assertEqual(self._get(url).status_code, 200)
        self.assertFalse(DailyUsage.objects.exists())
        self.client.force_login(self.user)
        self.assertEqual(self._get(url).status_code, 200)
        over = self._get(url)
        self.assertEqual(over.status_code, 429)
        self.assertIn(b'limit', over.content)
        self.client.force_login(self.staff)
        self.assertEqual(self._get(url).status_code, 200)

    def test_login_level_sends_anonymous_to_login(self):
        self._level(replays_public='login')
        response = self._get(reverse('replay_file', args=[self.games[0].id]))
        self.assertEqual(response.status_code, 302)
        self.client.force_login(self.user)
        self.assertEqual(self._get(reverse('replay_file', args=[self.games[0].id])).status_code, 200)


class ReplayAssetsTests(_ReplayFixture):
    def test_zip_whitelist(self):
        for name in ('fox', 'secret'):
            with open(_os.path.join(self.zips, name + '.zip'), 'wb') as f:
                f.write(b'PK zip')
        ok = self.client.get('/replay-assets/zips/fox.zip')
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok['Content-Type'], 'application/zip')
        self.assertEqual(b''.join(ok.streaming_content), b'PK zip')
        self.assertEqual(self.client.get('/replay-assets/zips/secret.zip').status_code, 404)
        self.assertEqual(self.client.get('/replay-assets/zips/marth.zip').status_code, 404)  # not on disk
        self.assertEqual(self.client.get('/replay-assets/zips/..%2Ffox.zip').status_code, 404)

    def test_viewer_page_is_frameable_by_this_site_only(self):
        response = self.client.get(reverse('replay_viewer') + '?embed=1')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['X-Frame-Options'], 'SAMEORIGIN')
        self.assertIn("frame-ancestors 'self'", response['Content-Security-Policy'])
        self.assertContains(response, 'window.SLIPPILAB_ZIPS_URL = "/replay-assets/zips/"')
        self.assertContains(response, '/static/vendor/slippilab/assets/')


class ReplayWatchPageTests(_ReplayFixture):
    def test_watch_page_shows_games_stats_and_highlights(self):
        response = self.client.get(reverse('replay_set_watch', args=[self.set.id]))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        for text in ('Alpha', 'Bravo', 'Winners Semi-Final', 'Zam&#x27;s Club 10', 'G1', 'G2', 'BF', 'Mute City',
                     'Openings / kill', 'Kill combo', '5-hit combo', '0:20', '0:10',
                     'start.gg/tournament/zams-club-10', 'All games', reverse('replay_file', args=[self.games[0].id])):
            self.assertIn(text, html)
        self.assertIn('?embed=1&amp;controls=0', html)
        ctx = response.context
        self.assertEqual(ctx['score'], (2, 1))
        self.assertEqual([g['winner'] for g in ctx['games']], ['left', 'right'])
        # Malformed highlight entries are dropped, the rest sorted by frame.
        self.assertEqual([h['start'] for h in ctx['games'][0]['highlights']], [600, 1200])
        self.assertEqual(ctx['games'][0]['highlights'][0]['seek'], 570)
        total = {row['label']: row for row in ctx['total_stats']}
        self.assertEqual(total['Kills']['left'], '8')
        self.assertEqual(total['L-cancel %']['left'], '90%')
        self.assertEqual(total['Openings / kill']['left'], '3.0')

    def test_game_param_and_unknown_game(self):
        response = self.client.get(reverse('replay_set_watch', args=[self.set.id]) + '?g=2')
        self.assertEqual(response.context['start_game'], 2)
        response = self.client.get(reverse('replay_set_watch', args=[self.set.id]) + '?g=9')
        self.assertEqual(response.context['start_game'], 1)

    def test_replayset_url_redirects_linked_sets(self):
        response = self.client.get(reverse('replay_rs_watch', args=[self.rs.id]) + '?g=2')
        self.assertRedirects(response, reverse('replay_set_watch', args=[self.set.id]) + '?g=2')

    def test_side_bracket_page_and_publishing(self):
        url = reverse('replay_rs_watch', args=[self.side.id])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.staff)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'AM Bracket')
        self.assertContains(response, 'Not published')

    def test_set_without_games_has_an_empty_state(self):
        self.rs.games.all().delete()
        response = self.client.get(reverse('replay_set_watch', args=[self.set.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'no games')
        self.assertNotContains(response, '<iframe')

    def test_round_labels_and_clock(self):
        from main.views_replays import clock, round_label
        self.assertEqual(round_label('WSF'), 'Winners Semi-Final')
        self.assertEqual(round_label('LR4'), 'Losers Round 4')
        self.assertEqual(round_label('GF'), 'Grand Final')
        self.assertEqual(clock(-100), '0:00')
        self.assertEqual(clock(3725), '1:02')


class ReplayBrowserTests(_ReplayFixture):
    def _ids(self, query=''):
        response = self.client.get(reverse('replay_browser') + query)
        self.assertEqual(response.status_code, 200)
        return [c['rs'].id for c in response.context['cards']]

    def test_michigan_by_default_and_published_only(self):
        self.assertEqual(self._ids(), [self.rs.id])
        self.assertEqual(sorted(self._ids('?region=all')), sorted([self.rs.id, self.other_rs.id]))
        self.client.force_login(self.staff)
        self.assertIn(self.side.id, self._ids())

    def test_filters(self):
        self.assertEqual(self._ids('?q=alph'), [self.rs.id])
        self.assertEqual(self._ids('?q=nobody'), [])
        self.assertEqual(self._ids('?character=9'), [self.rs.id])
        self.assertEqual(self._ids('?character=20'), [])
        self.assertEqual(self._ids('?stage=10'), [self.rs.id])
        self.assertEqual(self._ids('?region=all&stage=32'), [self.other_rs.id])
        self.assertEqual(self._ids(f'?tournament={self.other_t.id}'), [self.other_rs.id])
        self.assertEqual(self._ids('?min_damage=70'), [self.rs.id])
        self.assertEqual(self._ids('?min_damage=80'), [])
        self.assertEqual(self._ids('?date_from=2026-03-15'), [])
        self.assertEqual(self._ids('?date_to=2026-03-15&date_from=bad'), [self.rs.id])

    def test_htmx_returns_only_results(self):
        response = self.client.get(reverse('replay_browser') + '?q=alpha', HTTP_HX_REQUEST='true',
                                   HTTP_HX_TARGET='replay-results')
        self.assertTemplateUsed(response, 'main/replays/_browser_results.html')
        self.assertTemplateNotUsed(response, 'main/replays/browser.html')


class ReplayPlayerTabTests(_ReplayFixture):
    def test_tab_lists_sets_and_averages(self):
        url = reverse('player_replays_tab', args=[self.alpha.id])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        stats = response.context['stats']
        self.assertEqual(stats['games'], 2)
        self.assertEqual(stats['win_pct'], 50)
        self.assertAlmostEqual(stats['opk'], 3.0)
        self.assertAlmostEqual(stats['l_cancel_pct'], 90.0)
        self.assertEqual([c['rs'].id for c in response.context['cards']], [self.rs.id])
        self.assertEqual(self.client.get(url + '?stage=32').context['cards'], [])
        bravo = self.client.get(reverse('player_replays_tab', args=[self.bravo.id]) + f'?opponent={self.alpha.id}')
        self.assertEqual(bravo.context['stats']['games'], 2)


class ReplayLinksOnPagesTests(_ReplayFixture):
    """The replay icon on player and tournament set tables, and the Edit-link fix."""

    def _player_html(self, tab):
        url = reverse('player_detail', args=[self.alpha.id]) + f'?tab={tab}'
        # tournament_results is an unmanaged table with no test schema.
        with _rmock.patch('main.views.TournamentResults'):
            return self.client.get(url, HTTP_HX_REQUEST='true').content.decode()

    def test_icons_only_for_published_sets_and_when_on(self):
        watch = reverse('replay_set_watch', args=[self.set.id])
        for tab in ('h2h', 'tournaments'):
            self.assertIn(watch, self._player_html(tab))
        sets_url = reverse('tournament_player_sets', args=[self.t.id, self.alpha.id])
        self.assertIn(watch, self.client.get(sets_url).content.decode())
        self.rs.is_published = False
        self.rs.save()
        self.assertNotIn(watch, self._player_html('h2h'))
        self.rs.is_published = True
        self.rs.save()
        self._level(replays_public='off')
        for tab in ('h2h', 'tournaments'):
            self.assertNotIn('/replays/', self._player_html(tab))
        self.assertNotIn('/replays/', self.client.get(sets_url).content.decode())

    def test_login_level_shows_a_teaser_to_anonymous(self):
        self._level(replays_public='login')
        watch = reverse('replay_set_watch', args=[self.set.id])
        self.assertIn(reverse('replay_login') + '?next=' + watch, self._player_html('h2h'))
        self.client.force_login(self.user)
        self.assertIn(f'href="{watch}"', self._player_html('h2h'))

    def test_round_column_on_tournaments_tab(self):
        self.assertIn('Winners Semi-Final', self._player_html('tournaments'))

    def test_edit_links_are_for_staff_only(self):
        edit = reverse('admin:main_set_change', args=[self.set.id])
        for tab in ('h2h', 'tournaments'):
            self.assertNotIn(edit, self._player_html(tab))
        self.client.force_login(self.user)
        self.assertNotIn(edit, self._player_html('h2h'))
        self.client.force_login(self.staff)
        for tab in ('h2h', 'tournaments'):
            self.assertIn(edit, self._player_html(tab))

    def test_tournament_replays_card(self):
        url = reverse('tournament_details', args=[self.t.id])
        with _rmock.patch('main.views.TournamentResults'):
            on = self.client.get(url).content.decode()
            self._level(replays_public='login')
            locked = self.client.get(url).content.decode()
            self._level(replays_public='off')
            off = self.client.get(url).content.decode()
        self.assertIn('Replays (1)', on)
        self.assertIn(f'/replays/?tournament={self.t.id}', on)
        self.assertIn('Log in to watch', locked)
        self.assertNotIn('Replays (', off)

    def test_replay_login_only_redirects_locally(self):
        response = self.client.get(reverse('replay_login') + '?next=https://evil.example/')
        self.assertIn('next=/replays/', response['Location'])
        self.assertNotIn('evil', response['Location'])
        response = self.client.get(reverse('replay_login') + '?next=/replays/set/1/')
        self.assertIn('next=/replays/set/1/', response['Location'])


class ReplaySwitchOffTests(_ReplayFixture):
    def test_every_replay_page_404s_when_off(self):
        self._level(replays_public='off', replay_downloads='public')
        with open(_os.path.join(self.zips, 'fox.zip'), 'wb') as f:
            f.write(b'PK')
        self.client.force_login(self.staff)
        urls = [
            reverse('replay_browser'), reverse('replay_set_watch', args=[self.set.id]),
            reverse('replay_rs_watch', args=[self.side.id]), reverse('replay_viewer'),
            reverse('replay_file', args=[self.games[0].id]), '/replay-assets/zips/fox.zip',
            reverse('player_replays_tab', args=[self.alpha.id]),
        ]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 404, url)


class ReplayDownloadTests(_ReplayFixture):
    def setUp(self):
        super().setUp()
        self._level(replay_downloads='login')

    def _zip(self, response):
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/zip')
        return _zipfile.ZipFile(_io.BytesIO(b''.join(response.streaming_content)))

    def test_levels(self):
        url = reverse('replay_download_set', args=[self.rs.id])
        self.assertEqual(self._get(url).status_code, 302)  # login level, anonymous
        self._level(replay_downloads='off')
        self.client.force_login(self.user)
        self.assertEqual(self._get(url).status_code, 404)
        self._level(replay_downloads='login')
        self.assertEqual(self._get(url).status_code, 200)

    def test_one_game_is_a_plain_slp(self):
        self.client.force_login(self.user)
        g = self.games[0]
        response = self.client.get(reverse('replay_download_game', args=[g.id]))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.has_header('Content-Encoding'))
        self.assertEqual(b''.join(response.streaming_content), self.raw[g.sha256])
        self.assertIn('Game 1 - Battlefield.slp', response['Content-Disposition'])

    def test_set_zip_contents(self):
        self.client.force_login(self.user)
        archive = self._zip(self.client.get(reverse('replay_download_set', args=[self.rs.id])))
        folder = 'Melee Singles WSF - Alpha (Fox) vs Bravo (Marth)'
        self.assertEqual(sorted(archive.namelist()),
                         [f'{folder}/Game 1 - Battlefield.slp', f'{folder}/Game 2 - Mute City.slp'])
        self.assertEqual(archive.read(f'{folder}/Game 1 - Battlefield.slp'), self.raw[self.games[0].sha256])
        self.assertIsNone(archive.testzip())

    def test_tournament_zip_has_set_folders_and_skips_unpublished(self):
        self.client.force_login(self.staff)
        archive = self._zip(self.client.get(reverse('replay_download_tournament', args=[self.t.id])))
        names = archive.namelist()
        self.assertEqual(len(names), 2)
        self.assertTrue(all(n.startswith("Zam's Club 10/Melee Singles WSF") for n in names), names)
        self.assertTrue(all(n.endswith('.slp') for n in names))
        # Unpublished sets can't be downloaded, even by staff.
        self.assertEqual(self.client.get(reverse('replay_download_set', args=[self.side.id])).status_code, 404)
        self.assertEqual(self.client.get(reverse('replay_download_game', args=[self.side_game.id])).status_code, 404)

    def test_download_quota(self):
        self._level(replay_daily_download_limit=1)
        self.client.force_login(self.user)
        self.assertEqual(self._get(reverse('replay_download_game', args=[self.games[0].id])).status_code, 200)
        over = self._get(reverse('replay_download_set', args=[self.rs.id]))
        self.assertEqual(over.status_code, 429)
        self.client.force_login(self.staff)
        self.assertEqual(self._get(reverse('replay_download_set', args=[self.rs.id])).status_code, 200)

    def test_download_buttons_follow_the_level(self):
        watch = reverse('replay_set_watch', args=[self.set.id])
        self.assertContains(self.client.get(watch), 'Log in to download')
        self.client.force_login(self.user)
        self.assertContains(self.client.get(watch), reverse('replay_download_set', args=[self.rs.id]))
        self._level(replay_downloads='off')
        html = self.client.get(watch).content.decode()
        self.assertNotIn('/replays/download/', html)
        self.assertNotIn('Log in to download', html)



class StartggIdSyncTests(StageDataBase):
    def setUp(self):
        super().setUp()
        from main.models import Character, Stage
        Character.objects.update(startgg_id=None)
        Stage.objects.update(startgg_id=None)
        Character.objects.create(name='Mr. Game & Watch', melee_id=3)
        Stage.objects.create(id=28, name='Dream Land', short_name='DL', is_legal=True)
        Stage.objects.create(id=29, name="Yoshi's Island (N64)")

    def test_names_are_matched_after_normalising(self):
        from main.models import Character, Stage
        from main.startgg_ids import apply_ids, parse_payload
        report = apply_ids(parse_payload(STARTGG_IDS_PAYLOAD))
        ids = dict(Character.objects.values_list('name', 'startgg_id'))
        self.assertEqual(ids['Fox'], 1006)
        self.assertEqual(ids['Mr. Game & Watch'], 1016)
        stages = dict(Stage.objects.values_list('name', 'startgg_id'))
        self.assertEqual(stages['Pokémon Stadium'], 19)   # accent folded
        self.assertEqual(stages['Dream Land'], 6)          # "Dream Land N64"
        self.assertEqual(stages["Yoshi's Island (N64)"], 40)
        self.assertIn('Random Character', report['characters']['unmatched_remote'])

    def test_existing_ids_kept_unless_overwrite_and_dry_run_saves_nothing(self):
        from main.models import Character
        from main.startgg_ids import apply_ids, parse_payload
        Character.objects.filter(name='Fox').update(startgg_id=77)
        apply_ids(parse_payload(STARTGG_IDS_PAYLOAD), dry_run=True)
        self.assertIsNone(Character.objects.get(name='Falco').startgg_id)
        apply_ids(parse_payload(STARTGG_IDS_PAYLOAD))
        self.assertEqual(Character.objects.get(name='Fox').startgg_id, 77)
        apply_ids(parse_payload(STARTGG_IDS_PAYLOAD), overwrite=True)
        self.assertEqual(Character.objects.get(name='Fox').startgg_id, 1006)

    def test_command_from_json(self):
        import json
        import os
        import tempfile
        from io import StringIO
        from django.core.management import call_command
        from main.models import Stage
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as fh:
            json.dump(STARTGG_IDS_PAYLOAD, fh)
        try:
            out = StringIO()
            call_command('sync_startgg_ids', '--from-json', fh.name, stdout=out)
        finally:
            os.unlink(fh.name)
        self.assertEqual(Stage.objects.get(id=31).startgg_id, 3)
        self.assertIn('Filled', out.getvalue())


class GamesImportTests(StageDataBase):
    def setUp(self):
        super().setUp()
        self.s1 = make_set(7001, self.a, self.b, self.a, self.t, s1=2, s2=1)

    def _nodes(self):
        # Entrant 11 is Alpha (Set.player1), 12 is Bravo. Game 2: Bravo wins on Pokémon Stadium,
        # matched by name because that stage has no start.gg id yet.
        return [_startgg_set_node(7001, 11, 501, 12, 502, [
            (90001, 1, 11, (3, 'Battlefield'), 1006, 1005),
            (90002, 2, 12, (19, 'Pokemon Stadium'), 1006, 1005),
            (90003, 3, 11, (27, "Yoshi's Story"), 1014, 1005),
        ])]

    def test_games_follow_set_players_and_map_ids(self):
        from main.games_import import import_set_nodes
        from main.models import Game
        stats = import_set_nodes(self._nodes())
        self.assertEqual(stats['created'], 3)
        games = list(Game.objects.filter(set=self.s1).order_by('game_number'))
        self.assertEqual([g.winner_id for g in games], [501, 502, 501])
        self.assertEqual([g.stage_id for g in games], [31, 3, 8])
        self.assertEqual(games[2].player1_character, self.marth)
        self.assertEqual(games[0].player2_character, self.falco)
        self.assertEqual(games[0].source, 'startgg')
        self.assertEqual(games[0].startgg_game_id, 90001)

    def test_swapped_slots_are_realigned(self):
        from main.games_import import import_set_nodes
        from main.models import Game
        node = _startgg_set_node(7001, 12, 502, 11, 501, [(90001, 1, 11, (3, 'Battlefield'), 1005, 1006)])
        import_set_nodes([node])
        g = Game.objects.get(set=self.s1)
        self.assertEqual(g.winner_id, 501)
        self.assertEqual(g.player1_character, self.fox)   # Alpha (player1) played Fox
        self.assertEqual(g.player2_character, self.falco)

    def test_import_is_idempotent_and_updates_in_place(self):
        from main.games_import import import_set_nodes
        from main.models import Game
        import_set_nodes(self._nodes())
        ids = set(Game.objects.values_list('id', flat=True))
        again = import_set_nodes(self._nodes())
        self.assertEqual((again['created'], again['updated'], again['unchanged']), (0, 0, 3))
        self.assertEqual(set(Game.objects.values_list('id', flat=True)), ids)
        changed = self._nodes()
        changed[0]['games'][0]['stage'] = {'id': 27, 'name': "Yoshi's Story"}
        changed[0]['games'].pop()  # start.gg now reports only two games
        stats = import_set_nodes(changed)
        self.assertEqual((stats['updated'], stats['deleted']), (1, 1))
        self.assertEqual(Game.objects.get(set=self.s1, game_number=1).stage_id, 8)
        self.assertEqual(Game.objects.count(), 2)

    def test_replay_and_manual_rows_are_never_touched(self):
        from main.games_import import import_set_nodes
        from main.models import Game
        for source in ('replay', 'manual'):
            Game.objects.all().delete()
            Game.objects.create(set=self.s1, game_number=1, source=source, stage=self.ps, winner=self.b)
            stats = import_set_nodes(self._nodes())
            self.assertEqual(stats['skipped_protected'], 1)
            self.assertEqual(list(Game.objects.values_list('source', 'stage_id', 'winner_id')),
                             [(source, 3, 502)])

    def test_dq_sets_skipped(self):
        from main.games_import import import_set_nodes
        from main.models import Game
        make_set(7002, self.a, self.b, self.a, self.t, s1=0, s2=-1)
        node = _startgg_set_node(7002, 11, 501, 12, 502, [(90010, 1, 11, (3, 'Battlefield'), 1006, 1005)])
        stats = import_set_nodes([node])
        self.assertEqual(stats['skipped_dq'], 1)
        self.assertFalse(Game.objects.exists())

    def test_unknown_ids_are_logged_not_fatal(self):
        from main.games_import import import_set_nodes
        from main.models import Game
        node = _startgg_set_node(7001, 11, 501, 12, 502, [(90001, 1, 12, (999, 'Hyrule Castle 64'), 4242, 1005)])
        with self.assertLogs('main.games_import', level='WARNING'):
            stats = import_set_nodes([node])
        self.assertEqual(stats['unknown_characters'], {4242})
        g = Game.objects.get()
        self.assertIsNone(g.player1_character)
        self.assertIsNone(g.stage)
        self.assertEqual(g.winner_id, 502)

    def test_sets_without_games_or_not_in_db_are_ignored(self):
        from main.games_import import import_set_nodes
        from main.models import Game
        nodes = [_startgg_set_node(7001, 11, 501, 12, 502, None),
                 _startgg_set_node(8888, 11, 501, 12, 502, [(1, 1, 11, (3, 'Battlefield'), 1006, 1005)])]
        stats = import_set_nodes(nodes)
        self.assertEqual(stats['skipped_unknown_set'], 1)
        self.assertFalse(Game.objects.exists())

    def test_fetch_paginates_backs_off_and_shrinks_pages(self):
        from main.games_import import fetch_event_game_sets
        node = self._nodes()[0]
        too_big = {'errors': [{'message': 'Your query complexity is too high. A maximum of 1000 objects '
                                          'may be returned by each request.'}], 'data': None}
        replies = [
            _mock.Mock(status_code=429),
            _mock.Mock(status_code=200, json=lambda: too_big),
            _mock.Mock(status_code=200, json=lambda: _startgg_page([node], total_pages=2)),
            _mock.Mock(status_code=200, json=lambda: _startgg_page([dict(node, id=7003)], total_pages=2)),
        ]
        post = _mock.Mock(side_effect=replies)
        sleeps = []
        nodes = fetch_event_game_sets('tok', 900, post=post, sleep=sleeps.append)
        self.assertEqual([n['id'] for n in nodes], [7001, 7003])
        self.assertEqual(sleeps[0], 10)  # backoff after the 429
        per_pages = [c.kwargs['json']['variables']['perPage'] for c in post.call_args_list]
        self.assertEqual(per_pages, [20, 20, 10, 10])

    def test_backfill_command_dry_run_import_and_failure_log(self):
        from io import StringIO
        from django.core.management import call_command
        from main.games_import import StartggError
        from main.models import Game, SyncErrorLog
        cmd = 'main.management.commands.backfill_games'
        with _mock.patch(f'{cmd}.fetch_event_game_sets', return_value=self._nodes()), \
                _mock.patch(f'{cmd}.time.sleep'), _mock.patch.dict('os.environ', {'SMASHGG_TOKEN': 'tok'}):
            call_command('backfill_games', '--dry-run', stdout=StringIO())
            self.assertFalse(Game.objects.exists())
            call_command('backfill_games', '--after', '2025-01-01', stdout=StringIO())
        self.assertEqual(Game.objects.count(), 3)
        with _mock.patch(f'{cmd}.fetch_event_game_sets', side_effect=StartggError('boom')), \
                _mock.patch.dict('os.environ', {'SMASHGG_TOKEN': 'tok'}):
            call_command('backfill_games', '--tournament', '900', stdout=StringIO())
        self.assertIn('boom', SyncErrorLog.objects.get().error_message)


class GameStatsTests(StageDataBase):
    """Alpha (mostly Fox) against Bravo (Falco) and Charlie, with known game results."""

    def setUp(self):
        super().setUp()
        from main.models import Game, PRSeason
        self.c = Player.objects.create(id=503, name='Charlie', pr_eligible=False)
        self.season = PRSeason.objects.create(name='S1', start_date='2025-01-01', end_date='2025-06-30',
                                              region_code_id=7)
        Tournament.objects.filter(id=900).update(pr_season=self.season)
        s1 = make_set(7101, self.a, self.b, self.a, self.t, s1=2, s2=1)
        s2 = make_set(7102, self.b, self.a, self.b, self.t, s1=2, s2=0)   # Bravo is player1 here
        s3 = make_set(7103, self.a, self.c, self.a, self.t, s1=2, s2=0)   # Charlie is not PR eligible
        make_set(7104, self.a, self.b, self.a, self.t, s1=2, s2=0)        # no game data
        G = Game.objects.create
        G(set=s1, game_number=1, stage=self.bf, winner=self.a, player1_character=self.fox,
          player2_character=self.falco)
        G(set=s1, game_number=2, stage=self.ys, winner=self.b, player1_character=self.fox,
          player2_character=self.falco)
        G(set=s1, game_number=3, stage=self.bf, winner=self.a, player1_character=self.fox,
          player2_character=self.falco, source='replay')
        G(set=s2, game_number=1, stage=self.bf, winner=self.b, player1_character=self.falco,
          player2_character=self.fox)
        G(set=s2, game_number=2, stage=self.ps, winner=self.b, player1_character=self.falco,
          player2_character=self.marth)
        G(set=s3, game_number=1, stage=self.bf, winner=self.a, player1_character=self.fox,
          player2_character=self.fox)
        G(set=s3, game_number=2, stage=self.ys, winner=self.a, player1_character=self.fox,
          player2_character=self.marth)

    def test_player_stage_records(self):
        from main.game_stats import player_stage_records
        recs = {r['stage'].id: r for r in player_stage_records(501)}
        self.assertEqual((recs[31]['wins'], recs[31]['losses'], recs[31]['win_pct']), (3, 1, 75.0))
        self.assertEqual((recs[8]['wins'], recs[8]['losses']), (1, 1))
        self.assertEqual((recs[3]['wins'], recs[3]['losses'], recs[3]['win_pct']), (0, 1, 0.0))

    def test_character_usage_and_record_vs_characters(self):
        from main.game_stats import player_character_usage, player_vs_characters
        usage = player_character_usage(501)
        by = {u['character'].name: u for u in usage['overall']}
        self.assertEqual((by['Fox']['games'], by['Marth']['games']), (6, 1))
        self.assertEqual(usage['by_year'][self.fox.id], {2025: 6})
        vs = {r['character'].name: r for r in player_vs_characters(501)}
        self.assertEqual((vs['Falco']['wins'], vs['Falco']['losses']), (2, 3))
        self.assertEqual((vs['Fox']['wins'], vs['Fox']['losses']), (1, 0))

    def test_matchup_matrix_is_symmetric_and_skips_mirrors(self):
        from main.game_stats import make_scope, matchup_matrix
        cells = matchup_matrix(make_scope(region='all'))['cells']
        fox_falco, falco_fox = cells[(self.fox.id, self.falco.id)], cells[(self.falco.id, self.fox.id)]
        self.assertEqual((fox_falco['wins'], falco_fox['wins'], fox_falco['games']), (2, 2, 4))
        self.assertEqual(fox_falco['win_pct'] + falco_fox['win_pct'], 100.0)
        self.assertNotIn((self.fox.id, self.fox.id), cells)
        self.assertEqual(cells[(self.fox.id, self.marth.id)]['wins'], 1)
        for (x, y), c in cells.items():
            self.assertEqual(c['wins'] + cells[(y, x)]['wins'], c['decided'])

    def test_stage_picks_and_character_stage_rates(self):
        from main.game_stats import character_stage_win_rates, stage_pick_frequency
        picks = {p['stage'].id: p['games'] for p in stage_pick_frequency(None)}
        self.assertEqual(picks, {31: 4, 8: 2, 3: 1})
        rates = character_stage_win_rates(None)
        # Fox on BF: 3 non-mirror games (the Fox ditto is left out), 2 won.
        self.assertEqual((rates[(self.fox.id, 31)]['wins'], rates[(self.fox.id, 31)]['games']), (2, 3))
        self.assertEqual(rates[(self.falco.id, 31)]['wins'], 1)

    def test_pr_filter_needs_both_players_eligible_and_pr_season(self):
        from main.game_stats import coverage, make_scope, player_stage_records
        pr = make_scope(pr_only=True, region='all')
        recs = {r['stage'].id: r for r in player_stage_records(501, pr)}
        self.assertEqual((recs[31]['wins'], recs[31]['losses']), (2, 1))  # Charlie's set dropped
        self.assertEqual(coverage(pr)['total_sets'], 3)
        Set.objects.filter(id=7101).update(pr_eligible=False)
        self.assertEqual(coverage(pr)['total_sets'], 2)
        Tournament.objects.filter(id=900).update(pr_season=None)
        self.assertEqual(coverage(pr)['total_sets'], 0)

    def test_coverage_by_source(self):
        from main.game_stats import coverage, make_scope
        cov = coverage(make_scope(region='all'))
        self.assertEqual((cov['total_sets'], cov['sets_with_games'], cov['games']), (4, 3, 7))
        self.assertEqual(cov['by_source'], {'replay': 1, 'startgg': 3, 'manual': 0})
        self.assertEqual(cov['percent'], 75.0)
        h2h = coverage(make_scope(region='all'), player_id=501, opponent_id=502)
        self.assertEqual((h2h['total_sets'], h2h['sets_with_games']), (3, 2))
        # The default scope is Michigan events; move the tournament out of state.
        self.assertEqual(coverage(make_scope())['total_sets'], 4)
        Tournament.objects.filter(id=900).update(region_code=None)
        self.assertEqual(coverage(make_scope())['total_sets'], 0)

    def test_head_to_head_stages(self):
        from main.game_stats import head_to_head_stages
        rows = {r['stage'].id: r for r in head_to_head_stages(501, 502)}
        self.assertEqual((rows[31]['p1_wins'], rows[31]['p2_wins']), (2, 1))
        self.assertEqual((rows[3]['p1_wins'], rows[3]['p2_wins']), (0, 1))


class StagePagesTests(StageDataBase):
    def setUp(self):
        super().setUp()
        from main.models import Game
        s = make_set(7201, self.a, self.b, self.a, self.t, s1=2, s2=0)
        make_set(7202, self.a, self.b, self.a, self.t, s1=2, s2=0)
        make_set(7203, self.a, self.b, self.a, self.t, s1=2, s2=1)
        Game.objects.create(set=s, game_number=1, stage=self.bf, winner=self.a, player1_character=self.fox,
                            player2_character=self.falco)

    def _level(self, level):
        from main.models import SiteSettings
        SiteSettings(stage_analytics=level).save()
        cache.clear()

    def _urls(self):
        return [reverse('analytics_stages'), reverse('player_stages_tab', args=[501]),
                reverse('h2h_stage_record') + '?p1=501&p2=502']

    def test_off_is_404_and_hides_buttons(self):
        self._level('off')
        for url in self._urls():
            self.assertEqual(self.client.get(url).status_code, 404, url)
        self.assertNotContains(self.client.get(reverse('analytics')), 'btn-stages')

    def test_login_redirects_anonymous_and_serves_users(self):
        from django.conf import settings
        self._level('login')
        for url in self._urls():
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 302, url)
            self.assertIn(settings.LOGIN_URL, resp['Location'])
        self.assertIn('HX-Redirect', self.client.get(self._urls()[1], HTTP_HX_REQUEST='true'))
        self.client.force_login(get_user_model().objects.create_user('viewer', password='x'))
        for url in self._urls():
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_public_pages_render_with_coverage(self):
        self._level('public')
        resp = self.client.get(reverse('analytics_stages'))
        self.assertContains(resp, 'Character Matchups')
        self.assertContains(resp, 'Based on <strong class="text-dark">1</strong> of')
        resp = self.client.get(reverse('player_stages_tab', args=[501]))
        self.assertContains(resp, 'Stage Records')
        self.assertContains(resp, '<strong class="text-dark">3</strong> sets with game data')
        self.assertContains(self.client.get(self._urls()[2]), 'Stage Record')
        self.assertContains(self.client.get(reverse('analytics') + '?tab=stages'), 'btn-stages')

    def test_empty_states(self):
        from main.models import Game
        self._level('public')
        Game.objects.all().delete()
        self.assertContains(self.client.get(reverse('analytics_stages')), 'No game data yet')
        self.assertContains(self.client.get(reverse('player_stages_tab', args=[501])), 'No game data for')
        # Players who never met: the H2H card stays out of the way.
        other = Player.objects.create(id=599, name='Nobody')
        self.assertEqual(self.client.get(reverse('h2h_stage_record') + f'?p1=501&p2={other.id}').content, b'')

    def test_analytics_cache_sees_new_games(self):
        from main.models import Game
        self._level('public')
        url = reverse('analytics_stages')
        self.assertContains(self.client.get(url), 'Based on <strong class="text-dark">1</strong> of')
        Game.objects.create(set_id=7202, game_number=1, stage=self.bf, winner=self.a)
        self.assertContains(self.client.get(url), 'Based on <strong class="text-dark">2</strong> of')




# --- Journey v2 (MapLibre page, JSON API, map files) --------------------------------

from django.http import Http404 as _Http404  # noqa: E402


class _JourneyV2Base(TestCase):
    """Three mapped events for `me` (2024, 2025, 2025) plus one without coordinates."""

    def setUp(self):
        cache.clear()
        _Region.objects.create(id=7, name='Michigan')
        self.me = Player.objects.create(name='Me')
        self.opp = Player.objects.create(name='Opp')
        self.t = {}
        for tid, date in ((1, _dt.date(2024, 3, 1)), (2, _dt.date(2025, 4, 1)), (3, _dt.date(2025, 9, 1))):
            self.t[tid] = Tournament.objects.create(
                id=tid, name=f'T{tid}', date=date, lat=42.0 + tid, lng=-83.0, online=False)
            make_set(tid, self.me, self.opp, self.me, self.t[tid])
        Tournament.objects.create(id=9, name='NoCoords', date=_dt.date(2025, 5, 1))
        make_set(9, self.me, self.opp, self.me, Tournament.objects.get(id=9))

    def tearDown(self):
        cache.clear()

    def _switch(self, **kw):
        from main.models import SiteSettings
        s, _ = SiteSettings.objects.get_or_create(pk=1)
        for k, v in kw.items():
            setattr(s, k, v)
        s.save()

    def _api(self, qs=''):
        import json as _json
        with _mock.patch('main.views.TournamentResults') as tr:
            tr.objects.filter.return_value = [_NS(tournament_id=3, placement=1)]
            resp = self.client.get(f'/journey/api/?player={self.me.id}{qs}')
        return resp, (_json.loads(resp.content) if resp['Content-Type'].startswith('application/json') else None)

    def _rate(self):
        from main.models import SetRating
        for sid, (before, after) in {1: (1500, 1520), 2: (1520, 1510), 3: (1510, 1540), 9: (1540, 1550)}.items():
            s = Set.objects.get(id=sid)
            SetRating.objects.create(set=s, date=s.tournament.date, player1_before=before, player1_after=after,
                                     player2_before=1500, player2_after=1500, player1_expected=0.5,
                                     tournament_k=1, margin_k=1)


class JourneyApiTests(_JourneyV2Base):
    def setUp(self):
        super().setUp()
        self._switch(journey_v2=True)

    def test_payload_shape_without_elo(self):
        resp, data = self._api()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(data['player'], {'id': self.me.id, 'name': 'Me', 'char_name': None, 'char_icon': None})
        self.assertEqual(data['journey_count'], 3)
        self.assertEqual(data['years'], [{'year': 2024, 'count': 1}, {'year': 2025, 'count': 2}])
        self.assertFalse(data['elo_enabled'])
        self.assertNotIn('elo_series', data)
        event = data['journey'][0]
        for key in ('name', 'date', 'city', 'state', 'lat', 'lng', 'wins', 'losses',
                    'opponent_ids', 'sets', 'entrant_count', 'placement', 'tournament_id', 'slug'):
            self.assertIn(key, event)
        self.assertNotIn('elo_after', event)
        self.assertEqual(event['sets'][0]['set_id'], 1)
        self.assertFalse(event['sets'][0]['has_replay'])
        self.assertNotIn('replay_url', event['sets'][0])
        self.assertEqual([e['placement'] for e in data['journey']], [None, None, 1])

    def test_year_filter(self):
        _, data = self._api('&year=2025')
        self.assertEqual(data['selected_year'], 2025)
        self.assertEqual([e['name'] for e in data['journey']], ['T2', 'T3'])
        self.assertEqual(data['total_journey_count'], 3)

    def test_elo_fields_when_public(self):
        self._rate()
        self._switch(elo_journey='public')
        _, data = self._api()
        self.assertTrue(data['elo_enabled'])
        first = data['journey'][0]
        self.assertEqual((first['elo_before'], first['elo_after'], first['elo_delta']), (1500, 1520, 20))
        self.assertEqual(data['journey'][1]['elo_delta'], -10)
        # the series covers every rated set, including the event that isn't on the map
        self.assertEqual([x['set_id'] for x in data['elo_series']], [1, 2, 9, 3])
        self.assertEqual(set(data['elo_series'][0]),
                         {'set_id', 'date', 'tournament_id', 'before', 'after', 'delta', 'won'})
        _, data = self._api('&year=2024')
        self.assertEqual([x['set_id'] for x in data['elo_series']], [1])

    def test_event_without_rated_sets_has_null_elo(self):
        self._switch(elo_journey='public')
        _, data = self._api()
        self.assertIsNone(data['journey'][0]['elo_after'])
        self.assertEqual(data['elo_series'], [])

    def test_login_level_elo_is_per_user_and_not_shared_through_the_cache(self):
        self._rate()
        self._switch(elo_journey='login')
        _, anon = self._api()
        self.assertFalse(anon['elo_enabled'])
        self.assertNotIn('elo_after', anon['journey'][0])
        user = get_user_model().objects.create_user('viewer', password='x')
        self.client.force_login(user)
        _, logged_in = self._api()
        self.assertTrue(logged_in['elo_enabled'])
        self.assertEqual(logged_in['journey'][0]['elo_after'], 1520)
        self.client.logout()
        _, anon_again = self._api()
        self.assertFalse(anon_again['elo_enabled'])

    def test_has_replay_and_link_only_for_published_replays_when_public(self):
        from main.models import ReplaySet
        ReplaySet.objects.create(tournament=self.t[1], set=Set.objects.get(id=1), is_published=True)
        ReplaySet.objects.create(tournament=self.t[2], set=Set.objects.get(id=2), is_published=False)
        _, data = self._api()
        self.assertFalse(data['journey'][0]['sets'][0]['has_replay'])      # replays_public is off
        self._switch(replays_public='public')
        _, data = self._api()
        first, second = data['journey'][0]['sets'][0], data['journey'][1]['sets'][0]
        self.assertTrue(first['has_replay'])
        self.assertEqual(first['replay_url'], reverse('replay_set_watch', args=[1]))
        self.assertFalse(second['has_replay'])

    def test_errors(self):
        self.assertEqual(self.client.get('/journey/api/').status_code, 400)
        self.assertEqual(self.client.get('/journey/api/?player=424242').status_code, 404)

    def test_off_when_journey_v2_is_off(self):
        self._switch(journey_v2=False)
        self.assertEqual(self._api()[0].status_code, 404)

    def test_journey_access_off_hides_api_and_both_pages(self):
        self._switch(journey_access='off')
        self.assertEqual(self._api()[0].status_code, 404)
        self.assertEqual(self.client.get('/journey/').status_code, 404)
        self.assertEqual(self.client.get(f'/journey/data/?player={self.me.id}').status_code, 404)
        self._switch(journey_v2=False)
        self.assertEqual(self.client.get('/journey/').status_code, 404)

    def test_journey_access_login_sends_anonymous_users_to_log_in(self):
        self._switch(journey_access='login')
        resp = self.client.get('/journey/')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('next=', resp['Location'])


class JourneyV2PageTests(_JourneyV2Base):
    def _config(self, resp):
        import json as _json
        import re as _re
        m = _re.search(r'<script id="journey-config" type="application/json">(.*?)</script>',
                       resp.content.decode(), _re.S)
        return _json.loads(m.group(1))

    def test_switch_off_keeps_the_leaflet_page(self):
        resp = self.client.get('/journey/')
        self.assertTemplateUsed(resp, 'main/player_journey.html')
        self.assertTemplateNotUsed(resp, 'main/journey/_page.html')
        self.assertContains(resp, 'leaflet')

    def test_switch_on_renders_the_maplibre_page_with_the_default_layout(self):
        self._switch(journey_v2=True)
        resp = self.client.get('/journey/')
        self.assertTemplateUsed(resp, 'main/journey/timeline.html')
        self.assertContains(resp, 'class="jv-hero is-landing"')
        self.assertNotContains(resp, 'leaflet')
        cfg = self._config(resp)
        self.assertEqual(cfg['layout'], 'timeline')
        self.assertFalse(cfg['layout_explicit'])
        self.assertEqual(cfg['api_url'], '/journey/api/')
        self.assertIsNone(cfg['initial_player'])

    def test_deep_link(self):
        self._switch(journey_v2=True)
        resp = self.client.get(f'/journey/?player={self.me.id}&year=2025')
        cfg = self._config(resp)
        self.assertEqual((cfg['initial_player'], cfg['initial_year']), (self.me.id, 2025))
        self.assertEqual(cfg['player_url'], '/player/{id}/')
        self.assertContains(resp, 'class="jv-hero"')

    def test_layout_parameter_and_default(self):
        self._switch(journey_v2=True)
        for layout in ('timeline', 'split', 'cinematic'):
            resp = self.client.get(f'/journey/?layout={layout}')
            self.assertTemplateUsed(resp, f'main/journey/{layout}.html')
            self.assertTrue(self._config(resp)['layout_explicit'])
        self._switch(journey_default_layout='cinematic')
        self.assertTemplateUsed(self.client.get('/journey/'), 'main/journey/cinematic.html')
        resp = self.client.get('/journey/?layout=bogus')           # unknown: the admin default
        self.assertTemplateUsed(resp, 'main/journey/cinematic.html')
        self.assertFalse(self._config(resp)['layout_explicit'])

    def test_elo_and_replay_flags_follow_access_levels(self):
        self._switch(journey_v2=True)
        cfg = self._config(self.client.get('/journey/'))
        self.assertEqual((cfg['elo'], cfg['replays']), (False, False))
        self._switch(elo_journey='public', replays_public='login')
        resp = self.client.get('/journey/')
        cfg = self._config(resp)
        self.assertEqual((cfg['elo'], cfg['replays']), (True, False))
        self.assertContains(resp, 'data-j="card-elo"')
        self.assertContains(resp, 'chart-4.4.0.umd.min.js')

    def test_basemap_config(self):
        import tempfile
        self._switch(journey_v2=True)
        with tempfile.TemporaryDirectory() as root:
            with self.settings(MAP_FILES_ROOT=root, MAP_FILES_URL='/maps/', MAP_PMTILES_FILE=''):
                self.assertEqual(self._config(self.client.get('/journey/'))['map']['mode'], 'fallback')
            with self.settings(MAP_FILES_ROOT=root, MAP_FILES_URL='/maps/', MAP_PMTILES_FILE='us.pmtiles'):
                # named but missing: still the fallback
                self.assertEqual(self._config(self.client.get('/journey/'))['map']['mode'], 'fallback')
                open(_os.path.join(root, 'us.pmtiles'), 'wb').close()
                cfg = self._config(self.client.get('/journey/'))['map']
                self.assertEqual((cfg['mode'], cfg['pmtiles_url'], cfg['glyphs'], cfg['sprite']),
                                 ('protomaps', '/maps/us.pmtiles', None, None))
                _os.makedirs(_os.path.join(root, 'fonts'))
                _os.makedirs(_os.path.join(root, 'sprites', 'v4'))
                open(_os.path.join(root, 'sprites', 'v4', 'light.json'), 'w').close()
                cfg = self._config(self.client.get('/journey/'))['map']
                self.assertEqual(cfg['glyphs'], '/maps/fonts/{fontstack}/{range}.pbf')
                self.assertEqual(cfg['sprite'], '/maps/sprites/v4/')


class JourneyMapFilesTests(TestCase):
    """The DEBUG-only view that serves MAP_FILES_ROOT with HTTP Range support."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.root = _os.path.join(self.tmp.name, 'maps')
        _os.makedirs(_os.path.join(self.root, 'fonts', 'Noto Sans Regular'))
        self.body = bytes(range(100))
        with open(_os.path.join(self.root, 'us.pmtiles'), 'wb') as fh:
            fh.write(self.body)
        with open(_os.path.join(self.root, 'fonts', 'Noto Sans Regular', '0-255.pbf'), 'wb') as fh:
            fh.write(b'glyphs')
        with open(_os.path.join(self.tmp.name, 'secret.txt'), 'w') as fh:
            fh.write('secret')
        self.override = self.settings(DEBUG=True, MAP_FILES_ROOT=self.root)
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        self.tmp.cleanup()

    def _get(self, path, rng=None, method='get'):
        headers = {'HTTP_RANGE': rng} if rng else {}
        resp = getattr(self.client, method)(path, **headers)
        body = b''.join(resp.streaming_content) if getattr(resp, 'streaming', False) else resp.content
        if hasattr(resp, 'close'):
            resp.close()
        return resp, body

    def test_whole_file(self):
        resp, body = self._get('/maps/us.pmtiles')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(body, self.body)
        self.assertEqual(resp['Accept-Ranges'], 'bytes')
        self.assertEqual(resp['Content-Length'], '100')

    def test_range_is_206_with_exact_bounds(self):
        resp, body = self._get('/maps/us.pmtiles', 'bytes=10-19')
        self.assertEqual(resp.status_code, 206)
        self.assertEqual(body, self.body[10:20])
        self.assertEqual(resp['Content-Range'], 'bytes 10-19/100')
        self.assertEqual(resp['Content-Length'], '10')
        self.assertEqual(resp['Content-Type'], 'application/octet-stream')

    def test_open_ended_suffix_and_clamped_ranges(self):
        self.assertEqual(self._get('/maps/us.pmtiles', 'bytes=95-')[1], self.body[95:])
        self.assertEqual(self._get('/maps/us.pmtiles', 'bytes=-3')[1], self.body[-3:])
        resp, body = self._get('/maps/us.pmtiles', 'bytes=90-5000')
        self.assertEqual((resp.status_code, body, resp['Content-Range']), (206, self.body[90:], 'bytes 90-99/100'))

    def test_unsatisfiable_and_ignored_ranges(self):
        resp, _ = self._get('/maps/us.pmtiles', 'bytes=100-200')
        self.assertEqual(resp.status_code, 416)
        self.assertEqual(resp['Content-Range'], 'bytes */100')
        # multi-range and unknown units: ignore the header and send the whole file
        self.assertEqual(self._get('/maps/us.pmtiles', 'bytes=0-1,5-6')[0].status_code, 200)
        self.assertEqual(self._get('/maps/us.pmtiles', 'items=0-5')[0].status_code, 200)

    def test_head_request(self):
        resp, body = self._get('/maps/us.pmtiles', 'bytes=0-9', method='head')
        self.assertEqual((resp.status_code, body, resp['Content-Length']), (206, b'', '10'))

    def test_glyph_path_with_spaces(self):
        resp, body = self._get('/maps/fonts/Noto%20Sans%20Regular/0-255.pbf')
        self.assertEqual((resp.status_code, body), (200, b'glyphs'))
        self.assertEqual(resp['Content-Type'], 'application/x-protobuf')

    def test_path_traversal_is_blocked(self):
        from main.views_journey import map_files
        rf = RequestFactory()
        for bad in ('../secret.txt', 'fonts/../../secret.txt', _os.path.join(self.tmp.name, 'secret.txt'),
                    'missing.pmtiles', 'fonts'):
            with self.assertRaises(_Http404, msg=bad):
                map_files(rf.get('/maps/x'), bad)
        self.assertEqual(self.client.get('/maps/..%2fsecret.txt').status_code, 404)
        self.assertEqual(self.client.get('/maps/%2e%2e/secret.txt').status_code, 404)

    def test_symlinks_inside_the_root_are_followed(self):
        target = _os.path.join(self.tmp.name, 'big.pmtiles')
        with open(target, 'wb') as fh:
            fh.write(b'abc')
        try:
            _os.symlink(target, _os.path.join(self.root, 'linked.pmtiles'))
        except OSError as e:
            if getattr(e, 'winerror', None) != 1314:    # Windows: no right to create symlinks
                raise
            self.skipTest('This Windows account may not create symlinks')
        self.assertEqual(self._get('/maps/linked.pmtiles', 'bytes=1-1')[1], b'b')

    def test_only_when_debug(self):
        with self.settings(DEBUG=False):
            self.assertEqual(self.client.get('/maps/us.pmtiles').status_code, 404)


# --- Tournament series (main/series.py, main/views_series.py) --------------------

from main import series as _series
from main.models import (TournamentSeries as _TournamentSeries, EloTier as _SeriesEloTier,
                         SiteSettings as _SeriesSiteSettings)

_ANN_ARBOR = (42.2808, -83.7430)
_GRAND_RAPIDS = (42.9634, -85.6681)


def _ns_tournament(tid, name, date, point=_ANN_ARBOR, city='Ann Arbor', entrants=12):
    return _NS(id=tid, name=name, date=date, lat=point[0] if point else None, lng=point[1] if point else None,
               city=city, venue_name=None, entrant_count=entrants)


def _weekly_dates(start, count, step=7):
    return [start + _dt.timedelta(days=step * i) for i in range(count)]


class SeriesNameStemTests(SimpleTestCase):
    def test_numbering_seasons_years_and_subtitles_go(self):
        stem = _series.name_stem
        self.assertEqual(stem('Victory Road Spring 2023 #7'), 'victory road')
        self.assertEqual(stem('Victory Road Fall 24 #11'), 'victory road')
        self.assertEqual(stem('Victory Road #218'), 'victory road')
        self.assertEqual(stem('MEAT#161 - A Hint of Timer Destruction'), 'meat')
        self.assertEqual(stem('MEAT #150 - The Big One ($300 POT BONUS)'), 'meat')
        self.assertEqual(stem('EMUSC 92'), 'emusc')
        self.assertEqual(stem('EMUSC 131: Oops i did it again'), 'emusc')
        self.assertEqual(stem('Smash Valley XXVI: Charging into the valley'), 'smash valley')
        self.assertEqual(stem("Falcon's Nest S2E10"), 'falcons nest')
        self.assertEqual(stem('Kill Roy: Volume 7'), 'kill roy')
        self.assertEqual(stem('Harby Fights $55'), 'harby fights')

    def test_distinct_series_stay_distinct(self):
        stem = _series.name_stem
        self.assertEqual(stem('Galactic Moonwalkers #1: Beta Test'), 'galactic moonwalkers')
        self.assertNotEqual(stem('Galactic Moonwalkers #3'), stem('Moonwalkers #151'))
        self.assertNotEqual(stem('Fairlane Fight Night #2'), stem('Fairlane #28'))
        self.assertNotEqual(stem('Meat Ball 2'), stem('MEAT #12'))

    def test_punctuation_case_and_leading_the(self):
        stem = _series.name_stem
        self.assertEqual(stem("The Zoctor's Office 3"), stem('Zoctor’s Office #2'))
        self.assertEqual(stem("CAMs Nyteclub #14"), stem("CAM's Nyteclub #13"))
        self.assertEqual(stem('starlight road #22'), stem('Starlight Road #2'))
        self.assertEqual(stem('2GG Championship'), '2gg championship')
        self.assertEqual(_series.display_stem('Recovery @ TDHOR #115 - Christmas Melee'), 'Recovery @ TDHOR')


class SeriesClusteringTests(SimpleTestCase):
    def test_weekly_cluster_with_weekday_and_venue(self):
        start = _dt.date(2025, 1, 7)  # a Tuesday
        members = [_ns_tournament(i, f'MEAT #{i}', d) for i, d in enumerate(_weekly_dates(start, 10), 1)]
        clusters = _series.build_clusters(members)
        self.assertEqual(len(clusters), 1)
        c = clusters[0]
        self.assertEqual((c.name, c.cadence.kind, c.cadence.weekday, c.city), ('MEAT', 'weekly', 1, 'Ann Arbor'))
        self.assertEqual(c.label, 'high')

    def test_same_name_in_two_areas_is_two_series(self):
        aa = [_ns_tournament(i, f'Smash Cafe #{i}', d) for i, d in
              enumerate(_weekly_dates(_dt.date(2025, 1, 6), 4), 1)]
        gr = [_ns_tournament(10 + i, f'Smash Cafe #{i}', d, point=_GRAND_RAPIDS, city='Grand Rapids') for i, d in
              enumerate(_weekly_dates(_dt.date(2025, 1, 9), 4), 1)]
        clusters = _series.build_clusters(aa + gr)
        self.assertEqual(sorted(c.name for c in clusters), ['Smash Cafe (Ann Arbor)', 'Smash Cafe (Grand Rapids)'])

    def test_one_stray_event_elsewhere_stays_in_the_series(self):
        members = [_ns_tournament(i, f'Shield Break #{i}', d) for i, d in
                   enumerate(_weekly_dates(_dt.date(2025, 1, 2), 5), 1)]
        members.append(_ns_tournament(99, 'Shield Break #6', _dt.date(2025, 2, 6), point=_GRAND_RAPIDS))
        clusters = _series.build_clusters(members)
        self.assertEqual(len(clusters), 1)
        self.assertEqual(len(clusters[0].members), 6)

    def test_small_groups_and_cadence_kinds(self):
        two = [_ns_tournament(i, f'Tiny #{i}', d) for i, d in enumerate(_weekly_dates(_dt.date(2025, 1, 1), 2), 1)]
        self.assertEqual(_series.build_clusters(two), [])
        self.assertEqual(_series.infer_cadence(_weekly_dates(_dt.date(2025, 1, 1), 6, 14)).kind, 'biweekly')
        self.assertEqual(_series.infer_cadence(_weekly_dates(_dt.date(2025, 1, 1), 6, 30)).kind, 'monthly')
        self.assertEqual(_series.infer_cadence(_weekly_dates(_dt.date(2020, 1, 1), 4, 365), [150] * 4).kind, 'major')

    def test_related_names_at_one_venue_are_flagged_not_merged(self):
        a = [_ns_tournament(i, f'Fairlane #{i}', d) for i, d in enumerate(_weekly_dates(_dt.date(2024, 1, 4), 5), 1)]
        b = [_ns_tournament(10 + i, f'Fairlane Fight Night #{i}', d) for i, d in
             enumerate(_weekly_dates(_dt.date(2023, 1, 5), 5), 1)]
        clusters = _series.build_clusters(a + b)
        self.assertEqual(len(clusters), 2)
        merges = _series.possible_merges(clusters)
        self.assertEqual(len(merges), 1)


class SeriesGapTests(SimpleTestCase):
    def test_missed_week_and_long_break(self):
        dates = _weekly_dates(_dt.date(2025, 1, 6), 4)            # Jan 6..27
        dates += [_dt.date(2025, 2, 10)]                            # Feb 3 missed
        dates += [_dt.date(2025, 4, 21)]                            # 9 weeks off: a break
        gaps = _series.find_gaps(dates, 'weekly')
        self.assertEqual(gaps[0]['missed'], [_dt.date(2025, 2, 3)])
        self.assertFalse(gaps[0]['is_break'])
        self.assertTrue(gaps[1]['is_break'])

    def test_a_day_late_is_not_a_gap_and_trailing_gap_needs_today(self):
        dates = [_dt.date(2025, 1, 6), _dt.date(2025, 1, 14), _dt.date(2025, 1, 20)]
        self.assertEqual(_series.find_gaps(dates, 'weekly'), [])
        trailing = _series.find_gaps(dates, 'weekly', today=_dt.date(2025, 2, 10))
        self.assertEqual(trailing[0]['before'], None)
        self.assertEqual(trailing[0]['missed'][0], _dt.date(2025, 1, 27))
        self.assertEqual(_series.find_gaps(dates, 'monthly'), [])


class SeriesDbTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.michigan = _Region.objects.create(id=7, name='Michigan')

    @classmethod
    def make(cls, tid, name, date, point=_ANN_ARBOR, city='Ann Arbor', entrants=12, **extra):
        return Tournament.objects.create(
            id=tid, name=name, date=date, lat=point[0] if point else None, lng=point[1] if point else None,
            city=city, entrant_count=entrants, region_code_id=extra.pop('region', 7), **extra)

    @classmethod
    def make_weekly(cls, first_id, stem, start, count, **kwargs):
        return [cls.make(first_id + i, f'{stem} #{i + 1}', d, **kwargs)
                for i, d in enumerate(_weekly_dates(start, count))]

    def group(self, **kwargs):
        clusters = _series.build_clusters(_series.scoped_tournaments(7))
        return _series.apply_clusters(clusters, **kwargs)


class SeriesGroupingCommandTests(SeriesDbTestBase):
    def setUp(self):
        self.meat = self.make_weekly(100, 'MEAT', _dt.date(2025, 1, 7), 6)
        self.moon = self.make_weekly(200, 'Moonwalkers', _dt.date(2025, 1, 6), 5, point=_GRAND_RAPIDS, city='Walker')

    def test_creates_suggestions_and_is_idempotent(self):
        report = self.group()
        self.assertEqual(len(report.created), 2)
        self.assertEqual(_TournamentSeries.objects.filter(status='suggested').count(), 2)
        meat = _TournamentSeries.objects.get(name='MEAT')
        self.assertEqual((meat.kind, meat.usual_weekday, meat.city), ('weekly', 1, 'Ann Arbor'))
        self.assertEqual(meat.tournaments.filter(series_source='auto').count(), 6)
        again = self.group()
        self.assertEqual((len(again.created), again.assigned, again.cleared, len(again.deleted)), (0, 0, 0, 0))
        self.assertEqual(_TournamentSeries.objects.count(), 2)

    def test_dry_run_writes_nothing(self):
        out = _StringIO()
        _call_command('group_tournament_series', '--dry-run', stdout=out)
        self.assertIn('Would create 2 series', out.getvalue())
        self.assertEqual(_TournamentSeries.objects.count(), 0)
        self.assertFalse(Tournament.objects.exclude(series_source='').exists())

    def test_manual_tournaments_are_never_touched(self):
        other = _TournamentSeries.objects.create(name='Other', slug='other', status='confirmed')
        Tournament.objects.filter(id=100).update(series=other, series_source='manual')
        Tournament.objects.filter(id=101).update(series=None, series_source='manual')  # staff removed it
        self.group()
        self.group(region=7)
        t100, t101 = Tournament.objects.get(id=100), Tournament.objects.get(id=101)
        self.assertEqual((t100.series_id, t100.series_source), (other.id, 'manual'))
        self.assertEqual((t101.series_id, t101.series_source), (None, 'manual'))
        _call_command('group_tournament_series', '--rebuild-suggestions', stdout=_StringIO())
        self.assertEqual(Tournament.objects.get(id=100).series_id, other.id)
        self.assertIsNone(Tournament.objects.get(id=101).series_id)

    def test_confirmed_series_only_gain_new_members(self):
        self.group()
        meat = _TournamentSeries.objects.get(name='MEAT')
        _TournamentSeries.objects.filter(id=meat.id).update(status='confirmed', name='MEAT Weekly', kind='other',
                                                            usual_weekday=None)
        self.make(106, 'MEAT #7', _dt.date(2025, 2, 18))
        report = self.group()
        meat.refresh_from_db()
        self.assertEqual((meat.name, meat.kind, meat.usual_weekday), ('MEAT Weekly', 'other', None))
        self.assertEqual(Tournament.objects.get(id=106).series_id, meat.id)
        self.assertEqual(len(report.extended), 1)

    def test_hidden_series_is_not_resuggested(self):
        self.group()
        _TournamentSeries.objects.filter(name='MEAT').update(status='hidden')
        self.group()
        self.assertEqual(_TournamentSeries.objects.filter(name='MEAT').count(), 1)
        self.assertFalse(_TournamentSeries.objects.filter(name='MEAT', status='suggested').exists())

    def test_online_and_other_regions_are_left_out(self):
        self.make_weekly(300, 'Netplay Night', _dt.date(2025, 1, 1), 4, online=True)
        _Region.objects.create(id=10, name='Out of state')
        self.make_weekly(400, 'Harby Fights', _dt.date(2025, 1, 1), 4, region=10)
        self.group()
        self.assertFalse(_TournamentSeries.objects.filter(name__in=['Netplay Night', 'Harby Fights']).exists())


class SeriesNewImportTests(SeriesDbTestBase):
    def setUp(self):
        self.make_weekly(100, 'Moonwalkers', _dt.date(2025, 1, 6), 4)
        self.series = _TournamentSeries.objects.create(name='Moonwalkers', slug='moonwalkers', status='confirmed')
        Tournament.objects.filter(id__range=(100, 103)).update(series=self.series, series_source='auto')

    def test_same_stem_at_same_venue_joins(self):
        new = self.make(500, 'Moonwalkers #99 - Holiday', _dt.date(2025, 3, 3))
        self.assertEqual(_series.assign_series_for_tournament(new), self.series)
        new.refresh_from_db()
        self.assertEqual((new.series_id, new.series_source), (self.series.id, 'auto'))

    def test_different_stem_or_far_venue_or_suggested_series_does_not_join(self):
        galactic = self.make(501, 'Galactic Moonwalkers #4', _dt.date(2025, 3, 3))
        far = self.make(502, 'Moonwalkers #100', _dt.date(2025, 3, 10), point=_GRAND_RAPIDS, city='Walker')
        self.assertIsNone(_series.assign_series_for_tournament(galactic))
        self.assertIsNone(_series.assign_series_for_tournament(far))
        _TournamentSeries.objects.filter(id=self.series.id).update(status='suggested')
        near = self.make(503, 'Moonwalkers #101', _dt.date(2025, 3, 17))
        self.assertIsNone(_series.assign_series_for_tournament(near))

    def test_match_pattern_wins_and_no_coordinates_uses_city(self):
        fnn = _TournamentSeries.objects.create(name='Fairlane', slug='fairlane', status='confirmed',
                                               match_pattern=r'^fairlane( fight night)?\b')
        t = self.make(504, 'Fairlane Fight Night #12', _dt.date(2025, 3, 3), point=None, city='Dearborn')
        self.assertEqual(_series.assign_series_for_tournament(t), fnn)
        no_coords = self.make(505, 'Moonwalkers #102', _dt.date(2025, 3, 24), point=None, city='Ann Arbor')
        self.assertEqual(_series.assign_series_for_tournament(no_coords), self.series)

    def test_manual_none_is_respected(self):
        t = self.make(506, 'Moonwalkers #103', _dt.date(2025, 3, 31), series_source='manual')
        self.assertIsNone(_series.assign_series_for_tournament(t))
        self.assertIsNone(Tournament.objects.get(id=506).series_id)


class SeriesReviewPageTests(SeriesDbTestBase):
    def setUp(self):
        User = _get_user_model()
        self.staff = User.objects.create_user('staffer', 's@x.com', 'pw', is_staff=True)
        self.plain = User.objects.create_user('viewer', 'v@x.com', 'pw')
        self.make_weekly(100, 'MEAT', _dt.date(2025, 1, 7), 5)
        self.make_weekly(200, 'SWEET MEAT', _dt.date(2025, 1, 11), 4)
        self.group()
        self.meat = _TournamentSeries.objects.get(name='MEAT')
        self.sweet = _TournamentSeries.objects.get(name='SWEET MEAT')

    def act(self, series, action, data=None, htmx=True):
        headers = {'HTTP_HX_REQUEST': 'true'} if htmx else {}
        return self.client.post(reverse('series_action', args=[series.id, action]), data or {}, **headers)

    def test_staff_only(self):
        url = reverse('series_review')
        self.assertEqual(self.client.get(url).status_code, 302)
        self.assertEqual(self.act(self.meat, 'confirm').status_code, 302)
        self.client.force_login(self.plain)
        # Logged-in non-staff get 403, not a login redirect (that looped with allauth).
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.act(self.meat, 'confirm').status_code, 403)
        self.meat.refresh_from_db()
        self.assertEqual(self.meat.status, 'suggested')
        self.client.force_login(self.staff)
        resp = self.client.get(url)
        self.assertContains(resp, 'MEAT')
        self.assertContains(resp, 'Possible merges')

    def test_confirm_hide_and_back(self):
        self.client.force_login(self.staff)
        resp = self.act(self.meat, 'confirm')
        self.assertContains(resp, f'id="series-card-{self.meat.id}"')
        self.meat.refresh_from_db()
        self.assertEqual(self.meat.status, 'confirmed')
        self.act(self.meat, 'hide')
        self.meat.refresh_from_db()
        self.assertEqual(self.meat.status, 'hidden')
        self.act(self.meat, 'suggest')
        self.meat.refresh_from_db()
        self.assertEqual(self.meat.status, 'suggested')
        self.assertEqual(self.act(self.meat, 'confirm', htmx=False).status_code, 302)

    def test_edit_and_rename(self):
        self.client.force_login(self.staff)
        data = {'name': 'MEAT (Michigan Esports Arena)', 'slug': 'meat-weekly', 'kind': 'weekly', 'organizer': 'Tom',
                'venue_name': 'Union', 'city': 'Ann Arbor', 'usual_weekday': '4', 'is_active': 'on',
                'startgg_url': '', 'match_pattern': r'^meat\s*#', 'description': ''}
        self.act(self.meat, 'edit', data)
        self.meat.refresh_from_db()
        self.assertEqual((self.meat.slug, self.meat.organizer, self.meat.usual_weekday, self.meat.match_pattern),
                         ('meat-weekly', 'Tom', 4, r'^meat\s*#'))
        bad = self.act(self.meat, 'edit', dict(data, match_pattern='(unclosed'))
        self.assertContains(bad, 'Not a valid regular expression')
        self.act(self.meat, 'rename', {'name': 'Meat Weekly'})
        self.meat.refresh_from_db()
        self.assertEqual(self.meat.name, 'Meat Weekly')

    def test_merge(self):
        self.client.force_login(self.staff)
        resp = self.act(self.meat, 'merge', {'other': self.sweet.id})
        self.assertContains(resp, 'was merged into')
        self.assertFalse(_TournamentSeries.objects.filter(id=self.sweet.id).exists())
        self.assertEqual(self.meat.tournaments.count(), 9)
        # Regrouping must not pull the merged tournaments back out.
        self.group()
        self.assertEqual(Tournament.objects.get(id=200).series_id, self.meat.id)

    def test_split_and_remove(self):
        self.client.force_login(self.staff)
        resp = self.act(self.meat, 'split', {'tournament_ids': ['100', '101'], 'new_name': 'MEAT Summer'})
        self.assertContains(resp, 'MEAT Summer')
        new = _TournamentSeries.objects.get(name='MEAT Summer')
        self.assertEqual(sorted(new.tournaments.values_list('id', flat=True)), [100, 101])
        self.assertEqual(set(new.tournaments.values_list('series_source', flat=True)), {'manual'})
        self.act(self.meat, 'remove', {'tournament': '102'})
        t = Tournament.objects.get(id=102)
        self.assertEqual((t.series_id, t.series_source), (None, 'manual'))
        self.group()
        self.assertIsNone(Tournament.objects.get(id=102).series_id)
        self.assertEqual(Tournament.objects.get(id=100).series_id, new.id)

    def test_admin_lists_series(self):
        admin = _get_user_model().objects.create_superuser('sadmin', 'sa@x.com', 'pw')
        self.client.force_login(admin)
        self.assertContains(self.client.get('/admin/main/tournamentseries/'), 'SWEET MEAT')
        self.assertContains(self.client.get(f'/admin/main/tournamentseries/{self.meat.id}/change/'), 'MEAT #1')


class SeriesPublicPageTests(TournamentPagesTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.confirmed = _TournamentSeries.objects.create(name='Moonwalkers', slug='moonwalkers', status='confirmed',
                                                         kind='weekly', usual_weekday=0)
        cls.suggested = _TournamentSeries.objects.create(name='Secret Weekly', slug='secret', status='suggested')
        start = _dt.date(2025, 1, 6)
        for i in range(12):
            Tournament.objects.create(id=100 + i, name=f'Moonwalkers #{i + 1}', date=start + _dt.timedelta(days=7 * i),
                                      entrant_count=10 + i, series=cls.confirmed, series_source='auto',
                                      region_code=cls.michigan, slug=f'moonwalkers-{i + 1}')
            Set.objects.create(id=1000 + i, player1=cls.ana, player2=cls.bo, player1_score=2, player2_score=0,
                               winner_id=cls.ana.id, tournament_id=100 + i)
        Tournament.objects.create(id=300, name='Secret Weekly #1', date=start, series=cls.suggested,
                                  series_source='auto', region_code=cls.michigan)
        cls.add_result(111, cls.ana.id, 1)
        cls.add_result(110, cls.ana.id, 1)
        cls.add_result(111, cls.bo.id, 2)

    def test_list_shows_confirmed_only(self):
        resp = self.client.get(reverse('series_list'))
        self.assertContains(resp, 'Moonwalkers')
        self.assertNotContains(resp, 'Secret Weekly')

    def test_detail_stats_and_suggested_is_404_for_public(self):
        resp = self.client.get(reverse('series_detail', args=['moonwalkers']))
        self.assertEqual(resp.status_code, 200)
        data = resp.context['data']
        self.assertEqual(data['event_count'], 12)
        self.assertEqual(data['wins'][0][:3], (self.ana.id, 'Ana', 2))
        self.assertEqual(data['records'][0]['wins'], 12)
        self.assertContains(resp, 'start.gg/tournament/moonwalkers-12')
        self.assertIsNone(resp.context['replay_count'])
        self.assertEqual(self.client.get(reverse('series_detail', args=['secret'])).status_code, 404)
        staff = _get_user_model().objects.create_user('s2', 's2@x.com', 'pw', is_staff=True)
        self.client.force_login(staff)
        self.assertContains(self.client.get(reverse('series_detail', args=['secret'])), 'Staff preview')

    def test_detail_elo_and_replays_follow_switches(self):
        from main.models import PlayerRating
        from django.utils import timezone
        PlayerRating.objects.create(player=self.ana, rating=1800, peak_rating=1800, sets_played=12, wins=12,
                                    losses=0, updated_at=timezone.now())
        _SeriesSiteSettings(elo_page='public', replays_public='public').save()
        resp = self.client.get(reverse('series_detail', args=['moonwalkers']))
        self.assertEqual(resp.context['regulars_elo'][0]['rating'], 1800)
        self.assertEqual(resp.context['replay_count'], 0)
        _SeriesSiteSettings(elo_page='login', replays_public='off').save()
        resp = self.client.get(reverse('series_detail', args=['moonwalkers']))
        self.assertEqual(resp.context['regulars_elo'], [])

    def test_tournament_detail_badge_and_neighbours(self):
        resp = self.client.get(reverse('tournament_details', args=[105]))
        self.assertEqual(resp.context['series_previous'].id, 104)
        self.assertEqual(resp.context['series_next'].id, 106)
        self.assertContains(resp, reverse('series_detail', args=['moonwalkers']))
        resp = self.client.get(reverse('tournament_details', args=[300]))
        self.assertIsNone(resp.context['series'])

    def test_player_fragment(self):
        _TournamentSeries.objects.update(details_confirmed=True)     # "Home series" ignores guessed kinds
        resp = self.client.get(reverse('player_series_fragment', args=[self.ana.id]))
        self.assertContains(resp, 'Home series')
        row = resp.context['rows'][0]
        self.assertEqual((row['went'], row['best_streak'], row['current_streak']), (12, 12, 12))
        self.assertNotContains(self.client.get(reverse('player_series_fragment', args=[self.cy.id])), 'Series')

    def test_player_page_loads_fragment(self):
        with _mock.patch('main.views.TournamentResults'):
            self.assertContains(self.client.get(reverse('player_detail', args=[self.ana.id])),
                                reverse('player_series_fragment', args=[self.ana.id]))


class TournamentFilterTests(TournamentPagesTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        _Region.objects.create(id=10, name='Out of state')
        cls.weekly = _TournamentSeries.objects.create(name='MEAT', slug='meat', status='confirmed', kind='weekly')
        cls.monthly = _TournamentSeries.objects.create(name='SWEET MEAT', slug='sweet-meat', status='confirmed',
                                                       kind='monthly')
        cls.hidden = _TournamentSeries.objects.create(name='Hidden', slug='hidden', status='suggested', kind='weekly')
        cls.small = _SeriesEloTier.objects.create(name='Small weekly', min_entrants=0, k_multiplier=1.0)
        cls.large = _SeriesEloTier.objects.create(name='Large weekly', min_entrants=16, k_multiplier=1.1)
        cls.invite = _SeriesEloTier.objects.create(name='Invitational', min_entrants=None, k_multiplier=1.4)
        cls.season = PRSeason.objects.create(name='S1')
        make = Tournament.objects.create
        make(id=1, name='MEAT #1', date=_dt.date(2024, 3, 5), entrant_count=10, city='Ann Arbor', region_code_id=7,
             series=cls.weekly, pr_season=cls.season)
        make(id=2, name='MEAT #2', date=_dt.date(2025, 3, 12), entrant_count=20, city='Ann Arbor', region_code_id=7,
             series=cls.weekly, venue_name='Michigan Union')
        make(id=3, name='SWEET MEAT 1', date=_dt.date(2025, 6, 1), entrant_count=40, city='Ann Arbor', region_code_id=7,
             series=cls.monthly)
        make(id=4, name='Invite', date=_dt.date(2025, 7, 1), entrant_count=8, city='Detroit', region_code_id=7,
             elo_tier=cls.invite, series=cls.hidden)
        make(id=5, name='Big Ohio', date=_dt.date(2025, 8, 1), entrant_count=300, city='Columbus', region_code_id=10)
        make(id=6, name='No region', date=_dt.date(2025, 8, 2), entrant_count=None, city='Toronto')
        make(id=7, name='Netplay', date=_dt.date(2025, 9, 1), entrant_count=30, online=True, region_code_id=7)

    def ids(self, **params):
        resp = self.client.get(reverse('tournaments'), params)
        self.assertEqual(resp.status_code, 200)
        return sorted(t.id for t in resp.context['page_obj'])

    def test_online_hidden_by_default(self):
        self.assertEqual(self.ids(), [1, 2, 3, 4, 5, 6])
        self.assertIn(7, self.ids(online='1'))

    def test_series_shows_confirmed_only(self):
        self.assertEqual(self.ids(series='meat'), [1, 2])
        self.assertEqual(self.ids(series='hidden'), [])
        self.assertEqual(self.ids(series='none'), [4, 5, 6])

    def test_kind_is_not_a_filter(self):
        # Series kinds aren't classified reliably yet, so ?kind= is ignored.
        self.assertEqual(self.ids(kind='weekly'), [1, 2, 3, 4, 5, 6])

    def test_effective_tier(self):
        self.assertEqual(self.ids(tier=self.small.id), [1, 6])
        self.assertEqual(self.ids(tier=self.large.id), [2, 3, 5])
        self.assertEqual(self.ids(tier=self.invite.id), [4])

    def test_dates_year_and_season(self):
        self.assertEqual(self.ids(year='2024'), [1])
        self.assertEqual(self.ids(date_from='2025-06-01', date_to='2025-07-31'), [3, 4])
        self.assertEqual(self.ids(date_from='not-a-date'), [1, 2, 3, 4, 5, 6])
        self.assertEqual(self.ids(pr_season=self.season.id), [1])

    def test_place_size_and_region(self):
        self.assertEqual(self.ids(place='union'), [2])
        self.assertEqual(self.ids(place='detroit'), [4])
        self.assertEqual(self.ids(min_entrants='20', max_entrants='40'), [2, 3])
        self.assertEqual(self.ids(min_entrants='x'), [1, 2, 3, 4, 5, 6])
        self.assertEqual(self.ids(region='mi'), [1, 2, 3, 4])
        self.assertEqual(self.ids(region='out'), [5, 6])

    def test_combinations_and_links_keep_filters(self):
        self.assertEqual(self.ids(series='meat', year='2025', min_entrants='15'), [2])
        self.assertEqual(self.ids(region='mi', series='meat', tier=self.small.id), [1])
        resp = self.client.get(reverse('tournaments'), {'series': 'meat', 'view': 'cards', 'sort': 'name'})
        self.assertIn('series=meat', resp.context['sort_links']['date']['url'])
        self.assertIn('view=cards', resp.context['sort_links']['date']['url'])
        self.assertEqual(resp.context['view_links']['table'], '?sort=name&series=meat')
        self.assertTrue(resp.context['has_filters'])

    def test_replays_filter_only_when_visible(self):
        from main.models import ReplaySet
        ReplaySet.objects.create(tournament_id=2, is_published=True)
        ReplaySet.objects.create(tournament_id=3, is_published=False)
        self.assertEqual(self.ids(replays='1'), [1, 2, 3, 4, 5, 6])
        self.assertNotContains(self.client.get(reverse('tournaments')), 'Has replays')
        _SeriesSiteSettings(replays_public='public').save()
        self.assertEqual(self.ids(replays='1'), [2])
        self.assertContains(self.client.get(reverse('tournaments')), 'Has replays')

    def test_layouts_badges_and_htmx_partial(self):
        table = self.client.get(reverse('tournaments'))
        self.assertContains(table, 'class="series-badge"')
        self.assertNotContains(table, '>Hidden</a>')
        cards = self.client.get(reverse('tournaments'), {'view': 'cards'})
        self.assertContains(cards, 't-card')
        self.assertEqual(cards.context['paginator'].per_page, 24)
        partial = self.client.get(reverse('tournaments'), {'series': 'meat'},
                                  HTTP_HX_REQUEST='true', HTTP_HX_TARGET='tournament-results')
        self.assertNotContains(partial, '<form method="get"')
        self.assertContains(partial, 'MEAT #2')


class HomeThisWeekTests(TestCase):
    def test_strip_renders_with_no_tournaments(self):
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'This week in Michigan')
        self.assertContains(resp, 'No Michigan events')

    def test_strip_groups_by_confirmed_series(self):
        from main.views_series import this_week_strip
        _Region.objects.create(id=7, name='Michigan')
        today = _dt.date(2026, 12, 26)
        weekly = _TournamentSeries.objects.create(name='MEAT', slug='meat', status='confirmed')
        Tournament.objects.create(id=1, name='MEAT #1', date=today - _dt.timedelta(days=2), region_code_id=7,
                                  series=weekly, entrant_count=20)
        Tournament.objects.create(id=2, name='One-off', date=today - _dt.timedelta(days=1), region_code_id=7)
        Tournament.objects.create(id=3, name='Old', date=today - _dt.timedelta(days=9), region_code_id=7)
        strip = this_week_strip(today)
        self.assertEqual(strip['count'], 2)
        self.assertEqual([g['series'] for g in strip['groups']], [None, weekly])
        self.assertIn('date_from=2026-12-20', strip['link'])


class EloChartStylesPageTests(TestCase):
    def test_staff_only_and_renders(self):
        User = get_user_model()
        url = '/elo/chart-styles/'
        self.assertEqual(self.client.get(url).status_code, 302)
        User.objects.create_user('viewer', password='x')
        self.client.login(username='viewer', password='x')
        self.assertEqual(self.client.get(url).status_code, 403)
        User.objects.create_user('staff', password='x', is_staff=True)
        self.client.login(username='staff', password='x')
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Elo chart styles')


class EloKeyWinsAndSeasonTests(TestCase):
    """Top-10 hardest event wins, run odds, and the season window for PR charts."""

    def setUp(self):
        import datetime
        cache.clear()
        self.a = Player.objects.create(name='A')
        self.b = Player.objects.create(name='B')
        self.d = datetime.date

    def tearDown(self):
        cache.clear()

    def _rated(self, sid, t, winner, expected_a, date, a_before=1500, a_after=1510):
        from main.models import SetRating
        s = make_set(sid, self.a, self.b, winner, t)
        SetRating.objects.create(set=s, date=date, player1_before=a_before, player1_after=a_after,
                                 player2_before=1500, player2_after=1490, player1_expected=expected_a,
                                 tournament_k=1, margin_k=1)

    def test_run_odds_multiply_the_odds_of_what_happened(self):
        from main.elo_queries import player_elo_by_tournament
        t = make_tournament(1, date='2025-01-01')
        self._rated(1, t, self.a, 0.5, self.d(2025, 1, 1))
        self._rated(2, t, self.b, 0.8, self.d(2025, 1, 1))  # A lost a set it was 80% to win
        odds = player_elo_by_tournament(self.a.id)[t.id]['run_odds']
        self.assertAlmostEqual(odds, 0.5 * 0.2)

    def test_key_wins_are_the_lowest_odds_wins_only(self):
        from main.elo_queries import key_win_ids
        by_t = {i: {'run_odds': odds} for i, odds in enumerate([0.9, 0.05, 0.3, 0.01, 0.5], start=1)}
        placements = {1: 1, 2: 1, 3: 2, 4: 1, 5: 1}  # event 3 was not a win
        self.assertEqual(key_win_ids(by_t, placements, n=2), {4, 2})
        self.assertEqual(key_win_ids(by_t, placements, n=10), {1, 2, 4, 5})

    def test_season_window_starts_from_the_rating_going_in(self):
        from main.elo_queries import players_elo_window
        before = make_tournament(1, date='2024-12-01')
        inside = make_tournament(2, date='2025-02-01')
        self._rated(1, before, self.a, 0.5, self.d(2024, 12, 1), 1500, 1520)
        self._rated(2, inside, self.a, 0.5, self.d(2025, 2, 1), 1520, 1535)
        w = players_elo_window([self.a.id], self.d(2025, 1, 1), self.d(2025, 6, 30))[self.a.id]
        self.assertEqual(w['start'], 1520)
        self.assertEqual([(e['tid'], e['after'], e['delta']) for e in w['events']], [(2, 1535, 15)])

    def test_season_chart_fragment_gated_and_renders(self):
        from main.models import PRSeason, PRSeasonResult, SiteSettings
        from main.models import Region
        Region.objects.get_or_create(id=7, defaults={'name': 'Michigan'})
        season = PRSeason.objects.create(name='S', start_date='2025-01-01', end_date='2025-06-30', region_code_id=7)
        PRSeasonResult.objects.create(pr_season=season, player=self.a, rank='1')
        inside = make_tournament(2, date='2025-02-01')
        self._rated(2, inside, self.a, 0.5, self.d(2025, 2, 1), 1520, 1535)
        url = f'/elo/season/{season.id}/chart/'
        self.assertEqual(self.client.get(url).status_code, 404)
        SiteSettings(elo_analytics='public').save()
        r = self.client.get(url)
        self.assertContains(r, 'Elo across S')
        self.assertContains(r, "'elo-mode:pr', 'dates'")


class PrNotableTests(TestCase):
    """pr_notable = PR-eligible, or beat a PR-eligible player in the active season."""

    def setUp(self):
        from main.models import Region
        Region.objects.get_or_create(id=7, defaults={'name': 'Michigan'})
        self.season = PRSeason.objects.create(name='Now', start_date='2026-06-30', end_date='2026-12-31',
                                              is_active=True, region_code_id=7)
        self.old = PRSeason.objects.create(name='Old', start_date='2026-01-01', end_date='2026-06-29',
                                           is_active=False, region_code_id=7)
        self.star = Player.objects.create(name='Star', pr_eligible=True)
        self.upsetter = Player.objects.create(name='Upsetter')
        self.loser = Player.objects.create(name='Loser', pr_notable=True)   # notable by hand before
        self.old_hero = Player.objects.create(name='OldHero')
        t = make_tournament(1, date='2026-08-01')
        t.pr_season = self.season
        t.save()
        old_t = make_tournament(2, date='2026-03-01')
        old_t.pr_season = self.old
        old_t.save()
        make_set(1, self.upsetter, self.star, self.upsetter, t)          # counts
        make_set(2, self.loser, self.star, self.star, t)                 # lost: doesn't count
        make_set(3, self.old_hero, self.star, self.old_hero, old_t)      # other season
        make_set(4, self.loser, self.star, self.loser, t, pr_eligible=False)  # set not PR-eligible
        dq = make_set(5, self.old_hero, self.star, self.old_hero, t)
        dq.player2_score = -1
        dq.save()

    def test_rule(self):
        from main.pr_notable import notable_ids
        self.assertEqual(notable_ids(), {self.star.id, self.upsetter.id})

    def test_recompute_adds_and_removes(self):
        from main.pr_notable import recompute_pr_notable
        r = recompute_pr_notable()
        self.assertEqual(set(r['added']), {self.star.id, self.upsetter.id})
        self.assertEqual(r['removed'], [self.loser.id])
        self.assertEqual(set(Player.objects.filter(pr_notable=True).values_list('id', flat=True)),
                         {self.star.id, self.upsetter.id})

    @_override_settings(PR_NOTABLE_AUTO=True)
    def test_bulk_eligibility_actions_and_season_delete_recompute(self):
        # The admin actions use .update(), which sends no signals.
        user = _get_user_model().objects.create_superuser('pradmin', 'pr@x.com', 'pw')
        self.client.force_login(user)
        def notable():
            return set(Player.objects.filter(pr_notable=True).values_list('id', flat=True))
        url = reverse('admin:main_tournament_changelist')
        with _mock.patch('main.elo.request_recompute'):
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(url, {'action': 'mark_tournaments_pr_ineligible', '_selected_action': [1]})
            self.assertEqual(notable(), {self.star.id})                       # the only win no longer counts
            with _mock.patch('main.pr_notable.request_recompute') as again:
                self.client.post(url, {'action': 'mark_tournaments_pr_eligible', '_selected_action': [1]})
            self.assertTrue(again.called)
        with _mock.patch('main.pr_notable.request_recompute') as again:
            PRSeason.objects.create(name='Empty', start_date='2020-01-01', region_code_id=7)
            again.reset_mock()
            PRSeason.objects.get(name='Empty').delete()
        self.assertTrue(again.called)

    def test_dry_run_saves_nothing_and_no_active_season_is_a_no_op(self):
        from main.pr_notable import recompute_pr_notable
        recompute_pr_notable(dry_run=True)
        self.assertTrue(Player.objects.get(pk=self.loser.pk).pr_notable)
        PRSeason.objects.update(is_active=False)
        self.assertIsNone(recompute_pr_notable())
        self.assertTrue(Player.objects.get(pk=self.loser.pk).pr_notable)

    def test_eligibility_change_recomputes_after_commit(self):
        from django.test import override_settings
        with override_settings(PR_NOTABLE_AUTO=True):
            with self.captureOnCommitCallbacks(execute=True):
                self.loser.pr_eligible = True
                self.loser.save()
        notable = set(Player.objects.filter(pr_notable=True).values_list('id', flat=True))
        # Loser is eligible now (so notable), and Star beat Loser this season anyway.
        self.assertEqual(notable, {self.star.id, self.upsetter.id, self.loser.id})

    def test_saving_a_name_alone_does_not_queue_a_recompute(self):
        from django.test import override_settings
        with override_settings(PR_NOTABLE_AUTO=True):
            with self.captureOnCommitCallbacks() as callbacks:
                self.upsetter.name = 'Renamed'
                self.upsetter.save()
        self.assertEqual(len(callbacks), 0)

    def test_admin_button_previews_then_applies(self):
        User = get_user_model()
        User.objects.create_superuser('boss', 'b@x.com', 'x')
        self.client.login(username='boss', password='x')
        url = reverse('admin:main_player_recalculate_pr_notable')
        r = self.client.get(url)
        self.assertContains(r, 'Would be removed (1)')
        self.assertContains(r, 'Loser')
        self.assertTrue(Player.objects.get(pk=self.loser.pk).pr_notable)
        self.client.post(url)
        self.assertFalse(Player.objects.get(pk=self.loser.pk).pr_notable)

    def test_active_season_chart_uses_eligible_players(self):
        import datetime
        from main.models import SetRating, SiteSettings
        SiteSettings(elo_analytics='public').save()
        s = Set.objects.get(pk=1)
        SetRating.objects.create(set=s, date=datetime.date(2026, 8, 1), player1_before=1500, player1_after=1520,
                                 player2_before=1600, player2_after=1580, player1_expected=0.36,
                                 tournament_k=1, margin_k=1)
        r = self.client.get(f'/elo/season/{self.season.id}/chart/')
        self.assertContains(r, 'nominated for this PR')
        self.assertContains(r, 'Star')
        self.assertNotContains(r, 'Upsetter</span>')


class RankedElsewhereTests(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    def test_recent_national_and_regional_ranks_only(self):
        import datetime
        from main.models import Region
        from main.pr_notable import ranked_elsewhere_ids
        Region.objects.get_or_create(id=100, defaults={'name': 'National'})
        today = datetime.date(2026, 12, 26)
        recent = PRSeason.objects.create(name='SSBMRank 2025', end_date='2025-12-14', region_code_id=100)
        old = PRSeason.objects.create(name='SSBMRank 2022', end_date='2022-12-18', region_code_id=100)
        star = Player.objects.create(name='Star')
        faded = Player.objects.create(name='Faded')
        PRSeasonResult.objects.create(pr_season=recent, player=star, rank='5')
        PRSeasonResult.objects.create(pr_season=old, player=faded, rank='9')
        local = Player.objects.create(name='Raymond (#6, Chicagoland 2025 Act 3)')
        stale = Player.objects.create(name='Oldie (#2, Ohio 2021)')
        mi = Player.objects.create(name='Home (#3, Michigan 2026)')
        ids = ranked_elsewhere_ids(today)
        self.assertIn(star.id, ids)
        self.assertIn(local.id, ids)
        self.assertNotIn(faded.id, ids)
        self.assertNotIn(stale.id, ids)
        self.assertNotIn(mi.id, ids)


class JourneyNotableWinsTests(_JourneyV2Base):
    """v2 'notable wins': Elo upsets when Elo is visible, else wins over players
    ranked on the Michigan PR in effect at the event. Never Player.pr_notable."""

    def setUp(self):
        super().setUp()
        self._switch(journey_v2=True)
        self.opp.pr_notable = True
        self.opp.save()
        # T1 gets three more sets: a 20% win, a 30% win, a 60% win and a loss at 10%.
        self.others = [Player.objects.create(name=n) for n in ('Long', 'Shot', 'Fav', 'Beast')]
        for sid, opp, winner in ((11, self.others[0], self.me), (12, self.others[1], self.me),
                                 (13, self.others[2], self.me), (14, self.others[3], self.others[3])):
            make_set(sid, self.me, opp, winner, self.t[1])

    def _rate_t1(self):
        from main.models import SetRating
        for sid, expected in ((1, 0.5), (11, 0.2), (12, 0.3), (13, 0.6), (14, 0.1)):
            s = Set.objects.get(id=sid)
            after = 1520 if s.winner_id == self.me.id else 1490
            SetRating.objects.create(set=s, date=s.tournament.date, player1_before=1500, player1_after=after,
                                     player2_before=1500, player2_after=1500, player1_expected=expected,
                                     tournament_k=1, margin_k=1)

    def test_upsets_are_won_sets_at_or_below_35_percent_hardest_first(self):
        self._rate_t1()
        self._switch(elo_journey='public')
        _, data = self._api()
        t1 = data['journey'][0]
        self.assertEqual([(u['opp'], u['chance']) for u in t1['upsets']], [('Long', 0.2), ('Shot', 0.3)])
        self.assertEqual(t1['upsets'][0]['delta'], 20)
        self.assertNotIn('notable_wins', t1)                     # pr_notable is no longer used
        # 4 wins from 5 rated sets against 1.7 expected: outperformed
        self.assertEqual((t1['elo_rated_sets'], t1['elo_rated_wins'], t1['elo_expected_wins']), (5, 4, 1.7))
        self.assertTrue(t1['elo_outperformed'])
        self.assertEqual(data['journey'][1]['upsets'], [])
        self.assertFalse(data['journey'][1]['elo_outperformed'])   # no rated sets there

    def test_without_elo_wins_over_players_ranked_on_the_pr_in_effect(self):
        old = PRSeason.objects.create(name='2023 Power Rankings', start_date=_dt.date(2023, 1, 1),
                                      end_date=_dt.date(2023, 12, 31), region_code_id=7)
        cur = PRSeason.objects.create(name='2024 Winter Power Rankings', start_date=_dt.date(2024, 1, 1),
                                      end_date=_dt.date(2024, 6, 30), region_code_id=7)
        PRSeasonResult.objects.create(pr_season=old, player=self.others[0], rank='1')   # an old rank: ignored
        PRSeasonResult.objects.create(pr_season=cur, player=self.others[1], rank='4')
        PRSeasonResult.objects.create(pr_season=cur, player=self.others[2], rank='2')
        PRSeasonResult.objects.create(pr_season=cur, player=self.opp, rank='HM')         # not numbered: ignored
        _, data = self._api()
        t1 = data['journey'][0]
        self.assertFalse(data['elo_enabled'])
        self.assertNotIn('upsets', t1)
        self.assertNotIn('notable_wins', t1)
        self.assertEqual([(w['opp'], w['rank'], w['season']) for w in t1['pr_wins']],
                         [('Fav', 2, '2024 Winter'), ('Shot', 4, '2024 Winter')])
        # 2025 events fall after the covering season ended: the latest started season still applies
        self.assertEqual(data['journey'][1]['pr_wins'], [])

    def test_page_has_the_chapter_bar_and_map_tools_in_the_lead_layout(self):
        resp = self.client.get('/journey/')
        self.assertContains(resp, 'data-j="chapters"')
        self.assertContains(resp, 'data-j="threed"')
        self.assertContains(resp, 'data-j="info-notable-title"')
        resp = self.client.get('/journey/?layout=cinematic')
        self.assertNotContains(resp, 'data-j="chapters"')


# --- Series: confirmed details and managers (round 2) ------------------------------

class SeriesConfirmedDetailsTests(TournamentPagesTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.series = _TournamentSeries.objects.create(
            name='Fairlane', slug='fairlane', status='confirmed', kind='weekly', usual_weekday=3,
            venue_name='Guessed Hall', city='Dearborn', is_active=True)
        cls.other = _TournamentSeries.objects.create(name='MEAT', slug='meat', status='confirmed')
        for i in range(4):
            Tournament.objects.create(id=100 + i, name=f'Fairlane #{i + 1}', region_code=cls.michigan,
                                      date=_dt.date(2025, 1, 2) + _dt.timedelta(days=7 * i), series=cls.series)
            Set.objects.create(id=900 + i, player1=cls.ana, player2=cls.bo, player1_score=2, player2_score=1,
                               winner_id=cls.ana.id, tournament_id=100 + i)
        User = _get_user_model()
        cls.staff = User.objects.create_user('boss', 'boss@x.com', 'pw', is_staff=True)
        cls.to = User.objects.create_user('fairlane_to', 'to@x.com', 'pw')
        cls.other_to = User.objects.create_user('meat_to', 'mt@x.com', 'pw')
        cls.plain = User.objects.create_user('fan', 'fan@x.com', 'pw')
        cls.series.managers.add(cls.to)
        cls.other.managers.add(cls.other_to)

    def manage_url(self, series=None):
        return reverse('series_manage', args=[(series or self.series).slug])

    def form_data(self, **extra):
        data = {'name': 'Fairlane', 'description': '', 'is_active': 'on', 'schedule_day': '3', 'start_time': '19:30',
                'venue_name': 'Fairlane Town Center', 'venue_address': '18900 Michigan Ave', 'city': 'Dearborn',
                'schedule_notes': 'Bracket at 7:30', 'organizer': 'Tom', 'discord_url': 'https://discord.gg/x',
                'startgg_url': ''}
        data.update(extra)
        return data

    def test_home_series_needs_confirmed_details(self):
        url = reverse('player_series_fragment', args=[self.ana.id])
        self.assertNotContains(self.client.get(url), 'Home series')      # kind is still a guess
        self.client.force_login(self.to)
        self.client.post(self.manage_url(), self.form_data(kind='monthly'))
        self.assertNotContains(self.client.get(url), 'Home series')
        self.client.post(self.manage_url(), self.form_data(kind='weekly'))
        self.assertContains(self.client.get(url), 'Home series')
        self.client.post(self.manage_url(), self.form_data())            # left out: unchanged
        self.series.refresh_from_db()
        self.assertEqual(self.series.kind, 'weekly')

    def test_public_page_hides_guesses_until_confirmed(self):
        resp = self.client.get(reverse('series_detail', args=['fairlane']))
        html = resp.content.decode()
        self.assertNotIn('Guessed Hall', html)
        self.assertNotIn('Thursdays', html)
        self.assertNotIn('Suggested from event dates', html)
        self.assertNotIn('Add the real schedule', html)
        self.assertIn('Latest event: Jan 23, 2025', html)
        self.assertEqual(resp.context['data']['unique_players'], 2)
        listing = self.client.get(reverse('series_list')).content.decode()
        self.assertNotIn('Guessed Hall', listing)
        self.assertNotIn('Thursdays', listing)

    def test_public_page_shows_confirmed_details(self):
        _TournamentSeries.objects.filter(id=self.series.id).update(
            details_confirmed=True, schedule_day=3, start_time=_dt.time(19, 30), venue_name='Fairlane Town Center',
            venue_address='18900 Michigan Ave', schedule_notes='Bracket at 7:30', discord_url='https://discord.gg/x',
            is_active=False)
        html = self.client.get(reverse('series_detail', args=['fairlane'])).content.decode()
        for text in ('When and where', 'Thursdays at 7:30 PM', 'Fairlane Town Center', '18900 Michigan Ave',
                     'Bracket at 7:30', 'https://discord.gg/x', 'Inactive', 'openstreetmap.org'):
            self.assertIn(text, html)
        self.assertIn('Thursdays at 7:30 PM', self.client.get(reverse('series_list')).content.decode())

    def test_staff_see_suggestions_and_managers_see_prompt(self):
        self.client.force_login(self.staff)
        html = self.client.get(reverse('series_detail', args=['fairlane'])).content.decode()
        self.assertIn('Suggested from event dates', html)
        self.assertIn('Add the real schedule', html)
        self.client.force_login(self.to)
        html = self.client.get(reverse('series_detail', args=['fairlane'])).content.decode()
        self.assertIn('Add the real schedule', html)
        self.assertNotIn('Suggested from event dates', html)

    def test_manage_permissions(self):
        url = self.manage_url()
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/accounts/login/', resp['Location'])
        for user, code in ((self.plain, 403), (self.other_to, 403), (self.to, 200), (self.staff, 200)):
            self.client.force_login(user)
            self.assertEqual(self.client.get(url).status_code, code, user.username)
            self.assertEqual(self.client.post(url, self.form_data()).status_code, 302 if code == 200 else 403)
        self.client.force_login(self.other_to)
        self.assertEqual(self.client.get(self.manage_url(self.other)).status_code, 200)

    def test_first_visit_prefills_and_labels_guesses(self):
        self.client.force_login(self.to)
        resp = self.client.get(self.manage_url())
        form = resp.context['form']
        self.assertEqual(form.initial['schedule_day'], 3)
        self.assertTrue(form.fields['venue_name'].suggested)
        self.assertContains(resp, 'suggested, please check')

    def test_saving_sets_confirmed_fields(self):
        self.client.force_login(self.to)
        self.client.post(self.manage_url(), self.form_data())
        s = _TournamentSeries.objects.get(id=self.series.id)
        self.assertTrue(s.details_confirmed)
        self.assertEqual(s.details_updated_by, self.to)
        self.assertIsNotNone(s.details_updated_at)
        self.assertEqual((s.schedule_day, s.start_time, s.venue_name), (3, _dt.time(19, 30), 'Fairlane Town Center'))
        resp = self.client.get(self.manage_url())
        self.assertContains(resp, 'Last updated by <strong>fairlane_to</strong>')
        self.assertFalse(resp.context['form'].fields['venue_name'].suggested)

    def test_staff_only_fields_are_protected(self):
        self.client.force_login(self.to)
        resp = self.client.get(self.manage_url())
        self.assertNotIn('name', resp.context['form'].fields)
        self.assertNotIn('logo', resp.context['form'].fields)
        self.assertNotContains(resp, 'Managers can edit')
        self.client.post(self.manage_url(), self.form_data(name='Hijacked'))
        self.assertEqual(_TournamentSeries.objects.get(id=self.series.id).name, 'Fairlane')
        resp = self.client.post(self.manage_url(), {'action': 'add_manager', 'user_id': self.plain.id})
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(self.series.managers.filter(id=self.plain.id).exists())

    def test_staff_can_rename_and_assign_managers(self):
        self.client.force_login(self.staff)
        self.client.post(self.manage_url(), self.form_data(name='Fairlane Fight Night'))
        self.assertEqual(_TournamentSeries.objects.get(id=self.series.id).name, 'Fairlane Fight Night')
        resp = self.client.get(self.manage_url(), {'user_q': 'fan@'})
        self.assertEqual([u.username for u in resp.context['user_matches']], ['fan'])
        self.client.post(self.manage_url(), {'action': 'add_manager', 'user_id': self.plain.id})
        self.assertTrue(self.series.managers.filter(id=self.plain.id).exists())
        self.client.post(self.manage_url(), {'action': 'remove_manager', 'user_id': self.plain.id})
        self.assertFalse(self.series.managers.filter(id=self.plain.id).exists())

    def test_active_only_rule(self):
        from main.views_series import series_is_active
        today = _dt.date(2026, 12, 26)
        s = _TournamentSeries(is_active=False)
        self.assertTrue(series_is_active(s, today - _dt.timedelta(days=59), today))
        self.assertFalse(series_is_active(s, today - _dt.timedelta(days=61), today))
        self.assertFalse(series_is_active(s, None, today))
        confirmed = _TournamentSeries(details_confirmed=True, is_active=True)
        self.assertTrue(series_is_active(confirmed, today - _dt.timedelta(days=900), today))
        confirmed.is_active = False
        self.assertFalse(series_is_active(confirmed, today, today))
        # On the page: Fairlane's events are from 2025, so it drops out until confirmed as active.
        names = lambda: [s.name for s in self.client.get(reverse('series_list'), {'active': '1'}).context['series_list']]
        self.assertNotIn('Fairlane', names())
        _TournamentSeries.objects.filter(id=self.series.id).update(details_confirmed=True, is_active=True)
        self.assertIn('Fairlane', names())

    def test_account_page_lists_managed_series(self):
        self.client.force_login(self.to)
        resp = self.client.get(reverse('account_profile'))
        self.assertContains(resp, 'Series I manage')
        self.assertContains(resp, self.manage_url())


class SeriesGroupingKeepsConfirmedDetailsTests(SeriesDbTestBase):
    def test_grouping_and_imports_never_overwrite_confirmed_details(self):
        self.make_weekly(100, 'MEAT', _dt.date(2025, 1, 7), 6)
        self.group()
        meat = _TournamentSeries.objects.get(name='MEAT')
        self.assertEqual(meat.status, 'suggested')
        _TournamentSeries.objects.filter(id=meat.id).update(
            details_confirmed=True, venue_name='Michigan Union', city='Ann Arbor', usual_weekday=4,
            kind='other', is_active=False)
        self.make(106, 'MEAT #7', _dt.date(2025, 2, 18))
        self.group()
        _call_command('group_tournament_series', stdout=_StringIO())
        meat.refresh_from_db()
        self.assertEqual((meat.venue_name, meat.usual_weekday, meat.kind, meat.is_active),
                         ('Michigan Union', 4, 'other', False))
        self.assertEqual(Tournament.objects.get(id=106).series_id, meat.id)
        # Import-time assignment only sets the tournament's series.
        _TournamentSeries.objects.filter(id=meat.id).update(status='confirmed')
        new = self.make(107, 'MEAT #8', _dt.date(2025, 2, 25))
        self.assertEqual(_series.assign_series_for_tournament(new).id, meat.id)
        meat.refresh_from_db()
        self.assertEqual((meat.venue_name, meat.usual_weekday, meat.is_active), ('Michigan Union', 4, False))

# --- Tournament images (start.gg pictures for the journey map) ----------------------

def _thumb_png(size=(300, 200), color=(200, 30, 30)):
    from PIL import Image
    buf = _io.BytesIO()
    Image.new('RGB', size, color).save(buf, 'PNG')
    return buf.getvalue()


class _FakeResp:
    def __init__(self, status=200, json_data=None, content=b'', headers=None):
        self.status_code = status
        self._json = json_data
        self.content = content
        self.headers = headers or {}
        self.raw = None

    def json(self):
        return self._json


def _images_json(*images):
    return {'data': {'event': {'tournament': {'images': list(images)}}}}


class TournamentImagesTests(TestCase):
    def setUp(self):
        self.tmp = _tempfile.mkdtemp()
        self.override = _override(MEDIA_ROOT=self.tmp)
        self.override.enable()
        self.t = Tournament.objects.create(id=5001, name='Weekly #1', date=_dt.date(2025, 1, 1), slug='weekly-1')

    def tearDown(self):
        self.override.disable()
        _shutil.rmtree(self.tmp, ignore_errors=True)

    def test_pick_image_prefers_profile_then_smallest(self):
        from main.tournament_images import pick_image
        banner = {'url': 'b', 'type': 'banner', 'width': 1200, 'height': 400}
        small = {'url': 's', 'type': 'other', 'width': 100, 'height': 100}
        profile = {'url': 'p', 'type': 'profile', 'width': 500, 'height': 500}
        self.assertEqual(pick_image([banner, small, profile]), 'p')
        self.assertEqual(pick_image([banner, small]), 's')
        self.assertIsNone(pick_image([]))
        self.assertIsNone(pick_image(None))

    def test_thumbnail_is_a_small_square_png_and_rejects_non_images(self):
        from PIL import Image
        from main.tournament_images import THUMB_PX, make_thumbnail
        out = make_thumbnail(_thumb_png((300, 200)))
        img = Image.open(_io.BytesIO(out))
        self.assertEqual((img.format, img.size), ('PNG', (THUMB_PX, THUMB_PX)))
        self.assertIsNone(make_thumbnail(b'<html>not an image</html>'))

    def _patched(self, post=None, get=None):
        """Patch requests.post/get in main.tournament_images; the context value is
        {'post': mock, 'get': mock}."""
        import contextlib
        mocks = {'post': _mock.Mock(side_effect=post or []), 'get': _mock.Mock(side_effect=get or [])}

        @contextlib.contextmanager
        def cm():
            with _mock.patch.multiple('main.tournament_images.requests', **mocks):
                yield mocks
        return cm()

    def test_save_stores_url_and_local_copy_then_is_fill_only(self):
        from main.tournament_images import save_tournament_image
        post = [_FakeResp(json_data=_images_json({'url': 'https://img/x.png', 'type': 'profile'}))]
        get = [_FakeResp(content=_thumb_png(), headers={'Content-Type': 'image/png'})]
        with self._patched(post, get) as m:
            self.assertEqual(save_tournament_image(self.t, 'tok'), 'saved')
            self.assertEqual(m['post'].call_args.kwargs['json']['variables'], {'eventId': 5001})
        self.t.refresh_from_db()
        self.assertEqual(self.t.image_url, 'https://img/x.png')
        self.assertTrue(self.t.image.name.startswith('tournament_images/'))
        with self._patched() as m:                       # already has one: no requests
            self.assertEqual(save_tournament_image(self.t, 'tok'), 'skipped')
            m['post'].assert_not_called()

    def test_no_image_and_not_an_image(self):
        from main.tournament_images import save_tournament_image
        with self._patched([_FakeResp(json_data=_images_json())]):
            self.assertEqual(save_tournament_image(self.t, 'tok'), 'no-image')
        post = [_FakeResp(json_data=_images_json({'url': 'https://img/page', 'type': 'profile'}))]
        get = [_FakeResp(content=b'<html>', headers={'Content-Type': 'text/html'})]
        with self._patched(post, get):
            self.assertEqual(save_tournament_image(self.t, 'tok'), 'not-an-image')
        self.t.refresh_from_db()
        self.assertFalse(self.t.image)

    def test_backoff_retries_on_rate_limit(self):
        from main.tournament_images import RateLimited, with_backoff
        calls = []
        sleeps = []

        def flaky():
            calls.append(1)
            if len(calls) < 3:
                raise RateLimited()
            return 'ok'
        self.assertEqual(with_backoff(flaky, sleep=sleeps.append), 'ok')
        self.assertEqual(sleeps, [2.0, 4.0])

    def test_command_saves_logs_failures_and_supports_dry_run(self):
        from main.models import SyncErrorLog
        other = Tournament.objects.create(id=5002, name='Weekly #2', date=_dt.date(2025, 2, 1))
        Tournament.objects.create(id=5003, name='Netplay', date=_dt.date(2025, 3, 1), online=True)
        post = [_FakeResp(json_data=_images_json({'url': 'https://img/2.png', 'type': 'profile'})),   # 5002 (newest first)
                _FakeResp(status=500)]                                                                # 5001 fails
        get = [_FakeResp(content=_thumb_png(), headers={'Content-Type': 'image/png'})]
        out = _StringIO()
        with _mock.patch.dict(_os.environ, {'SMASHGG_TOKEN': 'tok'}), self._patched(post, get):
            _call_command('pull_tournament_images', '--delay', '0', stdout=out)
        other.refresh_from_db()
        self.assertTrue(other.image)
        self.assertIn('saved 1', out.getvalue())
        self.assertIn('error 1', out.getvalue())
        self.assertTrue(SyncErrorLog.objects.filter(error_message__contains='event 5001').exists())

        out = _StringIO()
        post = [_FakeResp(json_data=_images_json({'url': 'https://img/1.png', 'type': 'profile'}))]
        with _mock.patch.dict(_os.environ, {'SMASHGG_TOKEN': 'tok'}), self._patched(post) as m:
            _call_command('pull_tournament_images', '--dry-run', '--tournament', '5001', '--delay', '0', stdout=out)
            m['get'].assert_not_called()
        self.t.refresh_from_db()
        self.assertFalse(self.t.image)
        self.assertIn('would-save 1', out.getvalue())

    def test_which_image_shows(self):
        from django.core.files.base import ContentFile
        from main.models import TournamentSeries
        from main.tournament_images import tournament_image_url
        series = TournamentSeries.objects.create(name='Weekly', slug='weekly', status='suggested')
        series.logo.save('weekly.png', ContentFile(_thumb_png()), save=True)
        self.t.series = series
        self.t.save()
        self.assertIsNone(tournament_image_url(self.t))              # series not confirmed yet
        series.status = 'confirmed'
        series.save()
        self.assertEqual(tournament_image_url(Tournament.objects.get(id=5001)), series.logo.url)
        self.t.image.save('own.png', ContentFile(_thumb_png()), save=True)
        self.assertEqual(tournament_image_url(Tournament.objects.get(id=5001)), self.t.image.url)


class JourneyApiImageTests(_JourneyV2Base):
    def test_events_carry_their_picture(self):
        from django.core.files.base import ContentFile
        tmp = _tempfile.mkdtemp()
        try:
            with _override(MEDIA_ROOT=tmp):
                self._switch(journey_v2=True)
                self.t[2].image.save('2.png', ContentFile(_thumb_png()), save=True)
                _, data = self._api()
                self.assertEqual([bool(e['image']) for e in data['journey']], [False, True, False])
                self.assertTrue(data['journey'][1]['image'].startswith('/media/tournament_images/'))
        finally:
            _shutil.rmtree(tmp, ignore_errors=True)

    def test_page_has_the_camera_control(self):
        self._switch(journey_v2=True)
        resp = self.client.get('/journey/')
        self.assertContains(resp, 'data-camera="calm"')
        self.assertContains(resp, 'data-camera="cinematic"')


class ReviewFixTests(TestCase):
    """Regression tests for the end-of-session code review."""

    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    def test_ranked_elsewhere_on_leap_day(self):
        import datetime
        from main.pr_notable import ranked_elsewhere_ids
        self.assertEqual(ranked_elsewhere_ids(datetime.date(2028, 2, 29)), set())

    def test_review_swap_escapes_names(self):
        from main.views_series import _gone_html
        html = _gone_html(3, '<img src=x onerror=alert(1)> was deleted.')
        self.assertNotIn('<img', html)
        self.assertIn('&lt;img', html)

    def test_merge_moves_new_player_links(self):
        from main.models import Game, PlayerTagAlias, ReplaySet, UserProfile
        from main.views import merge_accounts
        main_p = Player.objects.create(name='Main')
        dup = Player.objects.create(name='Dup')
        other = Player.objects.create(name='Other')
        t = make_tournament(1)
        s = make_set(1, dup, other, dup, t)
        Game.objects.create(set=s, game_number=1, winner=dup)
        rs = ReplaySet.objects.create(tournament=t, player1=dup, player2=other)
        PlayerTagAlias.objects.create(player=dup, alias='dupper')
        user = get_user_model().objects.create_user('u', password='x')
        UserProfile.objects.create(user=user, player=dup)
        from unittest import mock
        with mock.patch('main.views.TournamentResults'):  # unmanaged table, absent in tests
            merge_accounts(main_p.id, dup.id)
        self.assertEqual(Game.objects.get().winner_id, main_p.id)
        self.assertEqual(ReplaySet.objects.get(pk=rs.pk).player1_id, main_p.id)
        self.assertEqual(PlayerTagAlias.objects.get().player_id, main_p.id)
        self.assertEqual(UserProfile.objects.get().player_id, main_p.id)

    def test_stage_tab_respects_analytics_access(self):
        from main.models import SiteSettings
        SiteSettings(stage_analytics='public', analytics_access='login').save()
        self.assertEqual(self.client.get('/analytics/tab/stages/').status_code, 302)

    def test_thumbnail_refuses_huge_images(self):
        import io
        from PIL import Image
        from main import tournament_images as ti
        buf = io.BytesIO()
        Image.new('RGB', (64, 64), 'red').save(buf, format='PNG')
        self.assertIsNotNone(ti.make_thumbnail(buf.getvalue()))
        old = ti.MAX_PIXELS
        ti.MAX_PIXELS = 1000
        try:
            self.assertIsNone(ti.make_thumbnail(buf.getvalue()))
        finally:
            ti.MAX_PIXELS = old


class QueryParamTests(SimpleTestCase):
    def test_bad_values_become_none(self):
        from main.query_params import safe_date, safe_year
        self.assertEqual(safe_date('2026-12-01'), _dt.date(2026, 12, 1))
        for bad in ('2026-13-45', '2026-02-30', '2026 Michigan Major', '', None):
            self.assertIsNone(safe_date(bad))
        self.assertEqual(safe_year('2026'), 2026)
        for bad in ('99999', '0', '-5', 'abc', '', None):
            self.assertIsNone(safe_year(bad))


class BadFilterValuesTests(_ReplayFixture):
    """Typed-in dates and years are ignored when they make no sense; they used to give a 500."""

    def test_pages_survive_bad_dates_and_years(self):
        self._level(stage_analytics='public')
        for url in ('/tournaments?year=99999', '/tournaments?date_from=2026-13-45', '/replays/?date_from=2026-13-45',
                    '/replays/?date_to=2026-02-30', '/analytics/tab/stages/?year=99999'):
            with _mock.patch('main.views.TournamentResults'):
                self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_upload_search_accepts_names_that_start_with_a_year(self):
        self._level(replay_upload=True)
        user = _get_user_model().objects.create_superuser('up', 'up@x.com', 'pw')
        self.client.force_login(user)
        t = make_tournament(8801, name='2026 Michigan Major', date='2026-12-05')
        url = reverse('replay_upload_tournament_search')
        for q in ('2026 Michigan Major', '2026-12-05', '2026-12', '2026-13-45'):
            resp = self.client.get(url, {'q': q})
            self.assertEqual(resp.status_code, 200, q)
            if q != '2026-13-45':
                self.assertContains(resp, t.name)

    def test_logged_out_visitors_are_told_replays_need_a_login(self):
        player = f'/player/{self.alpha.id}/?tab=replays'
        for level, link, teaser in (('login', True, True), ('off', False, False)):
            self._level(replays_public=level)
            with _mock.patch('main.views.TournamentResults'):
                html = self.client.get(player).content.decode()
            self.assertEqual(reverse('replay_login') in html, link, level)
            self.assertEqual('class="login-teaser' in html, teaser, level)
