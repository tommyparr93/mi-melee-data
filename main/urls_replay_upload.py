"""Replay upload and review URLs (staff and Tournament Organizers). Owned by the replay backend workstream."""
from django.urls import path

from . import views_replay_upload as v, views_replays_new as new
from .look import by_look, new_look_only

urlpatterns = [
    path('replays/upload/', by_look(new=new.upload, old=v.replay_upload), name='replay_upload'),
    path('replays/upload/tournaments/', by_look(new=new.upload_events, old=v.replay_upload_tournament_search), name='replay_upload_tournament_search'),
    path('replays/uploads/', by_look(new=new.upload_list, old=v.replay_upload_list), name='replay_upload_list'),
    path('replays/uploads/<int:pk>/', by_look(new=new.upload_detail, old=v.replay_upload_detail), name='replay_upload_detail'),
    path('replays/uploads/<int:pk>/status/', by_look(new=new.upload_status, old=v.replay_upload_status), name='replay_upload_status'),
    path('replays/uploads/<int:pk>/players/', new_look_only(new.upload_players), name='replay_upload_players'),
    path('replays/uploads/<int:pk>/names/', new_look_only(new.upload_name), name='replay_upload_name'),
    path('replays/uploads/<int:pk>/publish/', by_look(new=new.publish, old=v.replay_upload_publish), name='replay_upload_publish'),
    path('replays/uploads/<int:pk>/unpublish/', by_look(new=new.unpublish, old=v.replay_upload_unpublish), name='replay_upload_unpublish'),
    path('replays/uploads/<int:pk>/retry/', by_look(new=new.retry, old=v.replay_upload_retry), name='replay_upload_retry'),
    path('replays/uploads/<int:pk>/sets/<int:rs_id>/match/', by_look(new=new.set_match, old=v.replay_set_match), name='replay_set_match'),
    path('replays/uploads/<int:pk>/sets/<int:rs_id>/publish/', by_look(new=new.set_publish, old=v.replay_set_publish), name='replay_set_publish'),
    path('replays/uploads/<int:pk>/games/<int:game_id>/swap/', by_look(new=new.game_swap, old=v.replay_game_swap), name='replay_game_swap'),
]
