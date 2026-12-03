# WhatsApp setup (Meta WhatsApp Cloud API)

WhatsApp stays off until you finish this. Nothing else depends on it. Reminders and invoices go
by email in the meantime.

## What you need from Meta
1. A Meta Business account, verified for the business (O3 Limited).
2. A WhatsApp Business account with a phone number connected to the Cloud API.
3. Two **message templates**, approved by Meta (below).
4. A permanent access token (create a System User in Business Settings and give it access to the
   WhatsApp account) and the **Phone number ID**.

## The three templates
Create both in WhatsApp Manager → Message templates. Category: **Utility**. Language: English
(note its code, e.g. `en` or `en_GB`: it must match `WHATSAPP_TEMPLATE_LANGUAGE`). The body must
use exactly these five numbered placeholders, in this order:
{{1}} tenant name, {{2}} amount still owing, {{3}} unit and property, {{4}} due date,
{{5}} invoice number.

**Name `rent_reminder`**
> Hello {{1}}, this is a reminder from O3 Limited that your rent of {{2}} for {{3}} is due on
> {{4}}. Please pay by bank transfer and quote invoice {{5}} as your reference. Thank you.

**Name `rent_overdue`**
> Hello {{1}}, your rent of {{2}} for {{3}} was due on {{4}} and is still unpaid. Please pay as
> soon as possible and quote invoice {{5}} as your reference. If you have already paid, please
> send us your proof of payment. Thank you, O3 Limited.

**Name `rent_increase_notice`** (a different shape: four placeholders)
{{1}} tenant name, {{2}} unit and property, {{3}} new rent, {{4}} date it starts.
> Hello {{1}}, O3 Limited has issued a notice of increase in lease sum for {{2}}. The new rent is
> {{3}} from {{4}}. The full letter is sent to you by email. Please contact us if you have any
> questions. Thank you.

Meta asks for example values for each placeholder, e.g. Ada Obi, ₦2,500,000.00,
"A1, Lekki Gardens", 5 Jan 2027, O3-INV-2027-00001. Meta decides the category and may reclassify a
template. If you use different names, set `WHATSAPP_TEMPLATE_REMINDER` and
`WHATSAPP_TEMPLATE_OVERDUE` (and `WHATSAPP_TEMPLATE_INCREASE` for the letter notice) in `.env`.
The WhatsApp letter message is only a short notice: it does not carry the letter itself, so send
the letter by email too, or hand it over.

## Put it in `.env`
```
WHATSAPP_ENABLED=true
WHATSAPP_ACCESS_TOKEN=...
WHATSAPP_PHONE_NUMBER_ID=...
```
Restart: `docker compose up -d --force-recreate web worker beat`.

## Tenants
WhatsApp only goes to tenants whose record has **Send invoices and reminders by WhatsApp**
ticked. Tick it only once the tenant has agreed to receive WhatsApp messages from O3 Limited. The
number used is the WhatsApp number on the record, or the phone number if that is empty. Numbers
like 0803 123 4567 are converted to international form automatically.

## Test it
Make a tenant with your own number and the box ticked, open Invoices, tick one invoice, choose
"Send selected invoices by WhatsApp", and read the result in **Message log**. If Meta refuses,
the log shows Meta's reason (for example a template name that does not exist or is not yet
approved). The API version defaults to v26.0 and can be changed with `WHATSAPP_API_VERSION`.

## If Meta keeps blocking you
Twilio's WhatsApp service is the fallback. It would be a small change to one file
(`apps/notifications/whatsapp.py`); tell me and I will add it.
