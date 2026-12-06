from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from apps.accounts.views import two_factor, two_factor_manage, two_factor_setup
from apps.billing.views import invoice_pdf, payment_receipt, rent_dashboard
from apps.common.health import healthz
from apps.documents.views import tenant_document
from apps.expenses.views import expense_receipt
from apps.letters.views import increase_notice_docx, increase_notice_pdf
from apps.maintenance.views import maintenance_photo
from apps.reports.views import report_detail, report_index
from apps.tenants.views import lease_agreement

admin.site.site_header = "O3 Limited - Property Management"
admin.site.site_title = "O3 Property Management"
admin.site.index_title = "Dashboard"

urlpatterns = [
    path("", RedirectView.as_view(url="/admin/", permanent=False)),
    path("admin/", admin.site.urls),
    path("healthz", healthz, name="healthz"),
    path("security/two-factor/", two_factor, name="two-factor"),
    path("security/two-factor/setup/", two_factor_setup, name="two-factor-setup"),
    path("security/two-factor/manage/", two_factor_manage, name="two-factor-manage"),
    path("portal/", include("apps.portal.urls")),
    # Tenancy agreements are private: they are only served through this permission-checked view.
    path("leases/<int:pk>/agreement/", lease_agreement, name="lease-agreement"),
    path("reports/", report_index, name="reports"),
    path("reports/<slug:slug>/", report_detail, name="report"),
    path("documents/<int:pk>/file/", tenant_document, name="tenant-document"),
    path("maintenance/photos/<int:pk>/", maintenance_photo, name="maintenance-photo"),
    path("expenses/<int:pk>/receipt/", expense_receipt, name="expense-receipt"),
    path("dashboard/", rent_dashboard, name="rent-dashboard"),
    path("payments/<int:pk>/receipt/", payment_receipt, name="payment-receipt"),
    path("invoices/<int:pk>/pdf/", invoice_pdf, name="invoice-pdf"),
    path("increase-notices/<int:pk>/pdf/", increase_notice_pdf, name="increase-notice-pdf"),
    path("increase-notices/<int:pk>/word/", increase_notice_docx, name="increase-notice-docx"),
]
