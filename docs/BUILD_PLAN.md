# Build plan

| Phase | Scope | Status |
|---|---|---|
| 1 | Setup, roles, properties, units, tenants, leases, audit log | Done |
| 2 | Rent schedule, payments and PDF receipts, rent dashboard, caution deposits, move-out checklists, editable expense categories, company details, logo branding | Done |
| 3 | Invoices (PDF), reminders by email and WhatsApp at 30/14/7 days, message log, Celery jobs | Done (WhatsApp not yet tried against Meta's live service) |
| 3b | Tenant documents (ID copies, uploads), private and permission-checked | Done in Phase 6 |
| 4 | Rent-increase letters (PDF and Word, O3 letterhead) and notice tracker | Done (download only) |
| 4b | Lease-expiry alerts (180/120 days to staff), sending letters by email (PDF) and WhatsApp (short notice) | Done |
| 5 | Expenses with receipts, yearly budgets per property and category, richer dashboard (spending, budget vs actual, leases ending, monthly chart) | Done |
| 6 | Tenant documents (private, permission-checked) and maintenance requests with photos, cost-to-expense, dashboard counts | Done |
| 7 | Reports (9) with Excel and PDF export | Done |
| 8 | Tenant portal: own login, rent and invoices, payments and receipts, lease and letters, fault reporting | Done |
| 9 | Hardening: two-factor login for Admin and Accountant, daily backups with restore, sign-in lock, health check, load check | Done |
| 10 | Online card payments; production hosting set-up | Planned (needs a payment provider and a host chosen) |

## Decisions made for Phase 3
- Email and WhatsApp together; WhatsApp through Meta's Cloud API (Twilio is the fallback if Meta
  verification keeps failing).
- Email sender: the company Gmail for now (App Password), to be swapped for a company-domain
  address later by editing `.env` only.
- Tenant consent is recorded on each tenant (email on by default, WhatsApp off by default).

## Decisions made for Phase 4
- Letters are PDF and Word. Increase entered as a new amount or a percentage.
- Notice: 6 months recommended, 3 minimum, both editable in Company details.
- Letter wording is editable in Company details and stored on each letter; frozen once issued.
- Signatory: Prince Omotoro (editable). A signature image is optional and was not copied from the
  sample letter.
- Download first, sending later.

## Decisions made for Phase 5
- Expense: date, property, optional unit, category, amount, paid to, note, receipt upload. No
  approval step. Admin and Accountant can edit; Property Manager can add for own properties.
- Budgets: per property, per category, per year; "near limit" at 80%.
- Alerts go to staff (company email by default), once per lease per stage.
- Letters are emailed with the PDF attached; the WhatsApp message is a short notice only.

## Decisions made for Phase 7
- One report definition drives the web page, the Excel file and the PDF, so they always agree.
- A report is visible only to roles that can view the underlying records, and is scoped to the
  user's properties.
- Not included yet: caution-deposit position and move-out reports, charts in reports, scheduled
  emailing of reports.

## Decisions made for Phase 6
- Tenant documents are hidden from the Viewer role; the Accountant can read them.
- Maintenance costs become expenses by an explicit action, never automatically.
- Maintenance photos are JPG or PNG; documents also allow PDF and Word.

## Worth knowing
- Alerts default to 180 and 120 days (6 and 4 months) before a lease ends, so there is time to send
  an increase letter with the recommended 6 months' notice. Change them in Company details.

## Not yet tested
- The Docker build and `docker compose up` (tests run against PostgreSQL directly), including the
  new worker and beat services.
- Sending real email through Gmail, and real WhatsApp messages. Both are covered by tests that
  replace the outside service, so the logic is checked but the live connection is not.
- The Word letter was checked by converting it with LibreOffice, not in Microsoft Word itself. The
  corner artwork is pinned to the page edges, which Word handles, but have a look in Word.
- The letter's corner artwork is redrawn from the sample letter. If you have the original artwork
  file, send it and it can be used exactly.
- WhatsApp needs Meta's approval of the three message templates before it can send anything.

## Decisions made for Phase 8
- A tenant's portal login is separate from staff logins (its own table and session keys), so a
  tenant can never reach the admin, whatever happens to their account.
- Staff invite a tenant from the Tenants list (action "Invite to the tenant portal"). The tenant
  gets an emailed link to choose a password. Links work once; invitations last 7 days, password
  resets 2 hours. Only a hash of the link code is stored.
- Sign-in uses the tenant's email. Five wrong passwords lock the account for 10 minutes. Signed
  out after 30 minutes idle. Switching access off takes effect on the next click.
- Tenants see only their own leases, rent, invoices, payments and receipts. Letters appear only
  once issued (never drafts or withdrawn ones). Documents, deposits, notes and ID details stay
  staff-only.
- Fault reports from the portal land in Maintenance as normal jobs, limited to 5 a day per tenant.
- Not included yet: online card payment, tenant self-service profile changes.

## Decisions made for Phase 9
- Two-factor with an authenticator app for Admin and Accountant (and any superuser). Property
  Manager and Viewer use a password only. Ten recovery codes; an Admin can reset someone.
- Tenants cannot edit their own details in the portal. What the office recorded is what is used.
- Backups: a daily database dump and uploads archive in `./backups`, 30 days kept, optional
  passphrase encryption, with a restore command and a warning on the Admin home page if they stop.
  Off-computer copies are left to the owner (see docs/OPERATIONS.md).
- Ten wrong passwords lock a username for 15 minutes (shared through Redis).
- Not done: a production compose file with HTTPS (depends on where it will be hosted).
