from decimal import Decimal

import pytest
from django.urls import reverse

from apps.accounts.models import Role
from apps.audit.context import acting_as
from apps.audit.models import AuditLog
from apps.properties.models import Property, Unit
from apps.tenants.models import Tenant

pytestmark = pytest.mark.django_db


def logs_for(obj):
    return AuditLog.objects.filter(model=obj._meta.label_lower, object_id=str(obj.pk))


class TestAuditTrail:
    def test_create_is_logged_with_who_and_values(self, admin_user):
        with acting_as(admin_user):
            tenant = Tenant.objects.create(full_name="Ada Obi", phone="08031234567")
        entry = logs_for(tenant).get()
        assert entry.action == "create"
        assert entry.user == admin_user and entry.user_repr == admin_user.username
        assert entry.changes["full_name"] == {"old": None, "new": "Ada Obi"}
        assert entry.timestamp is not None

    def test_update_logs_only_changed_fields_with_old_and_new(self, admin_user, lekki_unit):
        with acting_as(admin_user):
            lekki_unit.current_rent = Decimal("3000000.00")
            lekki_unit.save()
        entry = logs_for(lekki_unit).get(action="update")
        assert entry.changes == {"current_rent": {"old": "2500000.00", "new": "3000000.00"}}

    def test_save_without_changes_is_not_logged(self, admin_user, lekki_unit):
        before = logs_for(lekki_unit).count()
        with acting_as(admin_user):
            lekki_unit.save()
            lekki_unit.save()
        assert logs_for(lekki_unit).count() == before

    def test_delete_is_logged_with_the_final_values(self, admin_user, make_tenant):
        tenant = make_tenant("Short Stay")
        pk = tenant.pk
        with acting_as(admin_user):
            tenant.delete()
        entry = AuditLog.objects.get(model="tenants.tenant", object_id=str(pk), action="delete")
        assert entry.changes["full_name"] == {"old": "Short Stay", "new": None}
        assert entry.object_repr == "Short Stay"
        assert entry.user == admin_user

    def test_changes_outside_a_request_are_attributed_to_system(self, lekki):
        entry = logs_for(lekki).get()
        assert entry.user is None and entry.user_repr == "system"

    def test_lease_creation_logs_the_lease_and_the_unit_status_change(
        self, admin_user, lekki_unit, make_lease
    ):
        with acting_as(admin_user):
            lease = make_lease(lekki_unit)
        assert logs_for(lease).get().action == "create"
        unit_entry = logs_for(lekki_unit).get(action="update")
        assert unit_entry.changes["status"] == {"old": "vacant", "new": "occupied"}

    def test_every_audited_model_is_covered(self, admin_user, make_user):
        with acting_as(admin_user):
            prop = Property.objects.create(name="P", address="a", area="Ajah")
            unit = Unit.objects.create(property=prop, unit_label="1")
            user = make_user(Role.VIEWER)
        for obj in (prop, unit, user):
            assert logs_for(obj).filter(action="create").exists()


class TestSensitiveValuesAreNotCopied:
    def test_password_hash_never_enters_the_log(self, admin_user, make_user):
        with acting_as(admin_user):
            user = make_user(Role.VIEWER)
            user.set_password("A-different-Pass-99")
            user.save()
        dumped = " ".join(str(e.changes) for e in logs_for(user))
        assert "pbkdf2" not in dumped and "A-different" not in dumped
        change = logs_for(user).get(action="update").changes["password"]
        assert change == {"old": "[hidden]", "new": "[hidden]"}

    def test_tenant_id_number_is_masked(self, admin_user, make_tenant):
        with acting_as(admin_user):
            tenant = make_tenant(id_type="nin", id_number="12345678901")
            tenant.id_number = "99999999999"
            tenant.save()
        dumped = " ".join(str(e.changes) for e in logs_for(tenant))
        assert "12345678901" not in dumped and "99999999999" not in dumped
        assert logs_for(tenant).get(action="update").changes["id_number"] == {
            "old": "[hidden]",
            "new": "[hidden]",
        }

    def test_logging_in_does_not_create_noise(self, client, admin_user):
        before = logs_for(admin_user).count()
        client.force_login(admin_user)  # updates last_login
        assert logs_for(admin_user).count() == before


class TestAssignedPropertiesAreAudited:
    def test_assigning_a_property_is_logged(self, admin_user, make_user, lekki):
        user = make_user(Role.PROPERTY_MANAGER)
        with acting_as(admin_user):
            user.assigned_properties.add(lekki)
        entry = logs_for(user).get(action="update")
        assert entry.changes["assigned_properties"] == {"old": [], "new": ["Lekki Gardens"]}

    def test_removing_a_property_is_logged(self, admin_user, manager):
        with acting_as(admin_user):
            manager.assigned_properties.clear()
        entry = logs_for(manager).filter(action="update").latest("id")
        assert entry.changes["assigned_properties"] == {"old": ["Lekki Gardens"], "new": []}


class TestThroughTheAdmin:
    def test_edit_in_the_admin_records_the_signed_in_user(self, login, admin_user, lekki_unit):
        response = login(admin_user).post(
            reverse("admin:properties_unit_change", args=[lekki_unit.pk]),
            {
                "property": lekki_unit.property_id,
                "unit_label": "A1",
                "type": "flat",
                "bedrooms": "3",
                "status": "vacant",
                "current_rent": "2750000.00",
            },
        )
        assert response.status_code == 302
        entry = logs_for(lekki_unit).get(action="update")
        assert entry.user == admin_user
        assert entry.changes["current_rent"]["new"] == "2750000.00"
        assert entry.changes["bedrooms"] == {"old": None, "new": 3}

    def test_user_context_does_not_leak_between_requests(self, login, admin_user, lekki):
        login(admin_user).get(reverse("admin:index"))
        lekki.name = "Renamed outside a request"
        lekki.save()
        assert logs_for(lekki).filter(action="update").latest("id").user_repr == "system"


class TestAuditLogIsAppendOnly:
    def test_entries_cannot_be_edited_or_deleted(self, lekki):
        entry = logs_for(lekki).get()
        entry.action = "delete"
        with pytest.raises(PermissionError):
            entry.save()
        with pytest.raises(PermissionError):
            entry.delete()

    def test_admin_pages_offer_no_add_edit_or_delete(self, login, admin_user, lekki):
        entry = logs_for(lekki).get()
        client = login(admin_user)
        assert client.get(reverse("admin:audit_auditlog_add")).status_code == 403
        assert (
            client.post(
                reverse("admin:audit_auditlog_delete", args=[entry.pk]), {"post": "yes"}
            ).status_code
            == 403
        )
        assert (
            client.get(reverse("admin:audit_auditlog_change", args=[entry.pk])).status_code == 200
        )
        assert AuditLog.objects.filter(pk=entry.pk).exists()

    def test_deleting_the_acting_user_keeps_the_log_entry(self, admin_user, make_user):
        victim = make_user(Role.VIEWER)
        with acting_as(victim):
            tenant = Tenant.objects.create(full_name="X", phone="08031234567")
        victim.delete()
        entry = logs_for(tenant).get()
        assert entry.user is None and entry.user_repr == victim.username
