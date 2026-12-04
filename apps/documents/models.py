import os
import uuid

from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models
from django.utils import timezone

from apps.common.scope import scope_of
from apps.common.validators import validate_file_signature, validate_file_size
from apps.tenants.models import Lease, Tenant


class DocumentType(models.TextChoices):
    NATIONAL_ID = "national_id", "National ID / NIN slip"
    PASSPORT = "passport", "International passport"
    DRIVERS_LICENCE = "drivers_licence", "Driver's licence"
    VOTERS_CARD = "voters_card", "Voter's card"
    AGREEMENT = "agreement", "Tenancy agreement"
    GUARANTOR = "guarantor", "Guarantor form"
    REFERENCE = "reference", "Reference letter"
    INCOME = "income", "Proof of income / employment"
    INVENTORY = "inventory", "Inspection or inventory report"
    NOTICE = "notice", "Notice or letter"
    OTHER = "other", "Other"


def document_path(instance, filename: str) -> str:
    # Random name: never trust or expose the uploaded file name.
    return f"tenant_documents/{uuid.uuid4().hex}{os.path.splitext(filename)[1].lower()}"


class TenantDocumentQuerySet(models.QuerySet):
    def for_user(self, user):
        if scope_of(user) == "none":
            return self.none()
        return self.filter(tenant__in=Tenant.objects.for_user(user))


class TenantDocument(models.Model):
    """A file kept on a tenant's record: an ID copy, a signed agreement, a guarantor form..."""

    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="documents")
    lease = models.ForeignKey(
        Lease,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="documents",
        help_text="Only if the document belongs to one particular lease.",
    )
    doc_type = models.CharField("type", max_length=20, choices=DocumentType.choices)
    title = models.CharField(
        max_length=200, blank=True, help_text="Optional. Leave empty to use the type."
    )
    file = models.FileField(
        upload_to=document_path,
        validators=[
            FileExtensionValidator(["pdf", "jpg", "jpeg", "png", "doc", "docx"]),
            validate_file_size,
            validate_file_signature,
        ],
        help_text="PDF, photo or Word file, up to 10 MB.",
    )
    expiry_date = models.DateField(
        null=True, blank=True, help_text="Only for things that run out, such as an ID or passport."
    )
    notes = models.CharField(max_length=300, blank=True)
    uploaded_by = models.ForeignKey(
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        editable=False,
        related_name="+",
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    objects = TenantDocumentQuerySet.as_manager()

    class Meta:
        ordering = ["tenant__full_name", "doc_type", "-uploaded_at"]

    def __str__(self) -> str:
        return f"{self.display_title} · {self.tenant}"

    @property
    def display_title(self) -> str:
        return self.title or self.get_doc_type_display()

    @property
    def extension(self) -> str:
        return os.path.splitext(self.file.name or "")[1].lower()

    @property
    def is_expired(self) -> bool:
        return bool(self.expiry_date and self.expiry_date < timezone.localdate())

    def clean(self):
        super().clean()
        if self.lease_id and self.tenant_id and self.lease.tenant_id != self.tenant_id:
            raise ValidationError({"lease": "That lease belongs to a different tenant."})
