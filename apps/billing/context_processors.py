from apps.accounts import twofactor
from apps.accounts.models import Role
from apps.accounts.permissions import VIEW, has_role_perm
from apps.common.backup_status import backup_status


def rent_dashboard_link(request):
    user = getattr(request, "user", None)
    from apps.reports.views import available_reports

    is_admin = bool(
        user and user.is_authenticated and (user.is_superuser or user.role == Role.ADMIN)
    )
    return {
        "backup_status": backup_status() if is_admin else None,
        "can_view_rent_dashboard": has_role_perm(user, VIEW, "tenants.rentschedule"),
        "two_factor_required": twofactor.is_required(user),
        "can_view_reports": bool(available_reports(user)),
    }
