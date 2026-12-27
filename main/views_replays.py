"""Public replay pages (viewer, browser, player/tournament integration).

Gate every public view with main.site_settings.feature_required('replays_public').
Stubs below exist so the player page hooks resolve; the viewer workstream replaces them.
"""
from django.http import HttpResponse

from .site_settings import feature_required


@feature_required('replays_public')
def player_replays_tab(request, pk):
    """HTMX fragment for the Replays tab on the player page (loaded into #table-content)."""
    return HttpResponse('')


@feature_required('replays_public')
def replay_set_watch(request, set_id):
    """Watch page for a linked Set (stub)."""
    from django.http import Http404
    raise Http404
