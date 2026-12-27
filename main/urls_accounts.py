"""Account pages of our own, mounted at /accounts/ ahead of allauth's URLs."""
from django.urls import path

from . import views_accounts

urlpatterns = [
    path('profile/', views_accounts.account_profile, name='account_profile'),
    path('delete/', views_accounts.account_delete, name='account_delete'),
]
