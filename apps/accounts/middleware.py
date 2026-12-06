from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import urlencode

from . import twofactor

# Pages a person may open while their second step is still outstanding.
OPEN_PREFIXES = ("/security/two-factor/", "/admin/logout/", "/static/", "/healthz", "/portal/")


class TwoFactorMiddleware:
    """Signed in with a password is not enough for Admin and Accountant: they also need a code.

    Sits after the auth middleware. Until the code is entered, every page sends them to the
    two-factor page (which sets the app up the first time).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            twofactor.is_required(request.user)
            and not twofactor.is_verified(request)
            and not request.path.startswith(OPEN_PREFIXES)
        ):
            target = reverse("two-factor")
            if request.method == "GET":
                target += "?" + urlencode({"next": request.get_full_path()})
            return redirect(target)
        return self.get_response(request)
