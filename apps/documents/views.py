from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.utils.text import slugify

from apps.accounts.permissions import VIEW, has_role_perm

from .models import TenantDocument

INLINE_TYPES = {".pdf", ".jpg", ".jpeg", ".png"}


@login_required
def tenant_document(request, pk):
    """Open a tenant document, only if the user may view documents for that tenant."""
    if not has_role_perm(request.user, VIEW, "documents.tenantdocument"):
        raise PermissionDenied
    document = get_object_or_404(
        TenantDocument.objects.for_user(request.user).select_related("tenant"), pk=pk
    )
    try:
        handle = document.file.open("rb")
    except (FileNotFoundError, ValueError) as exc:
        raise Http404("The file is missing.") from exc
    name = f"{slugify(document.tenant.full_name)}-{document.doc_type}{document.extension}"
    response = FileResponse(
        handle, filename=name, as_attachment=document.extension not in INLINE_TYPES
    )
    response["Cache-Control"] = "private, no-store"
    return response
