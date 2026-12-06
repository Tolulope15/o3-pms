# Keeping the system safe and running

## 1. Two-factor sign-in (Admin and Accountant)

Admin and Accountant sign in with their password **and** a 6-digit code from an authenticator app
(Google Authenticator or Microsoft Authenticator). Property Managers and Viewers sign in with a
password only.

**First time.** After typing the password, the system shows a QR code. Scan it with the app, type
the code the app shows, and save the **ten recovery codes** that appear (shown once only).

**Lost phone.** Sign in with the password, then type one recovery code in the code box. Each
recovery code works once. After signing in, open "Two-factor" (top right) and make new codes.

**Lost phone and no recovery codes.** Another Admin opens *Users and roles > Users*, ticks the
person and chooses "Reset two-factor sign-in". They set up again at their next sign-in. The reset
is written to the audit log. If the only Admin is locked out, the person running the server does:

    docker compose exec web python manage.py reset_two_factor <username>

**Safety built in.** A code works once. Five wrong codes lock that step for 10 minutes. Ten wrong
passwords lock that username for 15 minutes. Someone who only knows a password cannot swap the
authenticator for their own. Every new password sign-in asks for a code again.

**Switching it off** (not recommended) is `TWO_FACTOR_ENABLED=false` in `.env`.

## 2. Backups

The `backup` service in `docker-compose.yml` saves the database and the uploaded files (receipts,
agreements, photos) into the `backups` folder next to the project: the first time it starts, then
every day at 2 a.m. (Lagos). The last 30 days are kept. The admin home page shows a green line
with the time of the last good backup, or a red warning if backups stop (Admin only).

Back up right now:

    docker compose exec backup sh /scripts/backup.sh once

**A backup on the same computer is not enough.** Copy the `backups` folder somewhere else
regularly: an external drive, or cloud storage (Google Drive, OneDrive). If the computer is lost,
stolen or its disk dies, backups kept on it go with it.

**Encrypting.** The backups hold tenants' personal details and the two-factor secrets. Set
`BACKUP_PASSPHRASE` in `.env` and the files are encrypted (they end in `.enc`). Keep the
passphrase in a safe place, such as a password manager: **without it the backups cannot be opened.**

**Test a restore** once, on a spare copy of the project, before you need it for real.

### Restoring

This replaces everything currently in the system.

1. Stop the services that use the database:
   `docker compose stop web worker beat`
2. Restore. Use the file names in your `backups` folder (add the media file to bring back the
   uploads too):

       docker compose run --rm restore /backups/db-YYYYMMDD-HHMMSS.dump /backups/media-YYYYMMDD-HHMMSS.tar.gz

   Type `YES` when asked. For encrypted files (`.enc`) the passphrase in `.env` is used.
3. Start again: `docker compose up -d`

## 3. Is it up? (health check)

`/healthz` answers `{"status": "ok"}` when the site can reach its database (and 503 when not). Docker
uses it to mark the web service healthy (`docker compose ps`). A free uptime monitor (for example
UptimeRobot) can call `https://your-address/healthz` and email you when it stops answering. If the
site runs under a real domain, put `localhost` in `ALLOWED_HOSTS` too so Docker's own check works.

## 4. Load check

On a quiet system, with a Viewer or Property Manager test account (the script cannot enter
authenticator codes):

    LOADCHECK_PASSWORD='the-password' python scripts/loadcheck.py --user testviewer --people 10 --seconds 30

It reads five common pages as 10 people at once and prints how fast they answered. Aim: no errors
and the p95 column under 2 seconds. Point `--base-url` at the real address to test the real set-up.
Run it before going live and after any large change.

## 5. Going live checklist

- `DEBUG=false`, a long random `SECRET_KEY`, `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` set to the
  real address, `SITE_URL` set to the real address (tenant invitation links use it).
- HTTPS in front of the site (Caddy or Nginx), passing `X-Forwarded-Proto`.
- Change `POSTGRES_PASSWORD` (and the one inside `DATABASE_URL`) from the example.
- Run `docker compose exec web python manage.py check --deploy`. It should report no problems. The
  only note you may see, about HSTS preloading, is optional and can be ignored.
- Every Admin and Accountant has set up two-factor. Backups are copied off the computer.
- The docker-compose.yml in this project is the development set-up (code reloads on change). A
  production compose file is a separate step once the hosting is chosen.
