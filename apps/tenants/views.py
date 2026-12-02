import os

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404

from apps.accounts.permissions import VIEW, has_role_perm

from .models import Lease


@login_required
def lease_agreement(request, pk):
    """Download a tenancy agreement, only if the user may view that lease."""
    if not has_role_perm(request.user, VIEW, "tenants.lease"):
        raise PermissionDenied
    lease = get_object_or_404(Lease.objects.for_user(request.user), pk=pk)
    if not lease.agreement_file:
        raise Http404("No agreement uploaded for this lease.")
    try:
        handle = lease.agreement_file.open("rb")
    except FileNotFoundError as exc:
        raise Http404("The agreement file is missing.") from exc
    return FileResponse(
        handle, as_attachment=True, filename=os.path.basename(lease.agreement_file.name)
    )
