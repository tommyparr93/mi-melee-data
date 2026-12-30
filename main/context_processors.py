from django.conf import settings
from django.db.models import F

from .models import PRSeason, MICHIGAN_REGION_CODE


def active_pr_instance(request):
    active_instance = PRSeason.objects.filter(is_active=True).first()
    # "Current MI PR" points at the most recent *finished* (not active)
    # Michigan season — newest by start date, NULL start dates last.
    current_mi_pr_season = (
        PRSeason.objects
        .filter(is_active=False, region_code_id=MICHIGAN_REGION_CODE)
        .order_by(F('start_date').desc(nulls_last=True), '-id')
        .first()
    )
    return {
        'current_pr': active_instance,
        'current_mi_pr_season': current_mi_pr_season,
    }


def site_look(request):
    """`new_look` (is this the new look) and `can_switch_look` (staff may flip it)."""
    from .look import can_switch, new_look
    return {'new_look': new_look(request), 'can_switch_look': can_switch(request), 'contact_email': settings.CONTACT_EMAIL}


def site_features(request):
    """`features` (may this user see each feature) and `feature_locks` (exists but needs login)."""
    from .site_settings import FeatureView, feature_locks, get_site_settings
    user = getattr(request, 'user', None)
    return {'features': FeatureView(get_site_settings(), user), 'feature_locks': feature_locks(user)}
