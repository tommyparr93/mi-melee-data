"""URLs for the Elo feature. Included from main/urls.py. Owned by the Elo workstream."""
from django.urls import path

from . import views_elo

urlpatterns = [
    path('player/<int:pk>/elo/tile/', views_elo.player_elo_tile, name='player_elo_tile'),
    path('player/<int:pk>/elo/', views_elo.player_elo_tab, name='player_elo_tab'),
]
