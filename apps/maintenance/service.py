from django.db import transaction

from apps.expenses.models import Expense, ExpenseCategory

from .models import MaintenanceRequest, RequestStatus

DEFAULT_CATEGORY = "Repairs and maintenance"


class CannotRecord(Exception):
    """The request is not ready to be turned into an expense; the message says why."""


def record_expense(request: MaintenanceRequest, user) -> Expense:
    """Turn a fixed request's cost into an expense (so it counts against the budget)."""
    if request.expense_id:
        raise CannotRecord("its cost is already recorded as an expense")
    if request.status != RequestStatus.DONE:
        raise CannotRecord("it is not marked as fixed yet")
    if not request.cost or request.cost <= 0:
        raise CannotRecord("it has no cost entered")
    category = (
        request.budget_category
        or ExpenseCategory.objects.filter(name=DEFAULT_CATEGORY).first()
        or ExpenseCategory.objects.filter(is_active=True).first()
    )
    if category is None:
        raise CannotRecord("there is no expense category to use")
    with transaction.atomic():
        expense = Expense.objects.create(
            property=request.property,
            unit=request.unit,
            category=category,
            spent_on=request.completed_on,
            amount=request.cost,
            vendor=request.assigned_to,
            description=f"{request.reference}: {request.title}"[:300],
            created_by=user,
        )
        request.expense = expense
        request.save(update_fields=["expense", "updated_at"])
    return expense
