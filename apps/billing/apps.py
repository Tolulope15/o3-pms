from django.apps import AppConfig


class BillingConfig(AppConfig):
    name = "apps.billing"
    verbose_name = "Payments and receipts"

    def ready(self):
        from . import signals  # noqa: F401
