# Build plan

| Phase | Scope | Status |
|---|---|---|
| 1 | Setup, roles, properties, units, tenants, leases, audit log | Done |
| 2 | Rent schedule, payments and PDF receipts, rent dashboard, caution deposits, move-out checklists, editable expense categories, company details, logo branding | Done |
| 3 | Invoices (PDF), reminders by email and WhatsApp at 30/14/7 days, message log, Celery jobs | Done (WhatsApp not yet tried against Meta's live service) |
| 3b | Tenant documents (ID copies, uploads), private and permission-checked | Planned |
| 4 | Rent-increase letters (PDF and Word, O3 letterhead) and notice tracker | Done (download only) |
| 4b | Lease-expiry alerts (90/60 days), sending letters by email/WhatsApp | Planned |
| 5 | Expenses and yearly budgets per property, maintenance requests, reports with Excel export | Planned |
| 6 | Hardening: two-factor login for Admin and Accountant, backups, load checks | Planned |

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

## Not yet tested
- The Docker build and `docker compose up` (tests run against PostgreSQL directly), including the
  new worker and beat services.
- Sending real email through Gmail, and real WhatsApp messages. Both are covered by tests that
  replace the outside service, so the logic is checked but the live connection is not.
- The Word letter was checked by converting it with LibreOffice, not in Microsoft Word itself. The
  corner artwork is pinned to the page edges, which Word handles, but have a look in Word.
- The letter's corner artwork is redrawn from the sample letter. If you have the original artwork
  file, send it and it can be used exactly.
- WhatsApp needs Meta's approval of the two message templates before it can send anything.
