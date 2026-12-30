"""Staff only: fill in a player's character or set their region to Michigan without leaving the page.

A character is only ever filled in, never replaced; the Edit button leads to the full form for that.
The last change to each player is kept in the session, so "Undo" can put back what was there.
"""
from django.contrib.admin.models import CHANGE, LogEntry
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import game_stats
from .models import MICHIGAN_REGION_CODE, Character, Player

SESSION_KEY, KEPT = 'quick_edit', 20      # changes that can still be undone
COLUMNS = {'character': 'main_char_id', 'region': 'region_code_id'}


def allowed(user):
    return user.is_staff and user.has_perm('main.change_player')


def choices(player, user, saved=None):
    """What the small buttons offer, or None when there is nothing to show."""
    if not allowed(user):
        return None
    characters = []
    if not player.main_char_id:
        games = {row['id']: row['games'] for row in
                 game_stats.player_character_usage(player.id, game_stats.make_scope(region='all'))['overall']}
        characters = sorted(Character.objects.exclude(icon_path=None).exclude(icon_path=''),
                            key=lambda c: (-games.get(c.id, 0), c.name))      # the ones they play come first
    michigan = player.region_code_id != MICHIGAN_REGION_CODE
    return {'characters': characters, 'michigan': michigan, 'saved': saved} if characters or michigan or saved else None


def _change(user, player, column, before, after):
    """Write one column, only if it still holds `before`. True when it was written."""
    done = Player.objects.filter(pk=player.pk, **{column: before}).update(**{column: after})
    if done:
        LogEntry.objects.log_actions(user.pk, [player], CHANGE, change_message=f'{column}: {before} to {after} (on the page)')
    return bool(done)


@require_POST
def quick_edit(request, pk):
    if not allowed(request.user):
        raise PermissionDenied
    player, sent, saved = get_object_or_404(Player, pk=pk), request.POST, None
    if 'undo' in sent:
        changes = request.session.get(SESSION_KEY, {})
        last = changes.pop(str(pk), None)
        if last:
            request.session[SESSION_KEY] = changes
            _change(request.user, player, COLUMNS[last['what']], last['after'], last['before'])
    else:
        if 'character' in sent:
            chosen = sent['character']
            what, before = 'character', None
            after = get_object_or_404(Character, pk=int(chosen) if chosen.isdecimal() and len(chosen) < 10 else 0).pk
        else:
            what, before, after = 'region', player.region_code_id, MICHIGAN_REGION_CODE
        if before != after and _change(request.user, player, COLUMNS[what], before, after):
            changes = request.session.get(SESSION_KEY, {})
            changes.pop(str(pk), None)
            changes[str(pk)] = {'what': what, 'before': before, 'after': after}
            request.session[SESSION_KEY] = dict(list(changes.items())[-KEPT:])
            saved = what

    if not request.headers.get('HX-Request'):
        return redirect('player_detail', pk=pk)
    if sent.get('from') == 'panel':
        from .views_browse import player_peek
        return player_peek(request, pk, saved=saved)
    player = Player.objects.select_related('main_char', 'secondary_char', 'region_code').get(pk=pk)
    return render(request, 'main/ui/_player_top.html', {'player': player, 'quick': choices(player, request.user, saved)})
