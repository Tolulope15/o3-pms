"""Spent against budget, per property and category, for one year.

A line is:
  ok          spent is under NEAR_LIMIT_PERCENT of the budget
  near        spent has reached NEAR_LIMIT_PERCENT of the budget
  over        spent is more than the budget
  unbudgeted  money was spent on a category that has no budget for that property and year
"""

from decimal import Decimal

from django.db.models import Sum

from apps.properties.models import Property

from .models import Budget, Expense, ExpenseCategory

ZERO = Decimal("0")
NEAR_LIMIT_PERCENT = 80


def state_for(budget: Decimal | None, spent: Decimal) -> str:
    if budget is None:
        return "unbudgeted"
    if spent > budget:
        return "over"
    if budget > 0 and spent * 100 >= budget * NEAR_LIMIT_PERCENT:
        return "near"
    return "ok"


def percent_used(budget: Decimal | None, spent: Decimal) -> Decimal | None:
    if not budget:
        return None
    return (spent * 100 / budget).quantize(Decimal("0.1"))


def budget_summary(user, year: int, property_id: int | None = None) -> dict:
    budgets = Budget.objects.for_user(user).filter(year=year)
    expenses = Expense.objects.for_user(user).filter(spent_on__year=year)
    if property_id:
        budgets = budgets.filter(property_id=property_id)
        expenses = expenses.filter(property_id=property_id)

    planned = {(b.property_id, b.category_id): b.amount for b in budgets}
    spent = {
        (row["property_id"], row["category_id"]): row["total"]
        for row in expenses.values("property_id", "category_id").annotate(total=Sum("amount"))
    }
    keys = set(planned) | set(spent)
    properties = {p.pk: p for p in Property.objects.filter(pk__in={k[0] for k in keys})}
    categories = {c.pk: c for c in ExpenseCategory.objects.filter(pk__in={k[1] for k in keys})}

    rows = []
    for prop_id, cat_id in keys:
        budget = planned.get((prop_id, cat_id))
        total = spent.get((prop_id, cat_id), ZERO)
        rows.append(
            {
                "property": properties[prop_id],
                "category": categories[cat_id],
                "budget": budget,
                "spent": total,
                "remaining": None if budget is None else budget - total,
                "percent": percent_used(budget, total),
                "state": state_for(budget, total),
            }
        )
    rows.sort(key=lambda r: (r["property"].name, r["category"].sort_order, r["category"].name))

    budget_total = sum(planned.values(), ZERO)
    spent_total = sum(spent.values(), ZERO)
    # "Against budget" only counts spending on categories that do have a budget.
    spent_on_budgeted = sum((r["spent"] for r in rows if r["budget"] is not None), ZERO)
    return {
        "year": year,
        "rows": rows,
        "budget_total": budget_total,
        "spent_total": spent_total,
        "remaining": budget_total - spent_on_budgeted,
        "percent": percent_used(budget_total, spent_on_budgeted),
        "over": [r for r in rows if r["state"] == "over"],
        "near": [r for r in rows if r["state"] == "near"],
        "unbudgeted": [r for r in rows if r["state"] == "unbudgeted"],
    }
