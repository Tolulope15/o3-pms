from apps.accounts.permissions import VIEW, has_role_perm


def rent_dashboard_link(request):
    user = getattr(request, "user", None)
    from apps.reports.views import available_reports

    return {
        "can_view_rent_dashboard": has_role_perm(user, VIEW, "tenants.rentschedule"),
        "can_view_reports": bool(available_reports(user)),
    }
