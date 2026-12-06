from django.conf import settings
from django.contrib.auth.backends import ModelBackend
from django.core.cache import cache


def _key(username) -> str:
    return f"login-failures:{(username or '').strip().lower()}"


class ThrottledModelBackend(ModelBackend):
    """Django's normal password check, plus a lock after repeated wrong passwords.

    Counts wrong attempts per username. After LOGIN_MAX_FAILURES in a row the name is refused for
    LOGIN_LOCK_MINUTES, even with the right password, which stops password guessing. A correct
    sign-in clears the count.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get(self.UserModel.USERNAME_FIELD)
        key = _key(username)
        if username and cache.get(key, 0) >= settings.LOGIN_MAX_FAILURES:
            return None
        user = super().authenticate(request, username=username, password=password, **kwargs)
        if username:
            if user is None:
                cache.add(key, 0, timeout=settings.LOGIN_LOCK_MINUTES * 60)
                try:
                    cache.incr(key)
                except ValueError:  # the entry expired between the two calls
                    cache.set(key, 1, timeout=settings.LOGIN_LOCK_MINUTES * 60)
            else:
                cache.delete(key)
        return user
