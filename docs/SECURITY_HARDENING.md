# LexImmigrate — Security hardening and launch checklist

Last reviewed: December 17, 2026. Applies to the staging droplet now and to
production before January 1, 2027.

This file has three parts:
1. What the code already does (so you know what not to undo).
2. Steps to run on the EXISTING staging server, in order.
3. The production launch checklist and the known gaps.

---------------------------------------------------------------------------
## Part 1 — What the application does now

| Area | Protection | Where |
|---|---|---|
| Client documents | Never served from a public folder. Every download goes through a login + "is this your case (or are you staff)?" check, then nginx sends the file from an `internal` location. Other people get a 404, not a 403, so they can't even learn a document exists. | `cases/files.py`, `/protected-media/` in nginx |
| Document names | Stored under a random name (`case_documents/<case>/<random>.pdf`), not the client's file name. | `cases/paths.py` |
| Upload checks | Size limit, extension AND the file's first bytes must really be PDF/PNG/JPG (a renamed `.exe` is refused). Stored content type comes from the bytes, not from the browser. | `portal/views.py`, `cases/files.py` |
| Downloads | `Cache-Control: private, no-store`, `nosniff`, and a sandbox CSP so a booby-trapped PDF or image can't run scripts on our domain. | `cases/files.py` |
| Login | 5 wrong passwords per email or 20 per IP in 15 minutes → locked for 15 minutes. Same message whether or not the email exists. Staff admin login uses the same form. | `accounts/forms.py` |
| Password reset | At most 3 emails per address and 10 per IP an hour; page always says "check your email". | `accounts/forms.py` |
| Spam limits | Sign-up 10/IP/hour, eligibility leads 15/IP/hour, "help me choose" 10/IP/hour. | `accounts/views.py`, `quiz/views.py`, `checkout/views.py` |
| Admin | Lives at a secret address set by `ADMIN_URL` in `.env`. | `config/urls.py` |
| Sessions | Signed out after 4 hours idle; cookies are HttpOnly, SameSite=Lax, Secure on the server. | `config/settings.py` |
| Headers | Content-Security-Policy (only our own scripts + Acuity, fonts from Google, forms only to us and Stripe, no framing), Permissions-Policy (no camera/mic/location/payment APIs), Referrer-Policy, COOP, HSTS. Signed-in pages are never cached. | `config/security.py` |
| Payments | Amount is set by our database, never the browser. Webhook refuses to run without its signing secret, checks Stripe's signature, locks the payment row (so a repeated event can't create two cases) and checks the amount paid matches. | `checkout/views.py` |
| Errors | Server errors are logged and emailed to `ERROR_EMAIL`. Production refuses to start with a weak `SECRET_KEY`. | `config/settings.py` |
| Test-data reset | `clear_test_data` only runs when `ALLOW_TEST_DATA_RESET=True`. Never set that on production. | management command |

Tests cover all of the above (`python manage.py test`). If you change one of
these areas and a test fails, the test is probably right.

---------------------------------------------------------------------------
## Part 2 — Harden the existing staging server (about 45 minutes)

Do these in order. Keep your current SSH window open the whole time and test
every SSH change from a SECOND terminal, so a mistake can't lock you out.
(If it ever does: DigitalOcean → droplet → Access → Recovery Console.)

### Step 0 — Deploy the new code first
On your Mac: run the tests, commit, push. On the server, as `deploy`:
```
cd ~/Leximmigrate && git pull && source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createcachetable
```
Then add to `.env` (`nano .env`):
```
ADMIN_URL=office-<something random>/      # e.g. office-k7q2m/ — write it down
PROTECTED_MEDIA_X_ACCEL=True
ERROR_EMAIL=<your address>
SITE_URL=https://staging.leximmigrate.com
```
and delete the old `POSTMARK_SERVER_TOKEN` line. Then `chmod 600 .env`.
Don't restart yet: nginx needs Step 4 first, or documents will 404.

### Step 1 — Your own admin account (as root)
Stop logging in as root. Make a personal admin user with sudo:
```
adduser nifemi                      # pick a strong password; sudo will ask for it
usermod -aG sudo nifemi
mkdir -p /home/nifemi/.ssh && cp /root/.ssh/authorized_keys /home/nifemi/.ssh/
chown -R nifemi:nifemi /home/nifemi/.ssh && chmod 700 /home/nifemi/.ssh
```
Second terminal: `ssh nifemi@DROPLET_IP` then `sudo whoami` → must print `root`.
Only continue once that works.

### Step 2 — SSH: keys only, no root (as root)
```
cat > /etc/ssh/sshd_config.d/99-hardening.conf <<'CONF'
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
MaxAuthTries 3
X11Forwarding no
CONF
sshd -t && systemctl restart ssh
```
Second terminal: `ssh nifemi@DROPLET_IP` must still work; `ssh root@DROPLET_IP`
must now be refused. From now on use `nifemi` + `sudo` instead of root.

Take `deploy` out of the sudo group; it may only restart the app:
```
sudo gpasswd -d deploy sudo
echo 'deploy ALL=(root) NOPASSWD: /usr/bin/systemctl restart leximmigrate' | sudo tee /etc/sudoers.d/deploy
sudo chmod 440 /etc/sudoers.d/deploy && sudo visudo -c
```
Update `deploy.sh` so the restart line reads `sudo /usr/bin/systemctl restart leximmigrate`
and add `python manage.py createcachetable` after the migrate line
(see Phase 6 of DEPLOY_STAGING.md).

### Step 3 — Only Cloudflare may reach the website (firewall + real IPs)
Without this, anyone who finds the droplet's IP can skip Cloudflare, and the
rate limits see Cloudflare's address instead of the visitor's.
```
sudo nano /usr/local/sbin/cloudflare-sync
```
```
#!/bin/bash
# Lets only Cloudflare reach ports 80/443 and tells nginx the real visitor IP.
set -e
V4=$(curl -fsS https://www.cloudflare.com/ips-v4)
V6=$(curl -fsS https://www.cloudflare.com/ips-v6)
OUT=/etc/nginx/cloudflare-realip.conf
echo "# Cloudflare ranges, updated $(date -I)" > $OUT
for ip in $V4 $V6; do
  echo "set_real_ip_from $ip;" >> $OUT
  ufw allow proto tcp from $ip to any port 80,443 comment cloudflare >/dev/null
done
nginx -t && systemctl reload nginx
```
```
sudo chmod 700 /usr/local/sbin/cloudflare-sync
sudo ufw delete allow 'Nginx Full'
sudo ufw default deny incoming
sudo /usr/local/sbin/cloudflare-sync
sudo ufw status numbered        # OpenSSH + many "cloudflare" lines, nothing else
```
Re-run it every few months (Cloudflare rarely changes ranges). Even better,
also turn on Cloudflare → SSL/TLS → Origin Server → **Authenticated Origin
Pulls** and add to nginx: `ssl_client_certificate /etc/ssl/cloudflare/origin-pull-ca.pem; ssl_verify_client on;`
(the CA file is linked from that Cloudflare page).

### Step 4 — nginx
Replace the site file with the version in DEPLOY_STAGING.md Phase 4. The
important changes: the public `/media/` block is GONE, there is a new
`/protected-media/` block marked `internal`, `server_tokens off`, the
Cloudflare real-IP include, and the dotfile block. Then:
```
sudo chgrp -R www-data /home/deploy/Leximmigrate/media /home/deploy/Leximmigrate/staticfiles
sudo chmod 750 /home/deploy/Leximmigrate/media
sudo chmod 711 /home/deploy
sudo nginx -t && sudo systemctl reload nginx
sudo systemctl restart leximmigrate
```
Check: open a document from the portal → it opens. Copy that file's old
`/media/...` address into a private window → 404. Visit `/admin/` → 404; your
`ADMIN_URL` → the admin login.

### Step 5 — Automatic security updates and ban brute-force SSH
```
sudo apt install -y unattended-upgrades fail2ban
sudo dpkg-reconfigure -plow unattended-upgrades      # answer Yes
sudo systemctl enable --now fail2ban                  # sshd jail is on by default
sudo fail2ban-client status sshd
```

### Step 6 — Rotate keys that were ever exposed
The Acuity API key and the Anthropic (Claude) API key were shared outside
the server during development. Treat them as burned:
1. Acuity → Integrations → API → generate a new key. Anthropic Console →
   API Keys → create a new key, then delete the old one.
2. Put the new values only in the server `.env` (and your Mac's `.env`).
   Never paste them into chat, email, GitHub or a screenshot.
3. `sudo systemctl restart leximmigrate`.
Also: Stripe on staging must use **test** keys only. In the Anthropic
Console set a monthly spend limit so a bug can't run up a bill.

### Step 7 — Backups (nothing is backed up today)
a) DigitalOcean → droplet → Backups → enable (whole-server snapshots).
b) A nightly database + documents copy you control:
```
sudo -u deploy mkdir -p /home/deploy/backups && sudo chmod 700 /home/deploy/backups
sudo -u deploy nano /home/deploy/backup.sh
```
```
#!/bin/bash
# Nightly: database dump + documents, kept 14 days.
set -e
cd /home/deploy
STAMP=$(date +%F)
DB=$(grep '^DATABASE_URL=' Leximmigrate/.env | cut -d= -f2- | awk '{print $1}')
pg_dump "$DB" | gzip > backups/db-$STAMP.sql.gz
tar -czf backups/media-$STAMP.tar.gz -C Leximmigrate media
find backups -type f -mtime +14 -delete
```
```
sudo -u deploy chmod 700 /home/deploy/backup.sh
sudo -u deploy crontab -e      # add:  30 3 * * * /home/deploy/backup.sh
```
Before production also copy these OFF the droplet (e.g. a DigitalOcean
Spaces bucket with `rclone`, encrypted) — a backup on the same server
doesn't survive losing the server. **Test a restore once** onto your Mac:
`gunzip -c db-DATE.sql.gz | psql leximmigrate_restore_test`.

### Step 8 — Optional but strongly recommended: lock the admin with Cloudflare Access
Until the app has two-factor sign-in for staff, put the admin address behind
Cloudflare Zero Trust → Access → Applications → Self-hosted →
`staging.leximmigrate.com/office-.../*` → policy "emails: Yohana + you".
Cloudflare then emails a one-time code before anyone even sees the login
page. It costs nothing at our size.

### Step 9 — Verify
```
curl -sI https://staging.leximmigrate.com/ -u USER:PASS | grep -iE 'content-security|strict-transport|x-content-type|server:'
```
Should show CSP, HSTS, nosniff and `server: cloudflare` (no nginx version).
Then run https://securityheaders.com and https://www.ssllabs.com/ssltest/ against
the staging address (both should be A or better; the htpasswd wall may need
to be paused for a minute for these scanners).

---------------------------------------------------------------------------
## Part 3 — Production launch checklist (before Jan 1, 2027)

Server
- [ ] New droplet (or the same steps 1–9 applied) — never reuse staging's `.env`.
- [ ] Fresh `SECRET_KEY` (50+ random characters), fresh DB password.
- [ ] `DEBUG=False`, `ALLOWED_HOSTS=leximmigrate.com,www.leximmigrate.com`, matching `CSRF_TRUSTED_ORIGINS`, `SITE_URL`.
- [ ] `ALLOW_TEST_DATA_RESET` absent or False. Never run `clear_test_data`.
- [ ] Stripe **live** keys only here; live webhook endpoint + its own `whsec_` secret.
- [ ] `ADMIN_URL` different from staging; Cloudflare Access on it.
- [ ] No htpasswd wall (staging only).
- [ ] Backups on and a restore tested; off-site copy running.
- [ ] `python manage.py check --deploy` shows no warnings you haven't understood.

After a week of everything working
- [ ] Raise HSTS: `HSTS_SECONDS=31536000` in `.env`.

Accounts
- [ ] Every staff user has a unique strong password; no shared logins.
- [ ] Remove test/demo users and the Stripe test data from production.
- [ ] Only people who need the admin are `is_staff`; only you are `is_superuser`.

Ongoing (monthly, 15 minutes)
- [ ] `pip install pip-audit && pip-audit` on your Mac — upgrade anything flagged.
- [ ] Django security releases: watch https://www.djangoproject.com/weblog/ and update.
- [ ] Glance at `journalctl -u leximmigrate --since "1 week ago" | grep -i error` and `sudo fail2ban-client status sshd`.

---------------------------------------------------------------------------
## Known gaps (honest list — decide which to close before or after launch)

1. **No two-factor sign-in for staff.** Biggest remaining risk: a stolen staff
   password exposes every client. Short-term fix: Cloudflare Access (Step 8).
   Code fix later: `django-otp` or passkeys for staff accounts.
2. **No virus scanning of uploads.** We verify file types and serve them so
   they can't run in the browser, but a malicious PDF could still target the
   PDF reader on a staff computer. Keep staff machines updated; ClamAV can be
   added later.
3. **No audit log** of who viewed or changed which case. Lawyers may be asked
   this. Can be added (a small model written by `document_file` and staff views).
4. **Sign-up reveals whether an email is registered** ("an account with this
   email already exists"). Common trade-off for usability; low risk here.
5. **Client case details are sent to Anthropic** when the assistant answers.
   The assistant only gets background, not documents. The privacy policy
   discloses it; Ms. Yohana should confirm she's comfortable, and the
   Anthropic account should be on commercial terms (check Anthropic's current
   data-retention terms).
6. **Encryption at rest:** documents are not separately encrypted on the
   droplet's disk; protection relies on the server being locked down and on
   the hosting provider. Confirm DigitalOcean's current at-rest encryption
   for droplet disks, and revisit if the firm's malpractice insurer asks.
