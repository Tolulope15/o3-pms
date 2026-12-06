from django.contrib import admin
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache

from . import twofactor
from .forms import CodeForm


def _safe_next(request) -> str:
    target = request.POST.get("next") or request.GET.get("next") or ""
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return target
    return reverse("admin:index")


def _page(request, template, **context):
    context.update(admin.site.each_context(request))  # the O3 header and name
    context["next"] = request.POST.get("next") or request.GET.get("next") or ""
    return render(request, template, context)


@never_cache
@login_required
def two_factor(request):
    """Ask for the code from the authenticator app (or send first-timers to set it up)."""
    if not twofactor.is_required(request.user) or twofactor.is_verified(request):
        return redirect(_safe_next(request))
    device = twofactor.device_for(request.user)
    if device is None or not device.confirmed_at:
        return redirect(f"{reverse('two-factor-setup')}?next={_safe_next(request)}")
    form = CodeForm(request.POST or None)
    error = ""
    if twofactor.is_locked(device):
        error = "Too many wrong codes. Please wait ten minutes and try again."
    elif request.method == "POST" and form.is_valid():
        if twofactor.check_code(device, form.cleaned_data["code"]):
            twofactor.mark_verified(request)
            return redirect(_safe_next(request))
        error = (
            "That code is not right. Check the code in your authenticator app, "
            "or use one of your recovery codes."
        )
        if twofactor.is_locked(device):
            error = "Too many wrong codes. Please wait ten minutes and try again."
    return _page(request, "security/verify.html", form=form, error=error)


@never_cache
@login_required
def two_factor_setup(request):
    """First-time set-up: scan the QR code, enter one code, and get recovery codes."""
    if not twofactor.is_required(request.user):
        raise Http404
    if twofactor.has_confirmed_device(request.user):
        # Already set up: nobody can swap the device with just a password. An Admin must reset it.
        return redirect(f"{reverse('two-factor')}?next={_safe_next(request)}")
    device = twofactor.start_setup(request.user)
    form = CodeForm(request.POST or None)
    error = ""
    if twofactor.is_locked(device):
        error = "Too many wrong codes. Please wait ten minutes and try again."
    elif request.method == "POST" and form.is_valid():
        codes = twofactor.confirm_setup(device, form.cleaned_data["code"])
        if codes:
            twofactor.mark_verified(request)
            return _page(
                request, "security/recovery_codes.html", codes=codes, next=_safe_next(request)
            )
        error = "That code is not right. Wait for a new code in the app and try again."
    return _page(
        request,
        "security/setup.html",
        form=form,
        error=error,
        qr=twofactor.qr_svg(device),
        secret=twofactor.spaced(device.secret),
    )


@never_cache
@login_required
def two_factor_manage(request):
    """See the status and make a fresh set of recovery codes (needs a current code)."""
    if not twofactor.is_required(request.user) or not twofactor.has_confirmed_device(request.user):
        raise Http404
    device = twofactor.device_for(request.user)
    form = CodeForm(request.POST or None)
    error = ""
    if request.method == "POST" and form.is_valid():
        if twofactor.check_code(device, form.cleaned_data["code"]):
            codes = twofactor.new_recovery_codes(device)
            return _page(
                request, "security/recovery_codes.html", codes=codes, next=reverse("admin:index")
            )
        error = "That code is not right."
    return _page(
        request,
        "security/manage.html",
        form=form,
        error=error,
        remaining=len(device.recovery_hashes),
    )
