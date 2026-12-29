"""django-allauth adapter (settings.ACCOUNT_ADAPTER)."""
from allauth.account.adapter import DefaultAccountAdapter


class ClosedSignupAdapter(DefaultAccountAdapter):
    """Nobody can sign up: staff make accounts at /admin/auth/user/add/.

    allauth asks this before it shows the sign-up page or takes a post, and shows
    account/signup_closed.html instead. Logging in is not affected."""

    def is_open_for_signup(self, request):
        return False
