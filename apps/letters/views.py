from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils.text import slugify

from apps.accounts.permissions import VIEW, has_role_perm

from .docx_export import render_notice_docx
from .models import IncreaseNotice
from .pdf import render_notice_pdf

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _notice_for(request, pk) -> IncreaseNotice:
    if not has_role_perm(request.user, VIEW, "letters.increasenotice"):
        raise PermissionDenied
    return get_object_or_404(
        IncreaseNotice.objects.for_user(request.user).select_related(
            "lease__tenant", "lease__unit__property"
        ),
        pk=pk,
    )


def _filename(notice, extension: str) -> str:
    tenant = slugify(notice.lease.tenant.full_name) or "tenant"
    return f"rent-increase-notice-{tenant}-{notice.issued_on:%Y-%m-%d}.{extension}"


@login_required
def increase_notice_pdf(request, pk):
    notice = _notice_for(request, pk)
    response = HttpResponse(render_notice_pdf(notice), content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{_filename(notice, "pdf")}"'
    return response


@login_required
def increase_notice_docx(request, pk):
    notice = _notice_for(request, pk)
    response = HttpResponse(render_notice_docx(notice), content_type=DOCX_TYPE)
    response["Content-Disposition"] = f'attachment; filename="{_filename(notice, "docx")}"'
    return response
