from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

from . import twofactor


@receiver(user_logged_in)
def forget_second_step(sender, request, user, **kwargs):
    """Every new password sign-in has to pass the second step again."""
    if request is not None and hasattr(request, "session"):
        twofactor.clear_verified(request)
