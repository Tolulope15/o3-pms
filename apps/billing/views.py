from django.contrib import admin
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, render

from apps.accounts.permissions import VIEW, has_role_perm

from .dashboard import build_dashboard
from .models import Payment, PaymentMethod
from .pdf import ensure_receipt_pdf


@login_required
def rent_dashboard(request):
    if not has_role_perm(request.user, VIEW, "tenants.rentschedule"):
        raise PermissionDenied
    raw = request.GET.get("property", "")
    property_id = int(raw) if raw.isdigit() else None
    context = {
        **admin.site.each_context(request),
        "title": "Rent dashboard",
        **build_dashboard(request.user, property_id=property_id),
    }
    return render(request, "billing/dashboard.html", context)


@login_required
def payment_receipt(request, pk):
    """The receipt PDF for a payment, only for users who may see that payment."""
    if not has_role_perm(request.user, VIEW, "billing.payment"):
        raise PermissionDenied
    payment = get_object_or_404(
        Payment.objects.for_user(request.user).select_related(
            "schedule__lease__tenant", "schedule__lease__unit__property", "recorded_by"
        ),
        pk=pk,
    )
    if payment.method == PaymentMethod.OPENING or not payment.receipt_number:
        raise Http404("Opening-balance entries do not have receipts.")
    stored = ensure_receipt_pdf(payment)
    return FileResponse(
        stored.open("rb"), content_type="application/pdf", filename=f"{payment.receipt_number}.pdf"
    )
