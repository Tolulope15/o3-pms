import os

from django import forms
from django.contrib.admin.widgets import AdminFileWidget
from django.urls import reverse

from .models import Lease


class _PrivateFile:
    """What the file widget shows: the file name, linking to the permission-checked view."""

    def __init__(self, name: str, url: str):
        self.name = name
        self.url = url

    def __str__(self) -> str:
        return os.path.basename(self.name)


class PrivateFileWidget(AdminFileWidget):
    """Tenancy agreements are private, so link to our view, never to a public /media/ URL."""

    lease_pk = None

    def get_context(self, name, value, attrs):
        if value and getattr(value, "name", None) and self.lease_pk:
            value = _PrivateFile(value.name, reverse("lease-agreement", args=[self.lease_pk]))
        return super().get_context(name, value, attrs)


class LeaseAdminForm(forms.ModelForm):
    class Meta:
        model = Lease
        fields = (
            "tenant",
            "unit",
            "start_date",
            "end_date",
            "rent_amount",
            "frequency",
            "service_charge",
            "caution_deposit",
            "status",
            "agreement_file",
        )
        widgets = {"agreement_file": PrivateFileWidget}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and "agreement_file" in self.fields:
            self.fields["agreement_file"].widget.lease_pk = self.instance.pk
