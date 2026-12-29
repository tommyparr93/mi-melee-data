"""Public replay URLs. Included from main/urls.py. Owned by the replay viewer workstream."""
from django.urls import path

from . import views_replays, views_replays_new as new
from .look import by_look, new_look_only

urlpatterns = [
    path('player/<int:pk>/replays/', by_look(new=new.player_tab, old=views_replays.player_replays_tab), name='player_replays_tab'),
    path('replays/', by_look(new=new.browse, old=views_replays.replay_browser), name='replay_browser'),
    path('replays/rs/<int:pk>/peek/', new_look_only(new.peek), name='replay_peek'),
    path('replays/set/<int:set_id>/', by_look(new=new.watch_set, old=views_replays.replay_set_watch), name='replay_set_watch'),
    path('replays/rs/<int:pk>/', by_look(new=new.watch_replay, old=views_replays.replay_rs_watch), name='replay_rs_watch'),
    path('replays/viewer/', views_replays.replay_viewer, name='replay_viewer'),
    path('replays/login/', views_replays.replay_login, name='replay_login'),
    path('replays/file/<int:game_id>.slp', views_replays.replay_file, name='replay_file'),
    path('replays/download/game/<int:game_id>.slp', views_replays.download_game, name='replay_download_game'),
    path('replays/download/set/<int:pk>.zip', views_replays.download_set, name='replay_download_set'),
    path('replays/download/tournament/<int:pk>.zip', views_replays.download_tournament,
         name='replay_download_tournament'),
    # Character animations for the viewer. Outside /static/ because runserver's
    # static handler owns that prefix; nginx can alias this path directly.
    path('replay-assets/zips/', views_replays.replay_zip_root, name='replay_zips_root'),
    path('replay-assets/zips/<str:name>.zip', views_replays.replay_zip, name='replay_zip'),
]
