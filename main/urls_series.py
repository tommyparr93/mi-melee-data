from django.urls import path

from . import views_browse, views_series
from .look import by_look, new_look_only

urlpatterns = [
    path('series/', by_look(new=views_browse.series_list, old=views_series.series_list), name='series_list'),
    path('series/review/', views_series.series_review, name='series_review'),
    path('series/review/<int:pk>/<slug:action>/', views_series.series_action, name='series_action'),
    path('series/player/<int:player_id>/', views_series.player_series_fragment, name='player_series_fragment'),
    path('series/<slug:slug>/', by_look(new=views_browse.series_page, old=views_series.series_detail), name='series_detail'),
    path('series/<slug:slug>/peek/', new_look_only(views_browse.series_peek), name='series_peek'),
    path('series/<slug:slug>/manage/', views_series.series_manage, name='series_manage'),
]
