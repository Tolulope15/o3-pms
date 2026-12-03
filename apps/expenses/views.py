import os

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404

from apps.accounts.permissions import VIEW, has_role_perm

from .models import Expense


@login_required
def expense_receipt(request, pk):
    """Open a receipt, only if the user may view that expense."""
    if not has_role_perm(request.user, VIEW, "expenses.expense"):
        raise PermissionDenied
    expense = get_object_or_404(Expense.objects.for_user(request.user), pk=pk)
    if not expense.receipt:
        raise Http404("No receipt uploaded for this expense.")
    try:
        handle = expense.receipt.open("rb")
    except FileNotFoundError as exc:
        raise Http404("The receipt file is missing.") from exc
    return FileResponse(handle, filename=os.path.basename(expense.receipt.name))
