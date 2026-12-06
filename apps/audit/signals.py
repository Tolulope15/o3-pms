"""Write an AuditLog row for every create, update and delete of the audited models.

Known limits (by design, Phase 1): bulk operations that skip signals (QuerySet.update(),
bulk_create()) are not logged, and many-to-many edits are only logged from the User side.
"""

import logging
from datetime import date, time
from decimal import Decimal

from django.apps import apps
from django.db import models
from django.db.models.signals import m2m_changed, post_delete, post_save, pre_save

from .context import get_current_user
from .models import AuditAction, AuditLog

logger = logging.getLogger(__name__)

AUDITED_MODELS = [
    "accounts.User",
    "properties.Property",
    "properties.Unit",
    "tenants.Tenant",
    "tenants.Lease",
    "tenants.RentSchedule",
    "tenants.DepositEntry",
    "tenants.MoveOut",
    "tenants.MoveOutItem",
    "billing.Payment",
    "billing.Invoice",
    "letters.IncreaseNotice",
    "expenses.ExpenseCategory",
    "expenses.Expense",
    "expenses.Budget",
    "documents.TenantDocument",
    "maintenance.MaintenanceRequest",
    "portal.PortalAccount",
    "company.Company",
]
# Bookkeeping fields that change on every save or login and would only add noise.
EXCLUDED_FIELDS = {
    "last_login",
    "created_at",
    "updated_at",
    # portal sign-in bookkeeping: changes on every login attempt or link, so only noise
    "failed_logins",
    "locked_until",
    "token_hash",
    "token_expires",
    "token_issued_at",
}
# Changes are logged, but the values are never copied into the log.
HIDDEN_FIELDS = {"password", "id_number"}
HIDDEN = "[hidden]"


def _plain(instance, field):
    value = getattr(instance, field.attname)
    if isinstance(field, models.FileField):
        return value.name or ""
    if value is None:
        return None
    if isinstance(value, Decimal):
        # Format to the column's precision so Decimal("2500000") and the stored
        # Decimal("2500000.00") are recognised as the same amount.
        places = getattr(field, "decimal_places", None)
        return format(value, f".{places}f") if places is not None else str(value)
    if isinstance(value, date | time):  # datetime is a date
        return value.isoformat()
    if isinstance(value, str | int | float):
        return value
    return str(value)


def snapshot(instance) -> dict:
    return {
        f.name: _plain(instance, f)
        for f in instance._meta.concrete_fields
        if f.name not in EXCLUDED_FIELDS
    }


def _shown(name, value):
    if name in HIDDEN_FIELDS and value not in (None, ""):
        return HIDDEN
    return value


def _repr(instance) -> str:
    try:
        return str(instance)[:255]
    except Exception:  # a related row may already be gone while deleting
        return f"{instance._meta.label} #{instance.pk}"


def write_log(instance, action, changes, *, object_repr=None) -> None:
    user = get_current_user()
    authenticated = user is not None and getattr(user, "is_authenticated", False)
    log_user = user if authenticated else None
    # Someone deleting their own account: the FK target is going away, so leave it empty.
    if action == AuditAction.DELETE and log_user is not None and log_user.pk == instance.pk:
        if instance._meta.label_lower == "accounts.user":
            log_user = None
    AuditLog.objects.create(
        user=log_user,
        user_repr=user.get_username() if authenticated else "system",
        action=action,
        model=instance._meta.label_lower,
        object_id=str(instance.pk),
        object_repr=object_repr if object_repr is not None else _repr(instance),
        changes=changes,
    )


def before_save(sender, instance, raw=False, **kwargs):
    if raw:
        return
    old = sender._base_manager.filter(pk=instance.pk).first() if instance.pk else None
    instance._audit_before = snapshot(old) if old is not None else None


def after_save(sender, instance, created, raw=False, **kwargs):
    if raw:
        return
    after = snapshot(instance)
    if created:
        changes = {
            name: {"old": None, "new": _shown(name, value)}
            for name, value in after.items()
            if value not in (None, "")
        }
        write_log(instance, AuditAction.CREATE, changes)
        return
    before = getattr(instance, "_audit_before", None)
    if before is None:
        return
    changes = {
        name: {"old": _shown(name, before.get(name)), "new": _shown(name, value)}
        for name, value in after.items()
        if before.get(name) != value
    }
    if changes:  # a save that changed nothing is not an audit event
        write_log(instance, AuditAction.UPDATE, changes)


def after_delete(sender, instance, **kwargs):
    changes = {
        name: {"old": _shown(name, value), "new": None}
        for name, value in snapshot(instance).items()
        if value not in (None, "")
    }
    write_log(instance, AuditAction.DELETE, changes)


def _assigned_names(user) -> list[str]:
    return list(user.assigned_properties.order_by("name").values_list("name", flat=True))


def user_properties_changed(sender, instance, action, reverse, **kwargs):
    if reverse:
        return
    if action in {"pre_add", "pre_remove", "pre_clear"}:
        instance._audit_properties_before = _assigned_names(instance)
    elif action in {"post_add", "post_remove", "post_clear"}:
        before = getattr(instance, "_audit_properties_before", None)
        after = _assigned_names(instance)
        if before is not None and before != after:
            write_log(
                instance,
                AuditAction.UPDATE,
                {"assigned_properties": {"old": before, "new": after}},
            )


def connect() -> None:
    for label in AUDITED_MODELS:
        model = apps.get_model(label)
        uid = f"audit-{label}"
        pre_save.connect(before_save, sender=model, dispatch_uid=f"{uid}-pre-save")
        post_save.connect(after_save, sender=model, dispatch_uid=f"{uid}-post-save")
        post_delete.connect(after_delete, sender=model, dispatch_uid=f"{uid}-post-delete")
    user_model = apps.get_model("accounts.User")
    m2m_changed.connect(
        user_properties_changed,
        sender=user_model.assigned_properties.through,
        dispatch_uid="audit-user-assigned-properties",
    )
