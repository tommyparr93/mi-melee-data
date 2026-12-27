"""Views for the Elo feature. Gate every public view with main.site_settings.feature_required.

Stubs below exist so the player page hooks resolve; the Elo workstream replaces them.
"""
from django.http import HttpResponse

from .site_settings import feature_required


@feature_required('elo_player_tile')
def player_elo_tile(request, pk):
    """HTMX fragment for the player header (loaded into #player-elo-tile)."""
    return HttpResponse('')


@feature_required('elo_player_tab')
def player_elo_tab(request, pk):
    """HTMX fragment for the Elo tab (loaded into #table-content)."""
    return HttpResponse('')
