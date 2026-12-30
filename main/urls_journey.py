"""URLs for the journey feature. Included from main/urls.py. Owned by the journey workstream."""
import re

from django.conf import settings
from django.urls import path, re_path

from . import views_journey, views_journey_page

urlpatterns = [
    path('journey/api/', views_journey.journey_api, name='journey_api'),
    path('journey/trips/', views_journey_page.journey_trips, name='journey_trips'),
    path('journey/players/', views_journey_page.journey_players, name='journey_players'),
]

# Map files (basemap, fonts, sprites) at MAP_FILES_URL. The view only answers when
# DEBUG is on; in production nginx serves this prefix. Skipped when MAP_FILES_URL
# points at another host.
_prefix = (getattr(settings, 'MAP_FILES_URL', '/maps/') or '').strip('/')
if _prefix and '://' not in getattr(settings, 'MAP_FILES_URL', ''):
    urlpatterns.append(
        re_path(rf'^{re.escape(_prefix)}/(?P<path>.+)$', views_journey.map_files, name='journey_map_files'))
