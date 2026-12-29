"""Search on the new look: players (also by their other tags), events and series.

`search` serves both the short list under the top bar and the full results page.
"""
from django.db.models import Case, F, IntegerField, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Lower
from django.shortcuts import render

from .models import MICHIGAN_REGION_CODE, Player, PlayerTagAlias, Tournament, TournamentSeries
from .site_settings import feature_enabled

IN_BAR, ON_PAGE = 5, 20
SHORTEST = 2    # letters needed before the bar searches


def _closeness(query):
    """0 = the whole name, 1 = starts with it, 2 = a word starts with it, 3 = somewhere inside."""
    return Case(When(name__iexact=query, then=Value(0)), When(name__istartswith=query, then=Value(1)),
                When(name__icontains=' ' + query, then=Value(2)), default=Value(3), output_field=IntegerField())


def find_players(query, limit):
    """Best match first, then Michigan, then Elo. `other_tag` says why a different name matched."""
    from .replays.matching import norm     # aliases are stored in this cleaned-up form
    cleaned = norm(query)
    aliases = PlayerTagAlias.objects.filter(player=OuterRef('pk'))
    aliases = aliases.filter(alias__contains=cleaned) if cleaned else aliases.none()
    # Players are far fewer than sets, so a plain "contains" scan is fast enough.
    players = list(
        Player.objects.select_related('main_char', 'region_code', 'rating')
        .annotate(alias_hit=Subquery(aliases.order_by('alias').values('display')[:1]),
                  close=_closeness(query),
                  away=Case(When(region_code_id=MICHIGAN_REGION_CODE, then=Value(0)), default=Value(1),
                            output_field=IntegerField()))
        .filter(Q(name__icontains=query) | Q(alias_hit__isnull=False))
        .order_by('close', 'away', F('rating__rating').desc(nulls_last=True), Lower('name'))[:limit])
    for player in players:
        by_name = query.lower() in (player.name or '').lower()
        player.other_tag = None if by_name else player.alias_hit
    return players


def find_all(query, user, limit):
    query = (query or '').strip()[:100]
    if not query:
        return {'query': ''}
    return {
        'query': query,
        'players': find_players(query, limit),
        'events': (Tournament.objects.filter(Q(name__icontains=query) | Q(city__iexact=query)).select_related('series')
                   .order_by(F('date').desc(nulls_last=True), '-id')[:limit]),
        'series_found': (TournamentSeries.objects.filter(name__icontains=query, status='confirmed')
                         .annotate(close=_closeness(query)).order_by('close', '-is_active', Lower('name'))[:limit]),
        'show_elo': feature_enabled('elo_page', user),
    }


def search(request):
    query = (request.GET.get('q') or '').strip()
    if request.GET.get('bar'):   # typed in the top bar
        if len(query) < SHORTEST:
            query = ''
        return render(request, 'main/ui/_search.html', find_all(query, request.user, IN_BAR))
    return render(request, 'main/ui/search.html', find_all(query, request.user, ON_PAGE))
