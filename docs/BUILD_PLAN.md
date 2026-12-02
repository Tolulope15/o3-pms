# Build plan

| Phase | Scope | Status |
|---|---|---|
| 1 | Setup, roles, properties, units, tenants, leases, audit log | Done |
| 2 | Rent schedule, payments and PDF receipts, rent dashboard, caution deposits, move-out checklists, editable expense categories, company details, logo branding | Done |
| 3 | Invoices (PDF), reminders by email and WhatsApp at 30/14/7 days, Celery jobs | Next |
| 3b | Tenant documents (ID copies, uploads), private and permission-checked | Planned |
| 4 | Rent-increase letters (PDF/Word) and notice tracker, lease-expiry alerts (90/60 days) | Planned |
| 5 | Expenses and yearly budgets per property, maintenance requests, reports with Excel export | Planned |
| 6 | Hardening: two-factor login for Admin and Accountant, backups, load checks | Planned |

## Decisions needed before Phase 3
- **WhatsApp provider**: Meta WhatsApp Cloud API (needs business verification and pre-approved
  message templates) or Twilio (simpler start, per-message fees).
- **Tenant consent** to be messaged on WhatsApp/email (NDPA): record it on the tenant.
- Email sender (SMTP service and from-address).

## Not yet tested
- The Docker build and `docker compose up` (tests run against PostgreSQL directly).
- Anything involving WhatsApp (not built).
