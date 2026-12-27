"""Viewer account pages that allauth doesn't provide: the account overview and
delete-my-account. allauth handles login, signup, passwords and email."""
from django import forms
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from main.accounts import get_profile, usage_today


class DeleteAccountForm(forms.Form):
    password = forms.CharField(label='Your password', widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}))
    confirm = forms.BooleanField(label='I understand this deletes my account and cannot be undone.')

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_password(self):
        password = self.cleaned_data['password']
        if not self.user.check_password(password):
            raise forms.ValidationError('That password is not right.')
        return password


def _email_addresses(user):
    from allauth.account.models import EmailAddress
    return list(EmailAddress.objects.filter(user=user).order_by('-primary', 'email'))


@login_required
def account_profile(request):
    profile = get_profile(request.user)
    return render(request, 'account/profile.html', {
        'profile': profile,
        'usage': usage_today(request.user),
        'email_addresses': _email_addresses(request.user),
    })


@login_required
def account_delete(request):
    # Staff accounts hold admin rights; remove those in Django admin on purpose.
    if request.user.is_staff:
        return render(request, 'account/delete.html', {'staff_blocked': True})
    form = DeleteAccountForm(request.user, request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = request.user
        username = user.username
        logout(request)
        user.delete()   # cascades to UserProfile and DailyUsage; replay uploads keep, uploader blanked
        messages.success(request, f'The account "{username}" has been deleted.')
        return redirect('home')
    return render(request, 'account/delete.html', {'form': form})
