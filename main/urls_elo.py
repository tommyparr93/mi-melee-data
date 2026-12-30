"""URLs for the Elo feature. Included from main/urls.py. Owned by the Elo workstream."""
from django.urls import path

from . import views_elo, views_rankings, views_stats_elo
from .look import by_look

urlpatterns = [
    path('player/<int:pk>/elo/tile/', views_elo.player_elo_tile, name='player_elo_tile'),
    path('player/<int:pk>/elo/', views_elo.player_elo_tab, name='player_elo_tab'),
    path('elo/', by_look(new=views_rankings.elo_list, old=views_elo.elo_leaderboard), name='elo_leaderboard'),
    path('elo/player/<int:pk>/chart/', by_look(new=views_stats_elo.elo_line, old=views_elo.elo_player_chart), name='elo_player_chart'),
    path('analytics/tab/elo/', views_elo.analytics_elo, name='analytics_elo'),
    path('elo/chart-styles/', views_elo.elo_chart_styles, name='elo_chart_styles'),
    path('elo/season/<int:season_id>/chart/', views_elo.elo_season_chart, name='elo_season_chart'),
]
