"""Template helpers for viewer accounts.

    {% load account_extras %}
    <a href="{% login_url_next %}">Log in</a>          next = this page
    <a href="{% signup_url_next %}">Sign up</a>
    {% login_url_next '/replays/' %}                   explicit next
    {% include 'main/partials/login_teaser.html' with message='Log in to watch replays' %}
"""
from django import template
from django.conf import settings
from django.urls import reverse

from main.accounts import login_url_with_next

register = template.Library()


@register.simple_tag(takes_context=True)
def login_url_next(context, next_url=None):
    return login_url_with_next(context.get('request'), next_url)


@register.simple_tag(takes_context=True)
def signup_url_next(context, next_url=None):
    return login_url_with_next(context.get('request'), next_url, base=reverse('account_signup'))


@register.simple_tag
def email_enabled():
    """True once a real email backend is configured (settings.EMAIL_ENABLED)."""
    return getattr(settings, 'EMAIL_ENABLED', False)


@register.filter
def add_class(bound_field, css):
    """Render a form field's widget with extra CSS classes."""
    existing = bound_field.field.widget.attrs.get('class', '')
    if bound_field.errors:
        css = f'{css} is-invalid'
    return bound_field.as_widget(attrs={'class': f'{existing} {css}'.strip()})


@register.filter
def is_honeypot(bound_field):
    return bound_field.name == getattr(settings, 'ACCOUNT_SIGNUP_FORM_HONEYPOT_FIELD', None)


@register.filter
def is_checkbox(bound_field):
    return bound_field.field.widget.input_type == 'checkbox' if hasattr(bound_field.field.widget, 'input_type') else False
