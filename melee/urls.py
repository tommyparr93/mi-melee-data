"""
URL configuration for melee project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/4.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path('', include('main.urls')),
    path('admin/', admin.site.urls),
    # Viewer accounts: our own pages (profile, delete) first, then allauth's
    # (login, signup, logout, password, email).
    path('accounts/', include('main.urls_accounts')),
    path('accounts/', include('allauth.urls')),
]

# Friendly error pages on the new look (used when DEBUG is off).
handler404 = 'main.views_errors.not_found'
handler403 = 'main.views_errors.no_access'
handler500 = 'main.views_errors.server_error'

# Uploads are served by nginx in production; this is the local-dev fallback.
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
