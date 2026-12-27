"""Public replay URLs. Included from main/urls.py. Owned by the replay viewer workstream."""
from django.urls import path

from . import views_replays

urlpatterns = [
    path('player/<int:pk>/replays/', views_replays.player_replays_tab, name='player_replays_tab'),
    path('replays/set/<int:set_id>/', views_replays.replay_set_watch, name='replay_set_watch'),
]
