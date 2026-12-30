"""Staff only: small edits without leaving the page.

Players: fill in a character, or set the region to Michigan.

A character is only ever filled in, never replaced; the Edit button leads to the full form for that.
The last change to each player is kept in the session, so "Undo" can put back what was there.

Sets that make a silly upset ("Fix"): leave the set out, or give a player a better starting Elo. Leaving out is the
set's own pr_eligible, so it goes for Elo and the power ranking alike. Both work out Elo again in the background.
"""
from django.contrib.admin.models import CHANGE, LogEntry
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from . import elo, game_stats
from .models import MICHIGAN_REGION_CODE, Character, EloSeedOverride, Player, PlayerRating, Set
from .records import set_counts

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


# --- a set that makes a silly upset ----------------------------------------------------

SOON = 'Saved. Elo changes in about a minute.'
MAY_SEED = ('main.add_eloseedoverride', 'main.change_eloseedoverride', 'main.delete_eloseedoverride')


def _count(user, played, on):
    if on != played.pr_eligible:
        played.pr_eligible = on
        played.save(update_fields=['pr_eligible'])
        LogEntry.objects.log_actions(user.pk, [played], CHANGE, change_message=f'pr_eligible: {not on} to {on} (on the page)')
        elo.request_recompute()


def _start(user, player, rating):
    """A starting Elo by hand, or None to go back to the automatic one. A note that is already there stays."""
    before = EloSeedOverride.objects.filter(player=player).first()
    was = before.rating if before else 'automatic'
    if rating is None:
        EloSeedOverride.objects.filter(player=player).delete()
    elif before:
        before.rating = rating
        before.save(update_fields=['rating'])
    else:
        EloSeedOverride.objects.create(player=player, rating=rating, note='Set on the page')
    LogEntry.objects.log_actions(user.pk, [player], CHANGE,
                                 change_message=f"starting Elo: {was} to {'automatic' if rating is None else rating} (on the page)")
    elo.request_recompute()


@require_http_methods(['GET', 'POST'])
def set_fix(request, pk):
    user, sent, note = request.user, request.POST, ''
    if not (user.is_staff and user.has_perm('main.change_set')):
        raise PermissionDenied
    played = get_object_or_404(Set.objects.select_related('player1', 'player2'), pk=pk)
    both = [player for player in (played.player1, played.player2) if player]
    if both and played.winner_id == both[-1].id:
        both.reverse()      # the winner first
    may_seed = user.has_perms(MAY_SEED)
    can_count = set_counts(played) and None not in (played.player1_score, played.player2_score)
    if request.method == 'POST':
        if 'count' in sent:
            if sent['count'] == 'no' or can_count:
                _count(user, played, sent['count'] != 'no')
                note = SOON
        elif may_seed:
            player = next((player for player in both if str(player.id) == sent.get('player')), None)
            start = sent.get('start') or ''
            if player and 'auto' in sent:
                _start(user, player, None)
                note = SOON
            elif player and start.isdecimal() and len(start) < 5 and int(start) <= 4000:
                _start(user, player, int(start))
                note = SOON
            else:
                note = 'A starting Elo is a number from 0 to 4000.'
        if not request.headers.get('HX-Request'):
            return redirect('tournament_details', pk=played.tournament_id) if played.tournament_id else redirect('home')
    ratings = PlayerRating.objects.in_bulk([player.id for player in both])
    by_hand = dict(EloSeedOverride.objects.filter(player__in=both).values_list('player_id', 'rating'))
    players = []
    for player in both if may_seed else []:
        rating = ratings.get(player.id)
        start = by_hand.get(player.id) or (rating and rating.seed_rating) or elo.DEFAULT_RATING
        players.append({'player': player, 'start': round(start), 'by_hand': player.id in by_hand, 'now': round(rating.rating) if rating else None})
    return render(request, 'main/ui/_set_fix.html', {'set': played, 'players': players, 'can_count': can_count, 'note': note})
