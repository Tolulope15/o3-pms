# O3 Limited Property Management System

Django 5 + PostgreSQL 16 + Redis, run with Docker Compose.
This is **Phase 2** of the technical specification. Phase 1: login and roles, properties, units,
tenants, leases, admin data entry, audit log. Phase 2 adds the rent schedule, payments with PDF
receipts, the rent dashboard, caution deposits, move-out checklists, editable expense categories,
company details and O3 branding.

Not built yet (see `docs/BUILD_PLAN.md`): invoices, email/WhatsApp reminders, tenant documents,
rent-increase letters, expenses and budgets, maintenance, reports, Celery jobs.

## Run it

```bash
cp .env.example .env
# Edit .env: set SECRET_KEY and POSTGRES_PASSWORD (and the same password inside DATABASE_URL).

docker compose up --build
docker compose exec web python manage.py createsuperuser   # creates a full Admin (Director)
```

Open <http://localhost:8000/admin/> and sign in.

Then, as the Admin:
1. **Users and roles → Users**: add people, choose their role, and for Property Managers pick the
   properties they look after.
2. **Properties**: add properties; units can be added on the same page.
3. **Tenants**: add tenants; leases can be added on the same page.
4. **Company details**: fill in the company name, address, bank account and receipt prefix once.
   Receipts use this. It is a single record and cannot be deleted.
5. **Expense categories**: add, rename, reorder or switch off categories (LAWMA, Diesel, Generator
   servicing and 9 more are pre-loaded).

Opening the admin home shows a button to the **rent dashboard** (`/dashboard/`): overdue rent aged
1-30, 31-60, 61-90 and 90+ days, rent due in 7 days and in 8-30 days, and collected this month and
year.

## Roles (spec section 3)

| Role | Properties, units, tenants, leases | Rent schedule | Payments | Deposits | Move-out | Users, audit log |
|---|---|---|---|---|---|---|
| Admin (Director) | everything, incl. delete | everything | everything | everything | everything | yes |
| Accountant | view | view | view + record | view + record | view | no |
| Property Manager | add/edit (assigned only) | view | none | view | add/edit (assigned) | no |
| Viewer | view (no ID numbers) | view | view | view | view | no |

Admins have total control of every record (properties, tenants, leases, rent rows, payments,
deposits, categories). Two things stay locked even for Admins: the audit log (append-only) and
deletion of the Company record. Accountants can add payments and deposit entries but not edit
them; the Admin corrects mistakes.
Only Admins can delete. Rules are enforced on the server (`apps/accounts/permissions.py`), and a
Property Manager's lists, search results, dropdowns and file downloads are all limited to their
assigned properties.

## Business rules

- **One active lease per unit**, enforced in validation *and* by a PostgreSQL partial unique
  index (`one_active_lease_per_unit`).
- A unit becomes **Occupied** when a lease is active and **Vacant** when the lease ends,
  is terminated or deleted. Maintenance units are left alone.
- Lease end date must be after the start date (also a database check constraint).
- Money is `Decimal` (₦, 2 places). Time zone is `Africa/Lagos`.
- Properties, units and tenants with lease history cannot be deleted (history is protected).
- Tenancy agreements are private: stored under random file names and only downloadable through
  a permission-checked link, never a public `/media/` URL.
- **Rent schedule** is generated from each lease (annual, biannual, quarterly or monthly, anchored
  to the lease start). Each period is rent plus service charge, due on the period start
  (`RENT_DUE_OFFSET_DAYS` shifts this). Changing lease dates or rent recalculates rows that are
  untouched and unpaid; paid, waived and hand-edited rows are never changed. Overdue is worked out
  from due dates when you look, not stored.
- **Payments** can be part-payments; overpaying a period is blocked. Each gets a receipt number
  `O3-RCT-2026-00001` (race-safe) and a PDF receipt with the logo. The "opening balance" method
  marks rent paid before this system started: no receipt, not counted as income.
- **Caution deposits** are a ledger (received, deduction, refund); you cannot take out more than
  is held. **Move-out checklists** start with 8 standard items; completing one does not end the
  lease.
- **Every create, edit and delete** of record of users, properties, units, tenants, leases, rent rows, payments, deposits, move-outs,
categories and company details is written to
  the audit log (who, what, when, old and new values). Passwords and tenant ID numbers are never
  copied into it. The log is read-only and visible to Admins only.

## Upgrading from Phase 1

```bash
docker compose up --build -d
docker compose exec web python manage.py migrate
docker compose exec web python manage.py generate_rent_schedules   # leases entered in Phase 1
```

`generate_rent_schedules` is safe to run again. Receipts need the WeasyPrint system libraries,
which the Dockerfile installs. For a non-Docker setup install Pango and a font such as DejaVu.

## Develop and test

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
export DEBUG=true SECRET_KEY=dev DATABASE_URL=postgres://o3:password@localhost:5432/o3_pms

pytest                         # tests (set DATABASE_URL to PostgreSQL to match production)
ruff check . && ruff format .  # lint and format
python manage.py makemigrations --check --dry-run
```

Without `DATABASE_URL`, `pytest` falls back to in-memory SQLite so it still runs anywhere.
GitHub Actions (`.github/workflows/ci.yml`) runs lint, the migration check and the tests against
PostgreSQL 16 on every push.

## Before going live

- Set `DEBUG=false`, a long random `SECRET_KEY`, `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`,
  and put Nginx or a load balancer with HTTPS in front (settings turn on secure cookies and HSTS
  automatically when `DEBUG` is off).
- Move `MEDIA_ROOT` to durable, backed-up storage (spec: S3-compatible bucket, daily backups).
- Optional two-factor login for Admin and Accountant (spec section 8) is planned for Phase 6.
