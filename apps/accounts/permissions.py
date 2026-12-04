"""Role permission matrix (spec section 3). Enforced on the server, not just hidden in the UI.

Decisions where the spec is not explicit:
- Admin (Director): total control. Every model, including ones added in later phases, with
  add, edit and delete. The one deliberate exception is the audit log, which is append-only.
- Accountant: read-only on properties, units, tenants and leases. Records payments and deposit
  entries (add only; corrections are made by an Admin). Views the rent schedule and categories.
- Property Manager: manages units, tenants, leases and move-out checklists for assigned
  properties and sees their rent schedule. Cannot edit properties, see payments, or delete.
- Viewer: read-only, including payments. Does not see tenant ID numbers.
- Invoices: Admin everything; Accountant views, creates and sends them; Property Manager and
  Viewer view. The message log is written by the system: everyone with access can only read it.
- Rent-increase letters: Admin everything; Property Manager drafts and edits them for assigned
  properties but cannot change a letter after it was issued; Accountant and Viewer read.
- Expenses: Admin everything; Accountant adds and edits; Property Manager adds expenses for
  assigned properties; Viewer reads. Budgets: Admin sets them, everyone else reads.
- Only Admin (and superusers) manage users, company details, view the audit log and delete.
"""

from .models import Role

VIEW, ADD, CHANGE, DELETE = "view", "add", "change", "delete"

_READ = frozenset({VIEW})
_ADD_ONLY = frozenset({VIEW, ADD})
_MANAGE = frozenset({VIEW, ADD, CHANGE})

_READ_ONLY_DATA = {
    "properties.property": _READ,
    "properties.unit": _READ,
    "tenants.tenant": _READ,
    "tenants.lease": _READ,
    "tenants.rentschedule": _READ,
    "tenants.depositentry": _READ,
    "tenants.moveout": _READ,
    "tenants.moveoutitem": _READ,
}

# None means "everything".
ROLE_MATRIX = {
    Role.ADMIN: None,
    Role.ACCOUNTANT: {
        **_READ_ONLY_DATA,
        "billing.payment": _ADD_ONLY,
        "billing.invoice": _ADD_ONLY,
        "letters.increasenotice": _READ,
        "notifications.notification": _READ,
        "tenants.depositentry": _ADD_ONLY,
        "expenses.expensecategory": _READ,
        "expenses.expense": _MANAGE,
        "expenses.budget": _READ,
        "documents.tenantdocument": _READ,
        "maintenance.maintenancerequest": _READ,
        "maintenance.maintenancephoto": _READ,
        "company.company": _READ,
    },
    Role.PROPERTY_MANAGER: {
        "properties.property": _READ,
        "properties.unit": _MANAGE,
        "tenants.tenant": _MANAGE,
        "tenants.lease": _MANAGE,
        "tenants.rentschedule": _READ,
        "tenants.depositentry": _READ,
        "tenants.moveout": _MANAGE,
        "tenants.moveoutitem": _MANAGE,
        "billing.invoice": _READ,
        "letters.increasenotice": _MANAGE,
        "notifications.notification": _READ,
        "expenses.expense": _ADD_ONLY,
        "expenses.budget": _READ,
        "documents.tenantdocument": _MANAGE,
        "maintenance.maintenancerequest": _MANAGE,
        "maintenance.maintenancephoto": _MANAGE,
    },
    Role.VIEWER: {
        **_READ_ONLY_DATA,
        "billing.payment": _READ,
        "billing.invoice": _READ,
        "letters.increasenotice": _READ,
        "notifications.notification": _READ,
        "expenses.expensecategory": _READ,
        "expenses.expense": _READ,
        "expenses.budget": _READ,
        "maintenance.maintenancerequest": _READ,
        "maintenance.maintenancephoto": _READ,
    },
}


def has_role_perm(user, action: str, model_label: str) -> bool:
    """model_label is `Model._meta.label_lower`, e.g. "tenants.lease"."""
    if user is None or not getattr(user, "is_authenticated", False) or not user.is_active:
        return False
    if user.is_superuser:
        return True
    if user.role not in ROLE_MATRIX:
        return False
    allowed = ROLE_MATRIX[user.role]
    if allowed is None:
        return True
    return action in allowed.get(model_label, frozenset())
