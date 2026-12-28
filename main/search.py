"""The top bar search: players, events and series in one short list."""
from django.db.models import Case, F, IntegerField, Value, When
from django.db.models.functions import Lower

from .models import MICHIGAN_REGION_CODE, Player, Tournament, TournamentSeries
from .site_settings import feature_enabled


def _closeness(query):
    """0 = the whole name, 1 = starts with it, 2 = found somewhere inside."""
    return Case(When(name__iexact=query, then=Value(0)), When(name__istartswith=query, then=Value(1)),
                default=Value(2), output_field=IntegerField())


def quick_search(query, user, per_group=5):
    query = (query or '').strip()
    if not query:
        return {'query': ''}
    show_elo = feature_enabled('elo_page', user)
    players = (Player.objects.filter(name__icontains=query).select_related('main_char', 'region_code', 'rating')
               .annotate(close=_closeness(query),
                         away=Case(When(region_code_id=MICHIGAN_REGION_CODE, then=Value(0)), default=Value(1),
                                   output_field=IntegerField()))
               .order_by('close', 'away', F('rating__rating').desc(nulls_last=True), Lower('name'))[:per_group])
    events = (Tournament.objects.filter(name__icontains=query).select_related('series')
              .order_by(F('date').desc(nulls_last=True), '-id')[:per_group])
    series = (TournamentSeries.objects.filter(name__icontains=query, status='confirmed')
              .annotate(close=_closeness(query)).order_by('close', '-is_active', Lower('name'))[:3])
    return {'query': query, 'players': players, 'events': events, 'series_found': series, 'show_elo': show_elo}
