"""Small display helpers for pages on the new look (templates that extend base_new.html)."""
import functools
import os
import re

from django import template
from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.db.models import Max
from django.templatetags.static import static
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from main import elo
from main.models import Tournament
from main.tournament_images import tournament_image_url

from .pr_badges import build_badge_map, clean_tag

register = template.Library()


@functools.lru_cache(maxsize=None if not settings.DEBUG else 0)
def _changed(path):
    full = finders.find(path)
    return int(os.path.getmtime(full)) if full else None


@register.simple_tag
def asset(path):
    """A static file's URL with its last-changed time, so browsers never keep an old copy after a deploy."""
    changed = _changed(path)
    return f'{static(path)}?v={changed}' if changed else static(path)


@register.filter
def show_name(player_or_name):
    """A player's name the way pages show it: no hand-typed ranking note, national ("(#20, SSBM
    Rank 2025)") or regional ("(#3, Utah Q1 2025)", "(Chicago #5)"). Other brackets stay."""
    name = getattr(player_or_name, 'name', player_or_name)
    cleaned = clean_tag(name)
    if not cleaned:     # a few old accounts have no tag at all
        return 'No name'
    for note in elo._REGIONAL_NOTES:
        cleaned = note.sub('', cleaned).strip() or cleaned
    return cleaned


@register.simple_tag(takes_context=True)
def absolute(context, url):
    """A full address (https://...), which link previews need."""
    request = context.get('request')
    return request.build_absolute_uri(url) if request and url else url or ''


@register.simple_tag
def results_through():
    """Date of the newest event we have, for the footer. Looked up every ten minutes."""
    return cache.get_or_set('ui:results_through', lambda: Tournament.objects.aggregate(d=Max('date'))['d'], 600)


@register.simple_tag(takes_context=True)
def nav_on(context, *url_names):
    """aria-current for a top bar link when the open page is one of these URL names."""
    match = getattr(context.get('request'), 'resolver_match', None)
    return mark_safe('aria-current="page"') if match and match.url_name in url_names else ''


@register.filter
def commas(number):
    return f'{number:,}' if isinstance(number, int) else number


@register.filter
def delta(change):
    """An Elo change as a pill: arrow, number, and a word for screen readers. Nothing for None."""
    if change is None:
        return ''
    rounded = round(change)
    kind, arrow, word = (('up', '▲', 'gained') if rounded > 0 else
                         ('down', '▼', 'lost') if rounded < 0 else ('flat', '', 'no change'))
    return format_html('<span class="delta {}"><i aria-hidden="true">{}</i><span class="sr">{} </span><b>{}</b></span>',
                       kind, arrow, word, abs(rounded))


@register.simple_tag
def art_url(tournament):
    return tournament_image_url(tournament)


@register.inclusion_tag('main/ui/_art.html')
def event_art(tournament, size=''):
    """An event's picture (or its series' logo), with initials when there is none."""
    return {'src': tournament_image_url(tournament), 'initials': initials(tournament.name), 'size': size}


@register.inclusion_tag('main/ui/_art.html')
def series_art(series, size=''):
    return {'src': series.logo.url if series.logo else None, 'initials': initials(series.name), 'size': size}


def initials(name):
    words = re.sub(r'[^A-Za-z0-9 ]', '', name or '').split()
    return ''.join(word[0] for word in words[:2]).upper()


@register.simple_tag(takes_context=True)
def pr_tag(context, player):
    """The player's ranking as a small tag. Same rules (and one lookup per request) as pr_badges."""
    request = context.get('request')
    badges = getattr(request, '_pr_badge_map', None)
    if badges is None:
        badges = build_badge_map()
        if request is not None:
            request._pr_badge_map = badges
    badge = badges.get(getattr(player, 'pk', player))
    if not badge:
        return ''
    return format_html('<span class="prtag{}" title="{}{}">{}</span>', '' if badge['current'] else ' old',
                       badge['title'], '' if badge['current'] else ' (not on the latest list)', badge['text'])
