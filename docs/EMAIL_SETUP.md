# Email setup (Gmail for now)

Until this is done the system works normally but sends no email. Each reminder shows in
**Message log** as "Email is not set up yet", and goes out automatically once you finish.

## 1. Turn on 2-step verification on the company Gmail account
Google Account → Security → 2-Step Verification → Get started. It needs a phone number.

## 2. Create an App Password
Open https://myaccount.google.com/apppasswords while signed in to that account, name it
"O3 PMS" and click Create. Google shows a 16-character code once. Copy it.
(If the page is not available, 2-step verification is not fully on yet, or the account is a
managed work or school account.)

## 3. Put it in `.env`
```
EMAIL_HOST_USER=03propertiesltd@gmail.com
EMAIL_HOST_PASSWORD=abcd efgh ijkl mnop
```
Spaces in the password are fine. Never use the normal Gmail password, never share the App
Password in chat or email, and never commit `.env`.

## 4. Restart and test
```
docker compose up -d --force-recreate web worker beat
docker compose exec web python manage.py send_reminders
```
Then check **Message log**. To test one invoice: open Invoices, tick one, choose
"Send selected invoices by email". Use a tenant record that has your own email address.

## Changing to a company email later
Edit only `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` and (for another provider) `EMAIL_HOST`,
`EMAIL_PORT`, then restart as above. No code changes.

## Limits
Gmail allows roughly 500 emails a day, plenty for rent reminders. Mail from a plain Gmail
address is more likely to land in spam than mail from a company domain.
