"""URLs for stage and character analytics (switch: stage_analytics). Included from main/urls.py."""
from django.urls import path

from . import views_stages

urlpatterns = [
    path('analytics/tab/stages/', views_stages.analytics_stages, name='analytics_stages'),
    path('analytics/h2h/stages/', views_stages.h2h_stage_record, name='h2h_stage_record'),
    path('player/<int:pk>/stages/', views_stages.player_stages_tab, name='player_stages_tab'),
]
