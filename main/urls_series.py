from django.urls import path

from . import views_series

urlpatterns = [
    path('series/', views_series.series_list, name='series_list'),
    path('series/review/', views_series.series_review, name='series_review'),
    path('series/review/<int:pk>/<slug:action>/', views_series.series_action, name='series_action'),
    path('series/player/<int:player_id>/', views_series.player_series_fragment, name='player_series_fragment'),
    path('series/<slug:slug>/', views_series.series_detail, name='series_detail'),
    path('series/<slug:slug>/manage/', views_series.series_manage, name='series_manage'),
]
