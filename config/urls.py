from django.contrib import admin
from django.urls import path
from django.views.generic import RedirectView

from apps.billing.views import payment_receipt, rent_dashboard
from apps.tenants.views import lease_agreement

admin.site.site_header = "O3 Limited - Property Management"
admin.site.site_title = "O3 Property Management"
admin.site.index_title = "Dashboard"

urlpatterns = [
    path("", RedirectView.as_view(url="/admin/", permanent=False)),
    path("admin/", admin.site.urls),
    # Tenancy agreements are private: they are only served through this permission-checked view.
    path("leases/<int:pk>/agreement/", lease_agreement, name="lease-agreement"),
    path("dashboard/", rent_dashboard, name="rent-dashboard"),
    path("payments/<int:pk>/receipt/", payment_receipt, name="payment-receipt"),
]
