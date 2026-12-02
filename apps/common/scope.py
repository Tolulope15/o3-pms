"""Which rows a user may see. Used by every model's `for_user()` queryset method."""


def scope_of(user) -> str:
    """Return "all", "assigned" (only the user's assigned properties) or "none"."""
    if user is None or not getattr(user, "is_authenticated", False) or not user.is_active:
        return "none"
    return "all" if user.has_global_scope else "assigned"
