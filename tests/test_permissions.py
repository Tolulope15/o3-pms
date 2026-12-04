from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.accounts.models import Role, User
from apps.accounts.permissions import ADD, CHANGE, DELETE, VIEW, has_role_perm
from apps.tenants.models import Lease, Tenant

pytestmark = pytest.mark.django_db

DATA_MODELS = ["properties.property", "properties.unit", "tenants.tenant", "tenants.lease"]


class TestRoleMatrix:
    @pytest.mark.parametrize("model", DATA_MODELS + ["accounts.user", "audit.auditlog"])
    @pytest.mark.parametrize("action", [VIEW, ADD, CHANGE, DELETE])
    def test_admin_can_do_everything(self, admin_user, model, action):
        assert has_role_perm(admin_user, action, model)

    @pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
    @pytest.mark.parametrize("model", DATA_MODELS)
    def test_accountant_and_viewer_are_read_only(self, make_user, role, model):
        user = make_user(role)
        assert has_role_perm(user, VIEW, model)
        for action in (ADD, CHANGE, DELETE):
            assert not has_role_perm(user, action, model)

    def test_property_manager_manages_units_tenants_leases_but_not_properties(self, manager):
        for model in ("properties.unit", "tenants.tenant", "tenants.lease"):
            assert has_role_perm(manager, ADD, model)
            assert has_role_perm(manager, CHANGE, model)
            assert not has_role_perm(manager, DELETE, model)
        assert has_role_perm(manager, VIEW, "properties.property")
        assert not has_role_perm(manager, ADD, "properties.property")
        assert not has_role_perm(manager, CHANGE, "properties.property")

    @pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.PROPERTY_MANAGER, Role.VIEWER])
    @pytest.mark.parametrize("model", ["accounts.user", "audit.auditlog"])
    def test_only_admin_touches_users_and_audit_log(self, make_user, role, model):
        user = make_user(role)
        for action in (VIEW, ADD, CHANGE, DELETE):
            assert not has_role_perm(user, action, model)

    def test_inactive_user_has_no_permissions(self, admin_user):
        admin_user.is_active = False
        admin_user.save()
        assert not has_role_perm(admin_user, VIEW, "tenants.lease")

    def test_new_users_default_to_least_privilege(self, db):
        user = User.objects.create_user("new", "new@o3.test", "pw-123456789")
        assert user.role == Role.VIEWER

    def test_createsuperuser_gives_the_admin_role(self, db):
        user = User.objects.create_superuser("boss", "boss@o3.test", "pw-123456789")
        assert user.role == Role.ADMIN and user.is_staff


class TestAdminEnforcement:
    """The rules must hold on the real admin pages, not just in the helper."""

    @pytest.mark.parametrize(
        "url_name",
        [
            "admin:properties_property_changelist",
            "admin:properties_unit_changelist",
            "admin:tenants_tenant_changelist",
            "admin:tenants_lease_changelist",
        ],
    )
    @pytest.mark.parametrize("role", list(Role))
    def test_everyone_can_open_the_data_lists(self, login, make_user, manager, role, url_name):
        user = manager if role == Role.PROPERTY_MANAGER else make_user(role)
        assert login(user).get(reverse(url_name)).status_code == 200

    @pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.PROPERTY_MANAGER, Role.VIEWER])
    @pytest.mark.parametrize(
        "url_name", ["admin:accounts_user_changelist", "admin:audit_auditlog_changelist"]
    )
    def test_non_admins_cannot_open_users_or_audit_log(
        self, login, make_user, manager, role, url_name
    ):
        user = manager if role == Role.PROPERTY_MANAGER else make_user(role)
        assert login(user).get(reverse(url_name)).status_code == 403

    def test_admin_can_open_users_and_audit_log(self, login, admin_user):
        client = login(admin_user)
        assert client.get(reverse("admin:accounts_user_changelist")).status_code == 200
        assert client.get(reverse("admin:audit_auditlog_changelist")).status_code == 200

    @pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
    def test_read_only_roles_cannot_add_tenants(self, login, make_user, role):
        assert login(make_user(role)).get(reverse("admin:tenants_tenant_add")).status_code == 403

    @pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER])
    def test_read_only_roles_cannot_save_changes(self, login, make_user, make_tenant, role):
        tenant = make_tenant()
        url = reverse("admin:tenants_tenant_change", args=[tenant.pk])
        client = login(make_user(role))
        assert client.get(url).status_code == 200  # may look
        response = client.post(url, {"full_name": "Hacked", "phone": "08000000000"})
        assert response.status_code == 403  # may not touch
        tenant.refresh_from_db()
        assert tenant.full_name == "Ada Obi"

    @pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.VIEWER, Role.PROPERTY_MANAGER])
    def test_only_admin_can_delete(self, login, make_user, manager, make_tenant, role):
        tenant = make_tenant()
        user = manager if role == Role.PROPERTY_MANAGER else make_user(role)
        url = reverse("admin:tenants_tenant_delete", args=[tenant.pk])
        client = login(user)
        assert client.get(url).status_code in (302, 403, 404)
        client.post(url, {"post": "yes"})
        assert Tenant.objects.filter(pk=tenant.pk).exists()

    def test_admin_can_delete_a_tenant_without_leases(self, login, admin_user, make_tenant):
        tenant = make_tenant()
        url = reverse("admin:tenants_tenant_delete", args=[tenant.pk])
        login(admin_user).post(url, {"post": "yes"})
        assert not Tenant.objects.filter(pk=tenant.pk).exists()

    def test_viewer_never_sees_tenant_id_numbers(self, login, viewer, make_tenant):
        tenant = make_tenant(id_type="nin", id_number="12345678901")
        response = login(viewer).get(reverse("admin:tenants_tenant_change", args=[tenant.pk]))
        assert response.status_code == 200
        assert b"12345678901" not in response.content
        assert b"id_number" not in response.content

    def test_accountant_sees_tenant_id_numbers(self, login, accountant, make_tenant):
        tenant = make_tenant(id_type="nin", id_number="12345678901")
        response = login(accountant).get(reverse("admin:tenants_tenant_change", args=[tenant.pk]))
        assert b"12345678901" in response.content


class TestPropertyManagerScoping:
    @pytest.fixture
    def world(self, lekki_unit, ikoyi_unit, make_lease, make_tenant):
        lekki_tenant = make_tenant("Lekki Tenant")
        ikoyi_tenant = make_tenant("Ikoyi Tenant", phone="08099999999")
        return {
            "lekki_lease": make_lease(lekki_unit, tenant=lekki_tenant),
            "ikoyi_lease": make_lease(ikoyi_unit, tenant=ikoyi_tenant),
            "lekki_tenant": lekki_tenant,
            "ikoyi_tenant": ikoyi_tenant,
        }

    def test_querysets_only_return_assigned_properties(
        self, manager, lekki, ikoyi, lekki_unit, ikoyi_unit, world
    ):
        from apps.properties.models import Property, Unit

        assert list(Property.objects.for_user(manager)) == [lekki]
        assert list(Unit.objects.for_user(manager)) == [lekki_unit]
        assert list(Lease.objects.for_user(manager)) == [world["lekki_lease"]]
        assert list(Tenant.objects.for_user(manager)) == [world["lekki_tenant"]]

    def test_manager_with_no_assignments_sees_nothing(self, make_user, world):
        from apps.properties.models import Property

        nobody = make_user(Role.PROPERTY_MANAGER)
        assert not Property.objects.for_user(nobody).exists()
        assert not Lease.objects.for_user(nobody).exists()
        assert not Tenant.objects.for_user(nobody).exists()

    def test_other_roles_see_everything(self, accountant, viewer, admin_user, world):
        for user in (accountant, viewer, admin_user):
            assert Lease.objects.for_user(user).count() == 2

    def test_tenant_a_manager_just_created_is_visible_before_a_lease_exists(self, manager, login):
        client = login(manager)
        response = client.post(
            reverse("admin:tenants_tenant_add"),
            {
                "full_name": "New Person",
                "phone": "08031112222",
                "leases-TOTAL_FORMS": "0",
                "leases-INITIAL_FORMS": "0",
                "leases-MIN_NUM_FORMS": "0",
                "leases-MAX_NUM_FORMS": "1000",
                "documents-TOTAL_FORMS": "0",
                "documents-INITIAL_FORMS": "0",
                "documents-MIN_NUM_FORMS": "0",
                "documents-MAX_NUM_FORMS": "1000",
            },
        )
        assert response.status_code == 302
        created = Tenant.objects.get(full_name="New Person")
        assert created.created_by == manager
        assert created in Tenant.objects.for_user(manager)

    def test_changelists_hide_other_properties(self, login, manager, world):
        client = login(manager)
        body = client.get(reverse("admin:tenants_lease_changelist")).content.decode()
        assert "Lekki Tenant" in body
        assert "Ikoyi Tenant" not in body
        body = client.get(reverse("admin:tenants_tenant_changelist")).content.decode()
        assert "Lekki Tenant" in body
        assert "Ikoyi Tenant" not in body

    def test_cannot_open_or_change_a_lease_in_another_property(self, login, manager, world):
        client = login(manager)
        url = reverse("admin:tenants_lease_change", args=[world["ikoyi_lease"].pk])
        assert client.get(url).status_code == 302  # "does not exist" redirect
        client.post(url, {"rent_amount": "1"})
        world["ikoyi_lease"].refresh_from_db()
        assert world["ikoyi_lease"].rent_amount == Decimal("2500000.00")

    def test_can_change_a_lease_in_an_assigned_property(self, login, manager, world):
        lease = world["lekki_lease"]
        client = login(manager)
        assert client.get(reverse("admin:tenants_lease_change", args=[lease.pk])).status_code == 200

    def test_cannot_open_a_tenant_who_only_rents_elsewhere(self, login, manager, world):
        url = reverse("admin:tenants_tenant_change", args=[world["ikoyi_tenant"].pk])
        assert login(manager).get(url).status_code == 302

    def test_cannot_create_a_lease_on_a_unit_in_another_property(
        self, login, manager, ikoyi_unit, make_tenant
    ):
        tenant = make_tenant("Mine")
        Tenant.objects.filter(pk=tenant.pk).update(created_by=manager)
        response = login(manager).post(
            reverse("admin:tenants_lease_add"),
            {
                "tenant": tenant.pk,
                "unit": ikoyi_unit.pk,
                "start_date": "2026-01-01",
                "end_date": "2027-01-01",
                "rent_amount": "1000000",
                "frequency": "annual",
                "service_charge": "0",
                "caution_deposit": "0",
                "status": "active",
            },
        )
        assert response.status_code == 200  # form re-shown with an error, nothing saved
        assert not Lease.objects.filter(unit=ikoyi_unit).exists()

    def test_can_create_a_lease_on_an_assigned_unit(self, login, manager, lekki_unit, make_tenant):
        tenant = make_tenant("Mine")
        Tenant.objects.filter(pk=tenant.pk).update(created_by=manager)
        response = login(manager).post(
            reverse("admin:tenants_lease_add"),
            {
                "tenant": tenant.pk,
                "unit": lekki_unit.pk,
                "start_date": "2026-01-01",
                "end_date": "2027-01-01",
                "rent_amount": "1000000",
                "frequency": "annual",
                "service_charge": "0",
                "caution_deposit": "0",
                "status": "active",
            },
        )
        assert response.status_code == 302
        lekki_unit.refresh_from_db()
        assert lekki_unit.status == "occupied"

    def test_second_active_lease_is_blocked_in_the_admin_form(
        self, login, admin_user, lekki_unit, make_lease, make_tenant
    ):
        make_lease(lekki_unit)
        other = make_tenant("Second")
        response = login(admin_user).post(
            reverse("admin:tenants_lease_add"),
            {
                "tenant": other.pk,
                "unit": lekki_unit.pk,
                "start_date": "2026-01-01",
                "end_date": "2027-01-01",
                "rent_amount": "1",
                "frequency": "annual",
                "service_charge": "0",
                "caution_deposit": "0",
                "status": "active",
            },
        )
        assert response.status_code == 200
        assert b"already has an active lease" in response.content
        assert lekki_unit.leases.count() == 1


class TestLeaseAgreementDownload:
    @pytest.fixture
    def lease_with_file(self, lekki_unit, make_lease):
        from django.core.files.base import ContentFile

        lease = make_lease(lekki_unit)
        lease.agreement_file.save("agreement.pdf", ContentFile(b"%PDF-1.4 test"))
        return lease

    def test_anonymous_is_sent_to_login(self, client, lease_with_file):
        response = client.get(reverse("lease-agreement", args=[lease_with_file.pk]))
        assert response.status_code == 302 and "/admin/login/" in response["Location"]

    def test_permitted_user_can_download(self, login, accountant, lease_with_file):
        response = login(accountant).get(reverse("lease-agreement", args=[lease_with_file.pk]))
        assert response.status_code == 200
        assert b"".join(response.streaming_content) == b"%PDF-1.4 test"
        assert "attachment" in response["Content-Disposition"]

    def test_manager_of_another_property_gets_404(self, login, make_user, ikoyi, lease_with_file):
        other = make_user(Role.PROPERTY_MANAGER)
        other.assigned_properties.add(ikoyi)
        response = login(other).get(reverse("lease-agreement", args=[lease_with_file.pk]))
        assert response.status_code == 404

    def test_stored_file_name_is_random_not_the_upload_name(self, lease_with_file):
        name = lease_with_file.agreement_file.name
        assert name.startswith("lease_agreements/")
        assert "agreement.pdf" not in name  # the uploaded name is not kept
        assert name.endswith(".pdf")

    def test_files_are_not_publicly_served(self, client, lease_with_file):
        assert client.get("/media/" + lease_with_file.agreement_file.name).status_code == 404

    def test_dangerous_file_types_are_rejected(self, lekki_unit, make_lease):
        from django.core.exceptions import ValidationError
        from django.core.files.uploadedfile import SimpleUploadedFile

        lease = make_lease(lekki_unit)
        lease.agreement_file = SimpleUploadedFile("evil.html", b"<script>alert(1)</script>")
        with pytest.raises(ValidationError) as exc:
            lease.full_clean()
        assert "agreement_file" in exc.value.message_dict


class TestUserAdmin:
    def test_admin_can_create_a_property_manager_with_assignments(self, login, admin_user, lekki):
        response = login(admin_user).post(
            reverse("admin:accounts_user_add"),
            {
                "username": "femi",
                "email": "Femi@O3.test",
                "first_name": "Femi",
                "last_name": "Ade",
                "role": Role.PROPERTY_MANAGER,
                "assigned_properties": [lekki.pk],
                "password1": "Another-Str0ng-pass",
                "password2": "Another-Str0ng-pass",
            },
        )
        assert response.status_code == 302, response.content.decode()[:2000]
        femi = User.objects.get(username="femi")
        assert femi.role == Role.PROPERTY_MANAGER
        assert femi.email == "femi@o3.test"  # normalised
        assert list(femi.assigned_properties.all()) == [lekki]
        assert femi.is_staff

    def test_email_must_be_unique_ignoring_case(self, make_user):
        from django.core.exceptions import ValidationError

        make_user(Role.VIEWER, email="same@o3.test")
        clash = User(username="other", email="SAME@o3.test", role=Role.VIEWER)
        with pytest.raises(ValidationError) as exc:
            clash.full_clean(exclude=["password"])
        assert "email" in exc.value.message_dict


def test_lease_money_default_values_are_decimal(lekki_unit, make_lease):
    lease = make_lease(lekki_unit)
    assert lease.service_charge == Decimal("0") and lease.caution_deposit == Decimal("0")
    assert lease.start_date == date(2026, 1, 1)


class TestInlinePermissionsUseTheParent:
    """Django hands an inline the PARENT record. It must never be looked up as one of the inline's
    own rows (that once made a manager's inline edits depend on ids happening to match)."""

    def test_manager_may_change_inline_rows_even_when_ids_differ(
        self, manager, lekki_unit, make_lease, make_tenant
    ):
        from django.contrib import admin
        from django.test import RequestFactory

        from apps.tenants.models import Tenant

        for n in range(5):  # tenants without leases push the next tenant's id past every lease id
            make_tenant(f"Filler {n}")
        tenant = make_tenant("Current")
        Tenant.objects.filter(pk=tenant.pk).update(created_by=manager)
        lease = make_lease(lekki_unit, tenant=tenant)
        assert not type(lease).objects.filter(pk=tenant.pk).exists()  # no lease shares its id

        request = RequestFactory().get("/")
        request.user = manager
        tenant_admin = admin.site._registry[Tenant]
        (inline,) = [
            i
            for i in tenant_admin.get_inline_instances(request, tenant)
            if i.model._meta.label_lower == "tenants.lease"
        ]
        assert inline.has_change_permission(request, tenant)
        assert inline.has_add_permission(request, tenant)
        assert not inline.has_delete_permission(request, tenant)  # managers never delete
