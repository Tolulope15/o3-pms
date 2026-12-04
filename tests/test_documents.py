from datetime import date, timedelta

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from apps.documents.models import DocumentType, TenantDocument

pytestmark = pytest.mark.django_db

PDF = b"%PDF-1.4 test"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


@pytest.fixture
def tenant(make_tenant):
    return make_tenant("Ada Obi")


@pytest.fixture
def lekki_tenant(lekki_unit, make_lease, make_tenant):
    tenant = make_tenant("Lekki Tenant")
    make_lease(lekki_unit, tenant=tenant)
    return tenant


@pytest.fixture
def ikoyi_tenant(ikoyi_unit, make_lease, make_tenant):
    tenant = make_tenant("Ikoyi Tenant")
    make_lease(ikoyi_unit, tenant=tenant)
    return tenant


def add(tenant, name="id.pdf", data=PDF, **kwargs):
    kwargs.setdefault("doc_type", DocumentType.NATIONAL_ID)
    document = TenantDocument(tenant=tenant, file=SimpleUploadedFile(name, data), **kwargs)
    document.full_clean()
    document.save()
    return document


class TestModel:
    def test_files_are_stored_under_a_random_name(self, tenant):
        document = add(tenant, "my passport.pdf")
        assert document.file.name.startswith("tenant_documents/")
        assert "passport" not in document.file.name and document.file.name.endswith(".pdf")

    def test_the_title_falls_back_to_the_type(self, tenant):
        assert add(tenant).display_title == "National ID / NIN slip"
        assert add(tenant, title="Ada's ID").display_title == "Ada's ID"

    @pytest.mark.parametrize("name", ["virus.exe", "page.html", "script.svg"])
    def test_other_file_types_are_refused(self, tenant, name):
        with pytest.raises(ValidationError):
            add(tenant, name, b"x")

    def test_a_file_must_really_be_what_its_name_says(self, tenant):
        with pytest.raises(ValidationError, match="not a real PDF"):
            add(tenant, "fake.pdf", b"<html>not a pdf</html>")
        with pytest.raises(ValidationError, match="not a real PNG"):
            add(tenant, "fake.png", PDF)
        add(tenant, "real.png", PNG)

    def test_the_lease_must_belong_to_the_tenant(self, tenant, lekki_tenant):
        lease = lekki_tenant.leases.get()
        with pytest.raises(ValidationError, match="different tenant"):
            add(tenant, lease=lease)

    def test_expiry(self, tenant):
        yesterday = timezone.localdate() - timedelta(days=1)
        assert add(tenant, expiry_date=yesterday).is_expired
        assert not add(tenant).is_expired

    def test_a_tenant_with_documents_cannot_be_deleted_by_accident(self, tenant):
        from django.db.models import ProtectedError

        add(tenant)
        with pytest.raises(ProtectedError):
            tenant.delete()


class TestAccess:
    def test_a_manager_gets_only_their_properties_documents(
        self, login, manager, lekki_tenant, ikoyi_tenant
    ):
        own, other = add(lekki_tenant), add(ikoyi_tenant)
        client = login(manager)
        response = client.get(reverse("tenant-document", args=[own.pk]))
        assert response.status_code == 200 and b"".join(response.streaming_content) == PDF
        assert response["Cache-Control"] == "private, no-store"
        assert client.get(reverse("tenant-document", args=[other.pk])).status_code == 404

    def test_documents_open_inline_but_word_files_download(self, login, admin_user, tenant):
        pdf = add(tenant)
        word = add(tenant, "letter.docx", b"PK\x03\x04 zip")
        client = login(admin_user)
        assert (
            "attachment"
            not in client.get(reverse("tenant-document", args=[pdf.pk]))["Content-Disposition"]
        )
        assert (
            "attachment"
            in client.get(reverse("tenant-document", args=[word.pk]))["Content-Disposition"]
        )

    def test_the_download_name_does_not_expose_the_stored_name(self, login, admin_user, tenant):
        document = add(tenant)
        header = login(admin_user).get(reverse("tenant-document", args=[document.pk]))[
            "Content-Disposition"
        ]
        assert "ada-obi-national_id.pdf" in header and "tenant_documents" not in header

    def test_the_viewer_cannot_see_id_documents(self, login, viewer, tenant):
        document = add(tenant)
        client = login(viewer)
        assert client.get(reverse("tenant-document", args=[document.pk])).status_code == 403
        assert client.get(reverse("admin:documents_tenantdocument_changelist")).status_code == 403

    def test_an_accountant_can_read_but_not_change(self, login, accountant, tenant):
        document = add(tenant)
        client = login(accountant)
        assert client.get(reverse("tenant-document", args=[document.pk])).status_code == 200
        change = reverse("admin:documents_tenantdocument_change", args=[document.pk])
        assert client.post(change, {"doc_type": "other"}).status_code == 403

    def test_the_link_needs_a_login(self, client, tenant):
        document = add(tenant)
        response = client.get(reverse("tenant-document", args=[document.pk]))
        assert response.status_code == 302 and "login" in response["Location"]

    def test_a_missing_file_is_a_404_not_a_crash(self, login, admin_user, tenant):
        document = add(tenant)
        document.file.storage.delete(document.file.name)
        assert (
            login(admin_user).get(reverse("tenant-document", args=[document.pk])).status_code == 404
        )


class TestAdmin:
    def post(self, tenant, **extra):
        return {
            "tenant": tenant.pk,
            "doc_type": "national_id",
            "title": "",
            "expiry_date": "",
            "notes": "",
            "file": SimpleUploadedFile("id.pdf", PDF),
            **extra,
        }

    def test_a_manager_uploads_for_their_tenant_and_it_records_who(
        self, login, manager, lekki_tenant
    ):
        response = login(manager).post(
            reverse("admin:documents_tenantdocument_add"), self.post(lekki_tenant)
        )
        assert response.status_code == 302
        assert TenantDocument.objects.get().uploaded_by == manager

    def test_a_manager_cannot_upload_for_another_properties_tenant(
        self, login, manager, ikoyi_tenant
    ):
        response = login(manager).post(
            reverse("admin:documents_tenantdocument_add"), self.post(ikoyi_tenant)
        )
        assert response.status_code == 200 and not TenantDocument.objects.exists()

    def test_a_fake_pdf_is_refused_with_a_message(self, login, admin_user, tenant):
        bad = self.post(tenant, file=SimpleUploadedFile("x.pdf", b"nope"))
        response = login(admin_user).post(reverse("admin:documents_tenantdocument_add"), bad)
        assert response.status_code == 200 and b"not a real PDF" in response.content
        assert not TenantDocument.objects.exists()

    def test_the_tenant_page_shows_documents_to_those_who_may_see_them(
        self, login, admin_user, viewer, lekki_tenant
    ):
        add(lekki_tenant)
        url = reverse("admin:tenants_tenant_change", args=[lekki_tenant.pk])
        assert b"ocuments (ID copies" in login(admin_user).get(url).content
        assert b"ocuments (ID copies" not in login(viewer).get(url).content

    def test_a_document_can_be_added_from_the_tenant_page(self, login, manager, lekki_tenant):
        url = reverse("admin:tenants_tenant_change", args=[lekki_tenant.pk])
        lease = lekki_tenant.leases.get()
        data = {
            "full_name": lekki_tenant.full_name,
            "phone": lekki_tenant.phone,
            "email_reminders": "on",
            "leases-TOTAL_FORMS": "1",
            "leases-INITIAL_FORMS": "1",
            "leases-MIN_NUM_FORMS": "0",
            "leases-MAX_NUM_FORMS": "1000",
            "leases-0-id": lease.pk,
            "leases-0-tenant": lekki_tenant.pk,
            "leases-0-unit": lease.unit_id,
            "leases-0-start_date": lease.start_date.isoformat(),
            "leases-0-end_date": lease.end_date.isoformat(),
            "leases-0-rent_amount": str(lease.rent_amount),
            "leases-0-frequency": lease.frequency,
            "leases-0-status": lease.status,
            "leases-0-service_charge": str(lease.service_charge),
            "leases-0-caution_deposit": str(lease.caution_deposit),
            "documents-TOTAL_FORMS": "1",
            "documents-INITIAL_FORMS": "0",
            "documents-MIN_NUM_FORMS": "0",
            "documents-MAX_NUM_FORMS": "1000",
            "documents-0-doc_type": "guarantor",
            "documents-0-file": SimpleUploadedFile("g.pdf", PDF),
        }
        response = login(manager).post(url, data)
        if response.status_code != 302:
            problems = [list(response.context["errors"])] + [
                [f.errors, f.non_form_errors()]
                for f in (x.formset for x in response.context["inline_admin_formsets"])
            ]
            pytest.fail(f"form errors: {problems}")
        document = TenantDocument.objects.get()
        assert document.doc_type == "guarantor" and document.uploaded_by == manager

    def test_expired_ids_can_be_filtered(self, login, admin_user, tenant):
        old = add(tenant, title="OLD-ONE", expiry_date=date(2020, 1, 1))
        add(tenant, title="NO-EXPIRY")
        page = login(admin_user).get(
            reverse("admin:documents_tenantdocument_changelist") + "?expiry=expired"
        )
        assert b"OLD-ONE" in page.content and b"NO-EXPIRY" not in page.content
        assert old.is_expired

    def test_uploads_are_in_the_audit_log(self, login, admin_user, tenant):
        from apps.audit.models import AuditLog

        login(admin_user).post(reverse("admin:documents_tenantdocument_add"), self.post(tenant))
        assert AuditLog.objects.filter(model="documents.tenantdocument", action="create").exists()
