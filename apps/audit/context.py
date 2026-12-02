"""Who is making the current change. Set per request by the middleware."""

from contextlib import contextmanager
from contextvars import ContextVar

_current_user: ContextVar = ContextVar("audit_current_user", default=None)


def get_current_user():
    return _current_user.get()


def set_current_user(user):
    return _current_user.set(user)


def reset_current_user(token) -> None:
    _current_user.reset(token)


@contextmanager
def acting_as(user):
    """Attribute changes made inside the block to `user` (scripts, imports, tests)."""
    token = set_current_user(user)
    try:
        yield
    finally:
        reset_current_user(token)
