"""PR notable: kept in step with the active PR season automatically.

A player is PR notable when, in the active season, they are PR-eligible
(nominated for a PR spot) or they beat a PR-eligible player in a PR-eligible
set (DQs don't count). With no active season nothing changes.

recompute_pr_notable() does the update (two UPDATE queries). It runs:
  * after a Player's pr_eligible changes, a PR season is saved, or a Set is
    saved or deleted (signals in main/signals.py, once per transaction),
  * after a tournament import (data_entry.enter_tournament) and a merge,
  * from the "Recalculate PR notable" button on the Player admin list, and
  * `manage.py recompute_pr_notable`.
settings.PR_NOTABLE_AUTO = False turns the automatic runs off (tests do).
pr_notable is read-only in admin because hand edits would be overwritten.
"""
from django.db import transaction

from .models import Player, PRSeason, Set


def active_season():
    return PRSeason.objects.filter(is_active=True).order_by('-start_date').first()


def notable_ids(season=None):
    """Ids that should be PR notable for this season, or None with no active season."""
    season = season or active_season()
    if season is None:
        return None
    eligible = set(Player.objects.filter(pr_eligible=True).values_list('id', flat=True))
    ids = set(eligible)
    sets = (Set.objects.filter(tournament__pr_season=season, pr_eligible=True, winner_id__isnull=False)
            .exclude(player1_score=-1).exclude(player2_score=-1)
            .values_list('player1_id', 'player2_id', 'winner_id'))
    for p1, p2, winner in sets.iterator():
        loser = p2 if winner == p1 else p1 if winner == p2 else None
        if loser in eligible:
            ids.add(winner)
    return ids


def recompute_pr_notable(dry_run=False):
    """Bring pr_notable in line with notable_ids(). Returns
    {'season', 'added': [...ids], 'removed': [...ids], 'total'} or None with no active season."""
    season = active_season()
    ids = notable_ids(season)
    if ids is None:
        return None
    current = set(Player.objects.filter(pr_notable=True).values_list('id', flat=True))
    added, removed = sorted(ids - current), sorted(current - ids)
    if not dry_run:
        with transaction.atomic():
            if removed:
                Player.objects.filter(id__in=removed).update(pr_notable=False)
            if added:
                Player.objects.filter(id__in=added).update(pr_notable=True)
    return {'season': season, 'added': added, 'removed': removed, 'total': len(ids)}


def request_recompute():
    """Recompute once the current transaction commits (several requests in one
    transaction run it once). Off when settings.PR_NOTABLE_AUTO is False."""
    from django.conf import settings
    if not getattr(settings, 'PR_NOTABLE_AUTO', True):
        return
    conn = transaction.get_connection()
    if any(getattr(entry[1], 'pr_notable_recompute', False) for entry in conn.run_on_commit):
        return

    def fire():
        recompute_pr_notable()
    fire.pr_notable_recompute = True
    transaction.on_commit(fire)


# --- Ranked elsewhere ---------------------------------------------------------
# Out-of-state players worth highlighting in PR work even though they never met a
# Michigan PR-eligible player: on a recent SSBMRank list, or carrying a recent
# regional PR note in their tag ("Tag (#6, Chicagoland 2025 Act 3)").

RANKED_ELSEWHERE_YEARS = 2


def against_notable(rows):
    """The rows (views_event.side_of) of sets that count for the power ranking against a player who
    matters to it: PR notable, or ranked elsewhere. This is what "PR view" shows."""
    elsewhere = ranked_elsewhere_ids()
    return [r for r in rows if r['pr_eligible'] and r['opponent']
            and (r['opponent'].pr_notable or r['opponent'].id in elsewhere)]


def ranked_elsewhere_ids(today=None):
    """Player ids ranked nationally or in another region within RANKED_ELSEWHERE_YEARS.
    Cached for an hour (ranking lists change a few times a year)."""
    import datetime
    from django.core.cache import cache
    from .elo import parse_regional_note
    from .models import NATIONAL_REGION_CODE, PRSeasonResult

    today = today or datetime.date.today()
    key = f'ranked_elsewhere:{today.isoformat()}'
    ids = cache.get(key)
    if ids is not None:
        return ids
    try:
        since = today.replace(year=today.year - RANKED_ELSEWHERE_YEARS)
    except ValueError:  # 29 February in a non-leap target year
        since = today.replace(year=today.year - RANKED_ELSEWHERE_YEARS, day=28)
    ids = set(PRSeasonResult.objects.filter(pr_season__region_code_id=NATIONAL_REGION_CODE,
                                            pr_season__end_date__gte=since).values_list('player_id', flat=True))
    for pid, name in Player.objects.filter(name__contains='(#').values_list('id', 'name'):
        note = parse_regional_note(name)
        if note and (note[2] is None or note[2] >= since.year):
            ids.add(pid)
    cache.set(key, ids, 3600)
    return ids
