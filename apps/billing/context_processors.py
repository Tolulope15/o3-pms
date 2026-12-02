from apps.accounts.permissions import VIEW, has_role_perm


def rent_dashboard_link(request):
    user = getattr(request, "user", None)
    return {"can_view_rent_dashboard": has_role_perm(user, VIEW, "tenants.rentschedule")}
