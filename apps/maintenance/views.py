import os

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404

from apps.accounts.permissions import VIEW, has_role_perm

from .models import MaintenancePhoto


@login_required
def maintenance_photo(request, pk):
    """Open a photo, only if the user may view that maintenance request."""
    if not has_role_perm(request.user, VIEW, "maintenance.maintenancephoto"):
        raise PermissionDenied
    photo = get_object_or_404(MaintenancePhoto.objects.for_user(request.user), pk=pk)
    try:
        handle = photo.image.open("rb")
    except (FileNotFoundError, ValueError) as exc:
        raise Http404("The photo is missing.") from exc
    response = FileResponse(
        handle,
        filename=f"{photo.request.reference}-{photo.pk}{os.path.splitext(photo.image.name)[1]}",
    )
    response["Cache-Control"] = "private, no-store"
    return response
