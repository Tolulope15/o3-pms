from django.contrib import admin
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, render

from apps.accounts.permissions import VIEW, has_role_perm

from .dashboard import build_dashboard
from .models import Invoice, Payment, PaymentMethod
from .pdf import ensure_receipt_pdf, render_invoice_pdf


@login_required
def rent_dashboard(request):
    if not has_role_perm(request.user, VIEW, "tenants.rentschedule"):
        raise PermissionDenied
    raw = request.GET.get("property", "")
    property_id = int(raw) if raw.isdigit() else None
    raw_year = request.GET.get("year", "")
    year = int(raw_year) if raw_year.isdigit() and 2000 <= int(raw_year) <= 2100 else None
    show_expenses = has_role_perm(request.user, VIEW, "expenses.expense")
    show_leases = has_role_perm(request.user, VIEW, "tenants.lease")
    show_maintenance = has_role_perm(request.user, VIEW, "maintenance.maintenancerequest")
    context = {
        **admin.site.each_context(request),
        "title": "Dashboard",
        "show_expenses": show_expenses,
        "show_leases": show_leases,
        "show_maintenance": show_maintenance,
        **build_dashboard(
            request.user,
            property_id=property_id,
            year=year,
            include_expenses=show_expenses,
            include_leases=show_leases,
            include_maintenance=show_maintenance,
        ),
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


@login_required
def invoice_pdf(request, pk):
    """The invoice PDF, only for users who may see that invoice."""
    if not has_role_perm(request.user, VIEW, "billing.invoice"):
        raise PermissionDenied
    invoice = get_object_or_404(
        Invoice.objects.for_user(request.user).select_related(
            "schedule__lease__tenant", "schedule__lease__unit__property"
        ),
        pk=pk,
    )
    response = HttpResponse(render_invoice_pdf(invoice), content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{invoice.number}.pdf"'
    return response
