"""Small read helpers other features use to link to replays. Stable API (see main/FEATURES.md)."""
from django.urls import reverse


def published_replay_set_ids(set_ids):
    """The subset of these Set ids that have a published replay."""
    from main.models import ReplaySet
    set_ids = [i for i in set_ids if i is not None]
    if not set_ids:
        return set()
    return set(ReplaySet.objects.filter(set_id__in=set_ids, is_published=True).values_list('set_id', flat=True))


def replay_url_for_set(set_id):
    """Watch page for a linked Set (route owned by the viewer workstream)."""
    return reverse('replay_set_watch', args=[set_id])
