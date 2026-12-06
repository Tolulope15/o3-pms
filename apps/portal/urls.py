from django.urls import path

from . import views

app_name = "portal"

urlpatterns = [
    path("", views.home, name="home"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("forgot/", views.forgot, name="forgot"),
    path("link/<int:pk>/<str:token>/", views.use_link, name="use-link"),
    path("rent/", views.rent, name="rent"),
    path("invoices/<int:pk>/pdf/", views.invoice_pdf, name="invoice-pdf"),
    path("payments/", views.payments, name="payments"),
    path("payments/<int:pk>/receipt/", views.receipt_pdf, name="receipt-pdf"),
    path("lease/", views.lease_page, name="lease"),
    path("lease/<int:pk>/agreement/", views.agreement, name="agreement"),
    path("notices/<int:pk>/pdf/", views.notice_pdf, name="notice-pdf"),
    path("faults/", views.faults, name="faults"),
    path("faults/new/", views.report_fault, name="fault-new"),
]
