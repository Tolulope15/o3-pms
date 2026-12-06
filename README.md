# O3 Limited Property Management System

Django 5 + PostgreSQL 16 + Redis, run with Docker Compose.
This is **Phase 9** of the technical specification. Phase 1: login and roles, properties, units,
tenants, leases, admin data entry, audit log. Phase 2: rent schedule, payments with PDF receipts,
the rent dashboard, caution deposits, move-out checklists, editable expense categories, company
details and O3 branding. Phase 3: PDF invoices, a daily reminder job, email and WhatsApp sending
and a message log. Phase 4: rent-increase letters (PDF and Word, on the O3 letterhead) with a
tracker. Phase 5: lease-expiry alerts, sending letters by email and WhatsApp, expenses with
receipts, yearly budgets, and a fuller dashboard. Phase 6: tenant documents (ID copies, agreements)
and maintenance requests. Phase 7: reports, viewable and downloadable as Excel or PDF. Phase 8: a tenant portal at `/portal/` (invoices, payments, receipts, lease,
fault reporting). Phase 9: two-factor sign-in for Admin and
Accountant, daily backups with restore, sign-in lock, health check and a load-check script (see
`docs/OPERATIONS.md`). See `docs/BUILD_PLAN.md` for what is next.

Setup guides: `docs/EMAIL_SETUP.md` (Gmail) and `docs/WHATSAPP_SETUP.md` (Meta).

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

6. **Email** (optional, can wait): follow `docs/EMAIL_SETUP.md`. Until then invoices are still made
   and every reminder shows in **Message log** as "Email is not set up yet".

Opening the admin home shows a button to the **rent dashboard** (`/dashboard/`): overdue rent aged
1-30, 31-60, 61-90 and 90+ days, rent due in 7 days and in 8-30 days, and collected this month and
year.

## Roles (spec section 3)

| Role | Properties, units, tenants, leases | Rent schedule | Payments | Invoices | Message log | Deposits | Move-out | Users, audit log |
|---|---|---|---|---|---|---|---|---|
| Admin (Director) | everything, incl. delete | everything | everything | everything | view, delete | everything | everything | yes |
| Accountant | view | view | view + record | view, create, send | view | view + record | view | no |
| Property Manager | add/edit (assigned only) | view | none | view | view (assigned) | view | add/edit (assigned) | no |
| Viewer | view (no ID numbers) | view | view | view | view | view | view | no |

Rent-increase letters: Admin everything, Property Manager add/edit for assigned properties (not
issued letters), Accountant and Viewer read and download. Sending a letter needs the same right as
editing one.

Expenses: Admin everything; Accountant adds and edits (no delete); Property Manager adds expenses
for assigned properties; Viewer reads. Budgets: only Admin sets them; everyone else reads.

Tenant documents: Admin everything; Property Manager adds and edits for tenants of their
properties; Accountant reads; **Viewer sees none** (ID copies are private, like ID numbers).
Maintenance requests: Admin everything; Property Manager adds and edits for assigned properties;
Accountant and Viewer read.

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
- **Invoices** (`O3-INV-2026-00001`) are made automatically 30 days before rent is due, or by hand
  from Rent schedule (select rows, "Create invoices"). One live invoice per rent period; to correct
  one, tick **void** and issue a new one (numbers are never reused). The PDF is drawn fresh each
  time, so it always shows the current balance after part-payments.
- **Reminders** go out once a day (08:00 Lagos time) at 30, 14 and 7 days before the due date, plus
  one "overdue" notice if still unpaid within 14 days after it. Older arrears are never chased
  automatically, so switching the system on does not message tenants about old debts. A message
  that was sent is never sent twice; one that failed or could not be sent is tried again the next
  day. You can run it by hand any time: `docker compose exec web python manage.py send_reminders`.
- **Consent per tenant:** each tenant has two boxes. *Email* is ticked by default (needs an email
  address). *WhatsApp* is unticked by default and must only be ticked once the tenant has agreed to
  WhatsApp messages (WhatsApp requires this). Existing tenants with an email address will start
  receiving emails once email is set up: untick the box for anyone who should not.
- **Message log** lists every invoice, reminder and letter with who, which channel, and whether it was
  sent, failed or could not be sent, and why. Invoices can also be sent by hand from the Invoices
  list ("Send selected invoices by email / WhatsApp").
- **Rent-increase letters** (Letters → Rent-increase letters, or "Draft a rent-increase letter" on a
  lease page). Pick the lease and type either the new rent or a percentage. The letter date, start
  date (default: the day after the lease ends) and pay-by date (default: 3 days before it starts)
  are filled in, and so are the amounts in words, the unit description and the signatory. Download
  it as **PDF** (the O3 letterhead) or **Word** (to edit before sending).
- **Sending a letter:** in the letters list, tick the letters and choose *Send selected letters to
  the tenant by email (PDF attached)* or *by WhatsApp (short notice)*. Every attempt is in the
  Message log and on the letter's page. When a draft is sent successfully it becomes *Issued* and
  its wording is fixed. Email goes to the tenant's address whether or not their reminder email box
  is ticked, because it is a formal notice; WhatsApp still needs the tenant's consent box and the
  approved template (see `docs/WHATSAPP_SETUP.md`). A withdrawn letter cannot be sent.
- **Lease-expiry alerts:** every morning (08:15 Lagos time) staff get one email listing leases that
  have come within **180 days** (6 months) of ending, and another when they come within **120 days**. Each lease
  is warned about once per stage. The email also says whether an increase letter exists. The two
  numbers and the address the alert goes to (default: the company email) are in Company details →
  Lease-expiry alerts. Run it by hand: `docker compose exec web python manage.py send_lease_alerts`.
  Needs email set up; if it is not, nothing is recorded and it tries again the next day. The lease
  list has an *Ending soon* filter, and the dashboard lists leases ending soon with a *Draft one*
  link.
- **Expenses** (Expenses → Expenses): date, property, optional unit, category (repairs, service
  charge, security, diesel... the list is editable under Expense categories), amount, who was
  paid, a note and a receipt (PDF or photo, up to 10 MB). Receipts are private and open only
  through a permission-checked link. *Receipt: Missing* can be filtered. Expenses are in the audit
  log.
- **Budgets** (Expenses → Budgets) are one amount per property, category and year. The list shows
  spent so far, what is left, and the percentage used. A line turns amber at 80% and red when over
  budget. Spending on a category with no budget shows as "no budget set" on the dashboard.
- **Tenant documents** (Documents → Tenant documents, or the *Documents* box on a tenant's own
  page): type (ID, passport, tenancy agreement, guarantor form, reference letter, proof of income,
  inspection report...), optional title, optional lease, optional expiry date, and the file (PDF,
  photo or Word, up to 10 MB). The system checks that a ".pdf" really is a PDF. Files are stored
  under random names, are never served from a public address, and open only through a
  permission-checked link, limited to the user's own properties. PDFs and photos open in the
  browser; Word files download. The list can be filtered to expired IDs or IDs expiring soon. A
  tenant who has documents cannot be deleted until the documents are removed.
- **Maintenance requests** (Maintenance → Maintenance requests): property, optional unit (empty
  means a common area), title, description, kind (plumbing, electrical, generator and power,
  security, structure...), priority (low to urgent), status (Open, In progress, Waiting, Fixed,
  Cancelled), who reported it, who is assigned (contractor or staff), a fix-by date, notes and
  photos. The list shows active jobs first, most urgent on top, and marks overdue ones. Marking a
  job *Fixed* stamps the date. Enter the **cost**, then use the action *Record the cost of selected
  fixed requests as an expense*: it creates an expense (in the job's budget category, default
  Repairs and maintenance) so the money counts against the budget; add the receipt on that
  expense. A job is only recorded once. The dashboard shows open, urgent and overdue jobs.
- **Reports** (button on the home page, "Reports (Excel and PDF)"). Pick a report, set the
  filters (property, dates or year) and click *Show*; then *Download Excel* or *Download PDF*.
  Available: Rent collected, Rent owing (arrears), Occupancy, Rent roll, Leases ending soon,
  Expenses, Expenses by category, Budget against spending, Maintenance jobs. People only get
  reports they have access to and only for their own properties (a Property Manager has no
  payment access, so no rent-collected report). The web page shows the first 1000 rows; the Excel
  file has all of them. Excel files hold real numbers and dates (so you can add them up and sort),
  and text is always stored as text, so a name can never run as a formula. Rent collected leaves
  out opening balances. Downloads are noted in the server log.
- **Dashboard** (button on the home page): rent collected and owing, money spent, collected less
  spent, leases ending soon, a month-by-month chart of rent collected against money spent, and
  budget against spending for the chosen year, filtered by property. People only see their own
  properties, and the spending parts need permission to view expenses.
- **Notice rule:** by default O3 recommends 6 months' notice and requires at least 3. A letter with
  less than the minimum cannot be saved; one between the two is allowed and flagged "short". Both
  numbers, the pay-by gap, the signatory name and title, an optional signature image, the letter
  title and the **wording itself** are in Company details → Rent-increase letters. Words in { }
  are filled in for each letter (the list is shown under the wording box). Changing the wording
  affects new letters only. A letter's wording is stored on it, and frozen once it is issued.
- **Letter status:** Draft, Issued to tenant, Acknowledged by tenant, Withdrawn. Property Managers
  can draft and edit letters for their properties, but cannot change an issued letter's amounts,
  dates or wording (an Admin can). Every change is in the audit log.
- **Caution deposits** are a ledger (received, deduction, refund); you cannot take out more than
  is held. **Move-out checklists** start with 8 standard items; completing one does not end the
  lease.
- **Every create, edit and delete** of record of users, properties, units, tenants, leases, rent rows, payments, deposits, move-outs,
categories and company details is written to
  the audit log (who, what, when, old and new values). Passwords and tenant ID numbers are never
  copied into it. The log is read-only and visible to Admins only.

## Upgrading

```bash
docker compose up --build -d          # also starts the "worker" and "beat" services
docker compose exec web python manage.py migrate
docker compose exec web python manage.py generate_rent_schedules   # only if coming from Phase 1
```

Phase 3 adds two background services: `worker` sends the messages and `beat` wakes it up once a
day. If they are not running, nothing is sent automatically, but `send_reminders` still works by
hand.

`generate_rent_schedules` is safe to run again. Receipts need the WeasyPrint system libraries,
which the Dockerfile installs (including the Carlito font the letters use). For a non-Docker setup install Pango and a font such as DejaVu.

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
