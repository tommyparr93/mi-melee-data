"""Small site pages: How Elo works, contact, robots.txt and the sitemap."""
from django.conf import settings
from django.contrib.sitemaps import Sitemap
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.cache import cache_control

from . import elo
from .look import new_look_only
from .models import MICHIGAN_REGION_CODE, PRSeason, Player, Tournament, TournamentSeries
from .site_settings import feature_enabled


@new_look_only
def how_elo_works(request):
    if not feature_enabled('elo_page', request.user):
        raise Http404
    # Two real examples, worked out by the same code that rates every set.
    favourite, underdog = 2000, 1800
    chance = elo.expected_score(favourite, underdog)
    k = elo.BASE_K * elo.margin_multiplier(2, 1)
    return render(request, 'main/ui/how_elo_works.html', {
        'favourite': favourite, 'underdog': underdog, 'chance': round(100 * chance),
        'expected_gain': round(k * (1 - chance)), 'upset_gain': round(k * chance),
        'new_player_sets': elo.PROVISIONAL_SETS, 'start': round(elo.DEFAULT_RATING),
    })


@new_look_only
def contact(request):
    if not settings.CONTACT_EMAIL:      # nothing to show until an address is set in .env
        raise Http404
    return render(request, 'main/ui/contact.html', {'email': settings.CONTACT_EMAIL})


# Pages that are private, endless or useless in search results.
NOT_FOR_ROBOTS = ('/admin/', '/accounts/', '/search/', '/seasons/', '/look/', '/ask-tom/', '/pr-table/',
                  '/tournament_form', '/join_duplicate', '/replays/file/', '/replays/download/', '/replays/upload')


@cache_control(max_age=3600)
def robots(request):
    lines = ['User-agent: *', *(f'Disallow: {path}' for path in NOT_FOR_ROBOTS), '',
             f'Sitemap: {request.build_absolute_uri(reverse("sitemap"))}', '']
    return HttpResponse('\n'.join(lines), content_type='text/plain')


class PageSitemap(Sitemap):
    """The main lists."""
    def items(self):
        return ['home', 'players', 'tournaments', 'series_list']

    def location(self, name):
        return reverse(name)


class PlayerSitemap(Sitemap):
    """Michigan players only: thousands of visitors have a set or two and little to show."""
    def items(self):
        return Player.objects.filter(region_code_id=MICHIGAN_REGION_CODE).order_by('id').only('id')

    def location(self, player):
        return reverse('player_detail', args=[player.id])


class EventSitemap(Sitemap):
    def items(self):
        return Tournament.objects.order_by('id').only('id')

    def location(self, event):
        return reverse('tournament_details', args=[event.id])


class SeriesSitemap(Sitemap):
    def items(self):
        return TournamentSeries.objects.filter(status='confirmed').order_by('id').only('id', 'slug')

    def location(self, series):
        return reverse('series_detail', args=[series.slug])


class SeasonSitemap(Sitemap):
    def items(self):
        return PRSeason.objects.filter(region_code_id=MICHIGAN_REGION_CODE).order_by('id').only('id')

    def location(self, season):
        return reverse('pr_season_details', args=[season.id])


SITEMAPS = {'pages': PageSitemap, 'players': PlayerSitemap, 'events': EventSitemap,
            'series': SeriesSitemap, 'seasons': SeasonSitemap}
