import os

from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from apps.billing.models import Invoice
from apps.billing.pdf import ensure_receipt_pdf, render_invoice_pdf
from apps.company.models import Company
from apps.letters.pdf import render_notice_pdf
from apps.maintenance.models import MaintenanceRequest

from . import auth, data, service
from .forms import ChoosePasswordForm, FaultForm, ForgotForm, LoginForm
from .models import PortalAccount

# Compared against when the email is unknown, so a wrong email and a wrong password take the
# same time and give the same answer.
_DUMMY = PortalAccount()
_DUMMY.set_password("not-a-real-password")


def _page(request, template, *, status=200, **context):
    context.setdefault("company", Company.get())
    account = getattr(request, "portal_account", None)
    if account is not None:
        context["account"] = account
        context["tenant"] = account.tenant
    return render(request, template, context, status=status)


# --- Signing in ----------------------------------------------------------------------------------


@never_cache
def login_view(request):
    if auth.current_account(request):
        return redirect("portal:home")
    form = LoginForm(request.POST or None)
    error = ""
    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"].strip().lower()
        account = PortalAccount.objects.select_related("tenant").filter(email=email).first()
        usable = bool(account and account.is_active and account.has_password)
        if account is None or not usable:
            _DUMMY.check_password(form.cleaned_data["password"])  # same effort as a real check
        elif account.is_locked:
            _DUMMY.check_password(form.cleaned_data["password"])
        elif account.check_password(form.cleaned_data["password"]):
            auth.sign_in(request, account)
            return redirect("portal:home")
        else:
            account.register_failure()
        # One message for every kind of failure, so it never tells a stranger who has an account.
        error = "That email and password do not match, or the account is locked for a few minutes."
    return _page(request, "portal/login.html", form=form, error=error)


@require_POST
def logout_view(request):
    auth.sign_out(request)
    return redirect("portal:login")


@never_cache
def forgot(request):
    form = ForgotForm(request.POST or None)
    sent = False
    if request.method == "POST" and form.is_valid():
        service.request_reset(form.cleaned_data["email"])
        sent = True  # the same answer whether or not the address has a login
    return _page(request, "portal/forgot.html", form=form, sent=sent)


@never_cache
def use_link(request, pk, token):
    """Choose a password from an invitation or reset link."""
    account = PortalAccount.objects.select_related("tenant").filter(pk=pk, is_active=True).first()
    if account is None or not account.token_is_valid(token):
        return _page(request, "portal/link_expired.html", status=410)
    form = ChoosePasswordForm(request.POST or None, account=account)
    if request.method == "POST" and form.is_valid():
        account.set_password(form.cleaned_data["password1"])
        account.failed_logins = 0
        account.locked_until = None
        account.token_hash = ""  # a link works once
        account.token_expires = None
        account.token_issued_at = None
        account.save()
        return redirect(f"{reverse('portal:login')}?done=1")
    return _page(request, "portal/choose_password.html", form=form, link_account=account)


# --- Pages ---------------------------------------------------------------------------------------


@auth.portal_login_required
def home(request):
    tenant = request.portal_tenant
    return _page(
        request,
        "portal/home.html",
        nav="home",
        lease=data.current_lease(tenant),
        summary=data.summary(tenant),
        recent_payments=data.payments(tenant)[:5],
        open_faults=data.faults(tenant).active()[:5],
        today=timezone.localdate(),
    )


@auth.portal_login_required
def rent(request):
    tenant = request.portal_tenant
    rows = list(data.rent_rows(tenant)[: data.ROWS_SHOWN])
    return _page(
        request,
        "portal/rent.html",
        nav="rent",
        rows=rows,
        summary=data.summary(tenant),
        today=timezone.localdate(),
    )


@auth.portal_login_required
def invoice_pdf(request, pk):
    invoice = get_object_or_404(
        Invoice.objects.live().select_related("schedule__lease__tenant"),
        pk=pk,
        schedule__lease__tenant=request.portal_tenant,
    )
    response = HttpResponse(render_invoice_pdf(invoice), content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{invoice.number}.pdf"'
    return response


@auth.portal_login_required
def payments(request):
    tenant = request.portal_tenant
    return _page(
        request,
        "portal/payments.html",
        nav="payments",
        payments=data.payments(tenant),
        total_paid=data.total_paid(tenant),
    )


@auth.portal_login_required
def receipt_pdf(request, pk):
    payment = get_object_or_404(data.receipt_payments(request.portal_tenant), pk=pk)
    stored = ensure_receipt_pdf(payment)
    return FileResponse(
        stored.open("rb"), content_type="application/pdf", filename=f"{payment.receipt_number}.pdf"
    )


@auth.portal_login_required
def lease_page(request):
    tenant = request.portal_tenant
    return _page(
        request,
        "portal/lease.html",
        nav="lease",
        leases=list(data.leases(tenant)),
        notices=data.notices(tenant),
    )


@auth.portal_login_required
def agreement(request, pk):
    lease = get_object_or_404(data.leases(request.portal_tenant), pk=pk)
    if not lease.agreement_file:
        raise Http404("No agreement has been uploaded for this lease.")
    try:
        handle = lease.agreement_file.open("rb")
    except FileNotFoundError as exc:
        raise Http404("The agreement file is missing.") from exc
    return FileResponse(
        handle, as_attachment=True, filename=os.path.basename(lease.agreement_file.name)
    )


@auth.portal_login_required
def notice_pdf(request, pk):
    notice = get_object_or_404(data.notices(request.portal_tenant), pk=pk)
    response = HttpResponse(render_notice_pdf(notice), content_type="application/pdf")
    response["Content-Disposition"] = (
        f'inline; filename="Rent-increase-notice-{notice.effective_date:%Y-%m-%d}.pdf"'
    )
    return response


@auth.portal_login_required
def faults(request):
    tenant = request.portal_tenant
    return _page(request, "portal/faults.html", nav="faults", faults=data.faults(tenant))


@auth.portal_login_required
def report_fault(request):
    tenant = request.portal_tenant
    form = FaultForm(request.POST or None, tenant=tenant)
    if not form.fields["lease"].queryset.exists():
        return _page(request, "portal/faults_none.html", nav="faults")
    if request.method == "POST" and form.is_valid():
        lease = form.cleaned_data["lease"]
        MaintenanceRequest.objects.create(
            property=lease.unit.property,
            unit=lease.unit,
            title=form.cleaned_data["title"],
            description=form.cleaned_data["description"],
            kind=form.cleaned_data["kind"],
            reported_by=f"{tenant.full_name} (tenant portal)",
            reported_by_tenant=tenant,
        )
        return redirect("portal:faults")
    return _page(request, "portal/fault_new.html", nav="faults", form=form)
