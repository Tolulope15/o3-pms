import logging
from datetime import date

from django.contrib import admin
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.text import slugify

from apps.accounts.permissions import VIEW, has_role_perm
from apps.company.models import Company
from apps.properties.models import Property

from .builders import BY_SLUG, REPORTS, default_params
from .exports import table_for_page, to_pdf, to_xlsx

logger = logging.getLogger(__name__)

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PAGE_ROWS = 1000


def allowed(user, spec) -> bool:
    return all(has_role_perm(user, VIEW, label) for label in spec.permissions)


def available_reports(user) -> list:
    return [spec for spec in REPORTS if allowed(user, spec)]


def _date(raw, fallback: date) -> date:
    try:
        return date.fromisoformat(raw)
    except (TypeError, ValueError):
        return fallback


def _int(raw, low: int, high: int, fallback: int) -> int:
    if raw and raw.isdigit() and low <= int(raw) <= high:
        return int(raw)
    return fallback


def read_params(request, properties):
    """The filters from the address bar. Anything invalid quietly falls back to the default."""
    p = default_params(request.user)
    raw = request.GET.get("property", "")
    if raw.isdigit():
        p.property = next((x for x in properties if x.pk == int(raw)), None)
    p.start = _date(request.GET.get("start"), p.start)
    p.end = _date(request.GET.get("end"), p.end)
    swapped = p.start > p.end
    if swapped:
        p.start, p.end = p.end, p.start
    p.year = _int(request.GET.get("year"), 2000, 2100, p.year)
    p.days = _int(request.GET.get("days"), 1, 1000, Company.get().expiry_alert_first_days)
    return p, swapped


@login_required
def report_index(request):
    specs = available_reports(request.user)
    if not specs:
        raise PermissionDenied
    context = {**admin.site.each_context(request), "title": "Reports", "reports": specs}
    return render(request, "reports/index.html", context)


@login_required
def report_detail(request, slug):
    spec = BY_SLUG.get(slug)
    if spec is None:
        raise Http404("No such report.")
    if not allowed(request.user, spec):
        raise PermissionDenied
    properties = list(Property.objects.for_user(request.user).order_by("name"))
    params, swapped = read_params(request, properties)
    report = spec.build(params)

    fmt = request.GET.get("format")
    if fmt in ("xlsx", "pdf"):
        logger.info("Report %s downloaded as %s by user %s", slug, fmt, request.user.pk)
        stem = f"o3-{slugify(spec.slug)}-{timezone.localdate():%Y-%m-%d}"
        if fmt == "xlsx":
            response = HttpResponse(to_xlsx(report), content_type=XLSX)
        else:
            response = HttpResponse(to_pdf(report), content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{stem}.{fmt}"'
        response["Cache-Control"] = "private, no-store"
        return response

    context = {
        **admin.site.each_context(request),
        "title": spec.title,
        "spec": spec,
        "report": report,
        "table": table_for_page(report, PAGE_ROWS),
        "params": params,
        "properties": properties,
        "swapped": swapped,
        "years": list(range(params.today.year - 5, params.today.year + 2)),
        "query": request.GET.urlencode(),
        "limit": PAGE_ROWS,
    }
    return render(request, "reports/detail.html", context)
