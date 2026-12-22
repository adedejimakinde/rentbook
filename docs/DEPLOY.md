# Deploying to the VPS

A step-by-step guide for putting the site on the Hostinger VPS (KVM 1, Ubuntu 24.04) and
looking after it afterwards. Every command is meant to be copied and pasted.

- Commands in **PowerShell** blocks run on your Windows computer.
- Commands in **bash** blocks run on the server, after you have logged in with `ssh`.
- Replace `YOUR_SERVER_IP` with the server's IP address (Hostinger panel → VPS → Overview)
  and `yourdomain.com` with the real domain.

What runs on the server: Docker Compose starts six containers from
`docker-compose.prod.yml`: `web` (Django with gunicorn), `worker` (Celery: emails, texts,
PDFs), `beat` (Celery Beat: reminders and other scheduled jobs), `db` (Postgres 16),
`redis` and `caddy` (HTTPS, static and media files). The code lives in `/opt/rentbook`
and backups in `/opt/rentbook-backups`.

## Contents

1. [Log in from Windows](#1-log-in-from-windows)
2. [Check your SSH key on the server](#2-check-your-ssh-key-on-the-server)
3. [Give the server read access to GitHub](#3-give-the-server-read-access-to-github)
4. [Get the code](#4-get-the-code)
5. [Harden the server](#5-harden-the-server)
6. [Install Docker](#6-install-docker)
7. [Create the .env file](#7-create-the-env-file)
8. [First deploy (IP-only test mode)](#8-first-deploy-ip-only-test-mode)
9. [Switch to the domain with HTTPS](#9-switch-to-the-domain-with-https)
10. [Turn on nightly backups](#10-turn-on-nightly-backups)
11. [Everyday tasks](#11-everyday-tasks): update, logs, restart, status
12. [Restore a backup](#12-restore-a-backup)
13. [Troubleshooting](#13-troubleshooting)

---

## 1. Log in from Windows

Windows 10 and 11 include `ssh`. Open **PowerShell** (Start → type "PowerShell" → Enter).

If you do not have an SSH key on this computer yet, make one (press Enter at each question;
a passphrase is recommended):

```powershell
ssh-keygen -t ed25519 -C "atglace-vps"
```

Log in:

```powershell
ssh adedeji@YOUR_SERVER_IP
```

**You should see** a welcome message from Ubuntu and a prompt like
`adedeji@srv123456:~$`. The first time, it asks
`Are you sure you want to continue connecting (yes/no)?`: type `yes`.

To type less later, save a shortcut. In PowerShell:

```powershell
notepad $env:USERPROFILE\.ssh\config
```

Add these lines, save and close Notepad (if Notepad adds `.txt` to the name, rename the
file to just `config`):

```
Host atglace
    HostName YOUR_SERVER_IP
    User adedeji
```

From then on, `ssh atglace` logs you in.

## 2. Check your SSH key on the server

Step 5 turns off password login, so your key must already work. On the server:

```bash
cat ~/.ssh/authorized_keys
```

**You should see** at least one line starting with `ssh-ed25519` or `ssh-rsa`.

If it is empty or missing, add your Windows key. Log out (`exit`), then in PowerShell:

```powershell
type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh adedeji@YOUR_SERVER_IP "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys"
```

Then `ssh adedeji@YOUR_SERVER_IP` should log you in without asking for the server password
(it may ask for your key's passphrase).

## 3. Give the server read access to GitHub

The repository is private, so the server gets its own read-only key (a "deploy key"). On the
server:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/github_deploy -N "" -C "rentbook-vps"
```

```bash
printf 'Host github.com\n    IdentityFile ~/.ssh/github_deploy\n    IdentitiesOnly yes\n' >> ~/.ssh/config && chmod 600 ~/.ssh/config
```

```bash
cat ~/.ssh/github_deploy.pub
```

Copy the whole line it prints. On GitHub open the repository → **Settings** →
**Deploy keys** → **Add deploy key**. Title: `VPS`. Paste the key. Leave
**Allow write access** unticked. Click **Add key**.

Test it:

```bash
ssh -T git@github.com
```

**You should see** (after typing `yes` the first time):
`Hi adedejimakinde/rentbook! You've successfully authenticated, but GitHub does not provide shell access.`

## 4. Get the code

```bash
sudo mkdir -p /opt/rentbook && sudo chown adedeji:adedeji /opt/rentbook
```

```bash
git clone git@github.com:adedejimakinde/rentbook.git /opt/rentbook
```

**You should see** `Cloning into '/opt/rentbook'...` and `Resolving deltas: 100%`.

## 5. Harden the server

```bash
sudo bash /opt/rentbook/scripts/server/01-harden.sh
```

This takes a few minutes (it installs all Ubuntu updates first). It:

- installs updates and turns on automatic security updates
- turns on the firewall with only ports 22 (SSH), 80 and 443 open
- installs fail2ban, which blocks an IP for an hour after 5 failed SSH logins
- turns off SSH password login and root login (only if step 2 found a key; otherwise it
  stops with a message and changes nothing in SSH)
- adds a 2 GB swap file and sets the time zone to America/Chicago

**You should see** at the end:

```
==> Done
Status: active
...
NAME      TYPE SIZE USED PRIO
/swapfile file   2G   0B   -2
Time zone: America/Chicago
SSH: password and root login are off. ...
```

**Before you close this window**, open a second PowerShell window and check that you can
still log in:

```powershell
ssh adedeji@YOUR_SERVER_IP
```

And that passwords are refused:

```powershell
ssh -o PubkeyAuthentication=no adedeji@YOUR_SERVER_IP
```

**You should see** `Permission denied (publickey).` If the first command fails, use the
still-open window to fix it (or the Hostinger browser terminal: panel → VPS → **Browser
terminal**).

If Hostinger's own firewall is on (panel → VPS → **Security** → **Firewall**), it must
also allow TCP 22, 80 and 443.

The script is safe to run again whenever you like.

## 6. Install Docker

```bash
sudo bash /opt/rentbook/scripts/server/02-install-docker.sh
```

**You should see** at the end something like `Docker version 29.x` and
`Docker Compose version v2.x` (or newer).

Log out and back in so you can use Docker without `sudo`:

```bash
exit
```

```powershell
ssh adedeji@YOUR_SERVER_IP
```

```bash
docker run --rm hello-world
```

**You should see** `Hello from Docker!`

Add a short `dc` command for the production stack (used in the rest of this guide):

```bash
echo "alias dc='docker compose -f /opt/rentbook/docker-compose.prod.yml'" >> ~/.bashrc && source ~/.bashrc
```

## 7. Create the .env file

All settings and secrets live in `/opt/rentbook/.env`. It is never in git.

```bash
cp /opt/rentbook/.env.production.example /opt/rentbook/.env && chmod 600 /opt/rentbook/.env
```

Generate the secrets you need. Run this twice and keep both lines it prints (the first for
`SECRET_KEY`, the second for `POSTGRES_PASSWORD`):

```bash
openssl rand -hex 32
```

Open the file:

```bash
nano /opt/rentbook/.env
```

Move with the arrow keys. Replace **every** `change-me` (the deploy script refuses to run
while any is left):

- `SECRET_KEY`: the first random value
- `ADMIN_URL`: a private staff address such as `office-7f3k2/` (not `admin/`)
- `POSTGRES_PASSWORD`: the second random value; put **the same value** in `DATABASE_URL`
  in place of `change-me`
- Stripe, Resend, Zelle, Cash App and bank details
- the domain lines: see step 8 for the IP-only test values first

Save with **Ctrl+O** then **Enter**; exit with **Ctrl+X**.

Keep a copy of the finished `.env` in your password manager. Without `SECRET_KEY` and the
database password, a backup cannot be brought back on a new server.

## 8. First deploy (IP-only test mode)

Before the domain points at the server you can test over plain HTTP on the IP address. In
`nano /opt/rentbook/.env` set:

```
DOMAIN=:80
ALLOWED_HOSTS=YOUR_SERVER_IP
CSRF_TRUSTED_ORIGINS=http://YOUR_SERVER_IP
SITE_URL=http://YOUR_SERVER_IP
SECURE_SSL_REDIRECT=False
SECURE_COOKIES=False
```

This mode is unencrypted: use it only to look around. Do not take real payments or use a
password you use anywhere else. Stripe needs HTTPS, so payments will not confirm in this
mode.

Deploy:

```bash
bash /opt/rentbook/scripts/server/03-deploy.sh
```

The first run takes about 5 to 10 minutes (it builds the image). **You should see** the
steps go by (`==> Getting the latest main`, `==> Checking .env`, `==> Building images`,
`==> Running database migrations`, `==> Collecting static files`, `==> Starting all
services`, `==> Health check`) and at the end:

```
{"status": "ok", "database": "up"}
Caddy answers on http://<server IP>/ (IP-only test mode).

==> Deployed
SERVICE   STATUS
beat      Up 5 seconds
caddy     Up 8 seconds
db        Up 40 seconds (healthy)
redis     Up 40 seconds (healthy)
web       Up 8 seconds
worker    Up 5 seconds
```

Open `http://YOUR_SERVER_IP` in your browser: the home page should load.

### Load the catalogue

Add the categories and items, then their photos, the founder's name and the Instagram link:

```bash
dc exec web python manage.py seed_catalogue
```

```bash
dc exec web python manage.py shell -c "from apps.bookings.services.demo import seed_photos, seed_site_settings; seed_site_settings(); print(seed_photos(), 'photos')"
```

**You should see** how many categories, items and variants were created, then the number of
photos imported. The photos take a minute or two. Items start with no price ("Call for price")
and no stock: set both in the staff area. Both commands are safe to run again; they add only
what is missing.

### Create your staff login

```bash
dc exec web python manage.py createsuperuser
```

Then sign in at `http://YOUR_SERVER_IP/office-7f3k2/` (your `ADMIN_URL`).

## 9. Switch to the domain with HTTPS

1. In **Cloudflare** → your domain → **DNS**, add two `A` records pointing to
   `YOUR_SERVER_IP`: name `@` and name `www`. Set both to **DNS only** (grey cloud) for now,
   so Caddy can get its certificate directly.
2. In Cloudflare → **SSL/TLS** → **Overview**, choose **Full (strict)**. Under **SSL/TLS**
   → **Edge Certificates**, leave **Always Use HTTPS** off: Caddy redirects to HTTPS itself,
   and certificate renewals need plain HTTP to reach the server.
3. Wait until the domain points at the server. In PowerShell:

   ```powershell
   Resolve-DnsName yourdomain.com
   ```

   **You should see** `YOUR_SERVER_IP` in the `IPAddress` column.
4. On the server, `nano /opt/rentbook/.env` and change the domain lines to:

   ```
   DOMAIN="yourdomain.com, www.yourdomain.com"
   ALLOWED_HOSTS=yourdomain.com,www.yourdomain.com
   CSRF_TRUSTED_ORIGINS=https://yourdomain.com,https://www.yourdomain.com
   SITE_URL=https://yourdomain.com
   SECURE_SSL_REDIRECT=True
   SECURE_COOKIES=True
   ```

5. Deploy again:

   ```bash
   bash /opt/rentbook/scripts/server/03-deploy.sh
   ```

   **You should see** `Caddy serves https://yourdomain.com/ with a valid certificate.`
   If it says the site is not answering yet, wait a minute and run `dc logs caddy`: look
   for `certificate obtained successfully`.
6. Open `https://yourdomain.com`: the padlock should show.
7. Back in Cloudflare DNS, switch both records to **Proxied** (orange cloud).
8. In Stripe → **Developers** → **Webhooks**, add the endpoint
   `https://yourdomain.com/payments/stripe/webhook/` and put its signing secret in
   `STRIPE_WEBHOOK_SECRET` in `.env`, then deploy again.

## 10. Turn on nightly backups

```bash
sudo bash /opt/rentbook/scripts/server/04-install-backups.sh
```

**You should see** the timer with its next run, around 03:30 tonight.

Run one now to check it works:

```bash
sudo systemctl start rentbook-backup.service && sudo ls -lh /opt/rentbook-backups
```

**You should see** a `db-<date>-<time>.dump` file and a `media-<date>-<time>.tar.gz` file.
Each night adds a pair; files older than 14 days are deleted.

See how the last backup went:

```bash
sudo journalctl -u rentbook-backup.service -n 30 --no-pager
```

### Offsite copy (optional)

Backups on the same server are lost if the server is. To also copy them to a storage bucket
(for example Cloudflare R2 or Backblaze B2):

```bash
sudo apt-get install -y rclone
```

```bash
sudo rclone config
```

Choose `n` (new remote), give it a name such as `offsite`, pick your provider and enter its
access keys. Then in `nano /opt/rentbook/.env` set, with your remote name and bucket:

```
BACKUP_RCLONE_REMOTE=offsite:atglace-backups/rentbook
```

Run a backup (`sudo systemctl start rentbook-backup.service`) and check the journal: it
should end with `==> Copying to offsite:...` and `==> Backup finished`. Offsite copies are
kept 30 days (`BACKUP_RCLONE_KEEP_DAYS`).

### Download a backup to Windows

On the server, make a copy you can read:

```bash
sudo cp /opt/rentbook-backups/db-20261221-033012.dump /tmp/ && sudo chown adedeji /tmp/db-20261221-033012.dump
```

In PowerShell (it saves to the current folder):

```powershell
scp adedeji@YOUR_SERVER_IP:/tmp/db-20261221-033012.dump .
```

Then delete the copy on the server: `rm /tmp/db-20261221-033012.dump`.

## 11. Everyday tasks

Log in first (`ssh adedeji@YOUR_SERVER_IP`).

### Update the site

After changes are merged into `main` on GitHub:

```bash
bash /opt/rentbook/scripts/server/03-deploy.sh
```

It pulls the latest `main`, rebuilds, migrates, restarts and checks health. The site is
unavailable for a few seconds while the containers restart. To go back to an earlier
version, revert the change on GitHub and deploy again.

### Check logs

```bash
dc logs --tail 100 web
```

```bash
dc logs --tail 100 worker
```

Follow live (press **Ctrl+C** to stop): `dc logs -f web`. Other services: `beat`, `caddy`,
`db`, `redis`. Logs are rotated automatically (3 files of 10 MB per container).

### Status and resources

```bash
dc ps
```

All six services should say `Up` (and `db` and `redis` `(healthy)`).

```bash
docker stats --no-stream && free -h && df -h /
```

Shows memory per container, total memory and swap, and free disk space.

### Restart

One service: `dc restart web` (or `worker`, `beat`, `caddy`). Everything: `dc restart`.

After changing `.env`, restart by redeploying (`bash /opt/rentbook/scripts/server/03-deploy.sh`)
so every container picks the change up.

Rebooting the server is safe; all containers start again by themselves:

```bash
sudo reboot
```

Ubuntu installs security updates every night. When one needs a reboot, the login message
says `*** System restart required ***`; reboot at a quiet time.

### Run a Django command

`dc exec web python manage.py` followed by the command. For example, to reset a staff
password:

```bash
dc exec web python manage.py changepassword USERNAME
```

## 12. Restore a backup

This **replaces** the live database (and, if given, the uploaded photos) with the backup.
The site is down for about a minute. A safety backup of the current data
(`db-pre-restore-...`) is taken first, so a restore can itself be undone.

Restore the most recent nightly backup:

```bash
sudo bash /opt/rentbook/scripts/server/restore.sh latest
```

Or a particular one (list them with `sudo ls -lh /opt/rentbook-backups`):

```bash
sudo bash /opt/rentbook/scripts/server/restore.sh /opt/rentbook-backups/db-20261221-033012.dump /opt/rentbook-backups/media-20261221-033012.tar.gz
```

Leave out the media file to restore only the database.

It asks you to type `RESTORE` to confirm. **You should see** at the end
`{"status": "ok", "database": "up"}` and `==> Restore finished`.

### Restore on a new server

Follow steps 1 to 7 on the new server, using **the same `.env`** as before (from your
password manager). Run step 8's deploy once, copy the backup files into
`/opt/rentbook-backups` (with `scp` and `sudo mv`), then run the restore command above.

## 13. Troubleshooting

| What you see | What to do |
|---|---|
| `ERROR: /opt/rentbook/.env does not exist.` | Do step 7. |
| `These .env lines still hold placeholder values` | Edit the listed lines in `.env`. |
| `Files in /opt/rentbook were changed on the server` | Run `cd /opt/rentbook && git checkout -- .`, then deploy again. Make changes on GitHub, not on the server. |
| `Permission denied (publickey)` on `git clone` or deploy | Step 3: check the deploy key is on GitHub and `ssh -T git@github.com` works. |
| `permission denied ... docker.sock` | Log out and back in after step 6 (the scripts fall back to `sudo` meanwhile). |
| Health check fails | `dc logs --tail 100 web`. Often a typo in `.env` (for example `DATABASE_URL` not matching `POSTGRES_PASSWORD`). |
| `Bad Request (400)` in the browser | The address you used is not in `ALLOWED_HOSTS`. |
| `CSRF verification failed` when signing in | `CSRF_TRUSTED_ORIGINS` must match the address exactly, with `http://` or `https://`. In IP-only mode also set `SECURE_COOKIES=False`. |
| The site keeps redirecting (too many redirects) | Cloudflare SSL/TLS must be **Full (strict)**, not Flexible. |
| No HTTPS certificate | The domain must point at the server, ports 80 and 443 must be open (UFW and the Hostinger firewall), and Cloudflare must be **DNS only** for the first certificate. See `dc logs caddy`. |
| Server slow, `free -h` shows swap nearly full | `docker stats --no-stream` shows which container uses memory; `dc restart` it. |
