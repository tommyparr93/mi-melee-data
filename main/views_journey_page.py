"""The Journey page on the new look: /journey/."""
from .views import JourneyView


def journey(request):
    return JourneyView.as_view()(request)
