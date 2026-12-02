from django.contrib.admin.options import InlineModelAdmin

from .permissions import ADD, CHANGE, DELETE, VIEW, has_role_perm


class RoleScopedMixin:
    """Make a ModelAdmin or Inline obey the role matrix and each user's property scope.

    - Permissions come from `permissions.ROLE_MATRIX`, not Django's per-model permissions.
    - Querysets are narrowed with the model's `for_user()` (Property Managers only see their
      assigned properties).
    - Foreign-key dropdowns are narrowed the same way, so a Property Manager cannot attach a
      lease to a unit in a property that is not theirs.
    - For inlines, set `parent_label`: the inline is only editable if the user may change
      the parent record.
    """

    parent_label: str | None = None

    @property
    def _label(self) -> str:
        return self.model._meta.label_lower

    def _parent_ok(self, request) -> bool:
        return self.parent_label is None or has_role_perm(request.user, CHANGE, self.parent_label)

    def _in_scope(self, request, obj) -> bool:
        manager = self.model._default_manager
        if obj is None or request.user.has_global_scope or not hasattr(manager, "for_user"):
            return True  # models without property scoping (company, categories...) are not narrowed
        if isinstance(self, InlineModelAdmin):
            # For an inline, Django passes the PARENT record here, not a row of this model.
            # The parent's own admin has already checked it is in scope, and this inline's rows
            # are narrowed by get_queryset(), so there is nothing more to check.
            return True
        return manager.for_user(request.user).filter(pk=obj.pk).exists()

    def has_module_permission(self, request):
        return has_role_perm(request.user, VIEW, self._label)

    def has_view_permission(self, request, obj=None):
        return has_role_perm(request.user, VIEW, self._label) and self._in_scope(request, obj)

    def has_add_permission(self, request, obj=None):
        return has_role_perm(request.user, ADD, self._label) and self._parent_ok(request)

    def has_change_permission(self, request, obj=None):
        return (
            has_role_perm(request.user, CHANGE, self._label)
            and self._in_scope(request, obj)
            and self._parent_ok(request)
        )

    def has_delete_permission(self, request, obj=None):
        return (
            has_role_perm(request.user, DELETE, self._label)
            and self._in_scope(request, obj)
            and self._parent_ok(request)
        )

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.for_user(request.user) if hasattr(qs, "for_user") else qs

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        related_qs = db_field.remote_field.model._default_manager.all()
        if "queryset" not in kwargs and hasattr(related_qs, "for_user"):
            kwargs["queryset"] = related_qs.for_user(request.user)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)
