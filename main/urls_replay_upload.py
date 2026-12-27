"""Replay upload and review URLs (staff and Tournament Organizers). Owned by the replay backend workstream."""
from django.urls import path

from . import views_replay_upload as v

urlpatterns = [
    path('replays/upload/', v.replay_upload, name='replay_upload'),
    path('replays/upload/tournaments/', v.replay_upload_tournament_search, name='replay_upload_tournament_search'),
    path('replays/uploads/', v.replay_upload_list, name='replay_upload_list'),
    path('replays/uploads/<int:pk>/', v.replay_upload_detail, name='replay_upload_detail'),
    path('replays/uploads/<int:pk>/status/', v.replay_upload_status, name='replay_upload_status'),
    path('replays/uploads/<int:pk>/publish/', v.replay_upload_publish, name='replay_upload_publish'),
    path('replays/uploads/<int:pk>/unpublish/', v.replay_upload_unpublish, name='replay_upload_unpublish'),
    path('replays/uploads/<int:pk>/retry/', v.replay_upload_retry, name='replay_upload_retry'),
    path('replays/uploads/<int:pk>/sets/<int:rs_id>/match/', v.replay_set_match, name='replay_set_match'),
    path('replays/uploads/<int:pk>/sets/<int:rs_id>/publish/', v.replay_set_publish, name='replay_set_publish'),
    path('replays/uploads/<int:pk>/games/<int:game_id>/swap/', v.replay_game_swap, name='replay_game_swap'),
]
