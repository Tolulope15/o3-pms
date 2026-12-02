from django.apps import AppConfig


class TenantsConfig(AppConfig):
    name = "apps.tenants"
    verbose_name = "Tenants and leases"

    def ready(self):
        from . import signals  # noqa: F401
