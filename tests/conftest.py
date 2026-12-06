from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.test import Client

from apps.accounts.models import Role, User
from apps.properties.models import Property, Unit
from apps.tenants.models import Lease, Tenant

PASSWORD = "S3cure-test-pass!"


@pytest.fixture(autouse=True)
def _private_media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"


@pytest.fixture(autouse=True)
def _fresh_cache():
    """Sign-in failure counts live in the cache; every test starts from zero."""
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def make_user(db):
    counter = {"n": 0}

    def _make(role, **kwargs):
        counter["n"] += 1
        n = counter["n"]
        return User.objects.create_user(
            username=kwargs.pop("username", f"{role}-{n}"),
            email=kwargs.pop("email", f"{role}-{n}@o3.test"),
            password=PASSWORD,
            role=role,
            **kwargs,
        )

    return _make


@pytest.fixture
def admin_user(make_user):
    return make_user(Role.ADMIN)


@pytest.fixture
def accountant(make_user):
    return make_user(Role.ACCOUNTANT)


@pytest.fixture
def viewer(make_user):
    return make_user(Role.VIEWER)


@pytest.fixture
def lekki(db):
    return Property.objects.create(name="Lekki Gardens", address="1 Admiralty Way", area="Lekki")


@pytest.fixture
def ikoyi(db):
    return Property.objects.create(name="Ikoyi Court", address="5 Bourdillon Rd", area="Ikoyi")


@pytest.fixture
def manager(make_user, lekki):
    """A Property Manager assigned to Lekki only."""
    user = make_user(Role.PROPERTY_MANAGER)
    user.assigned_properties.add(lekki)
    return user


@pytest.fixture
def lekki_unit(lekki):
    return Unit.objects.create(property=lekki, unit_label="A1", current_rent=Decimal("2500000"))


@pytest.fixture
def ikoyi_unit(ikoyi):
    return Unit.objects.create(property=ikoyi, unit_label="B1", current_rent=Decimal("4000000"))


@pytest.fixture
def make_tenant(db):
    def _make(name="Ada Obi", **kwargs):
        return Tenant.objects.create(
            full_name=name, phone=kwargs.pop("phone", "08031234567"), **kwargs
        )

    return _make


@pytest.fixture
def make_lease(make_tenant):
    def _make(unit, tenant=None, **kwargs):
        defaults = {
            "start_date": date(2026, 1, 1),
            "end_date": date(2026, 1, 1) + timedelta(days=365),
            "rent_amount": Decimal("2500000.00"),
        }
        defaults.update(kwargs)
        return Lease.objects.create(unit=unit, tenant=tenant or make_tenant(), **defaults)

    return _make


@pytest.fixture
def login():
    def _login(user) -> Client:
        client = Client()
        client.force_login(user)
        return client

    return _login


@pytest.fixture
def company(db):
    from apps.company.models import Company

    return Company.get()


@pytest.fixture
def make_row(db):
    """A rent schedule entry with exactly the due date, amount and amount paid you ask for."""
    from apps.billing.models import Payment, PaymentMethod
    from apps.tenants.models import RentSchedule

    def _make(lease, due, amount, paid=0):
        row = RentSchedule.objects.create(
            lease=lease, period_start=due, period_end=due, due_date=due, amount_due=Decimal(amount)
        )
        if paid:
            Payment.objects.create(
                schedule=row, amount=Decimal(paid), paid_on=due, method=PaymentMethod.CASH
            )
            row.refresh_from_db()
        return row

    return _make
