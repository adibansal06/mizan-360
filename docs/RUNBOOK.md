# Runbook: the public server

Mizan runs at **https://mizan.abansal.dev**, on one AWS EC2 t4g.small (ARM, 2 GB) in Mumbai, `ap-south-1` (ADR-029), with Docker Compose. Caddy gets the HTTPS certificate and is the only service reachable from outside.

> **First deployed on 25 Dec 2026**, from `3f3bf00`. Checked on the server by the owner: the ARM build, `/readyz` (also after a reboot), login from a phone, the login limit, and restoring a backup into a separate database. The first scheduled nightly backup ran at 20:30 UTC that day (02:00 IST on 26 Dec) and saved a 22K dump.
> **Not confirmed on the server yet:** the first snapshot, updating, rollback, changing a password, swapping in a restored database, and restoring on a new server. `docker/smoke-test-prod.sh` tests the restore and the swap, but not on AWS.

## Connect
There is no SSH: no key pair, and port 22 is closed. In the AWS console, open EC2 → the instance → **Connect** → **Session Manager**. Then become root and go to the repo folder:
```
sudo -i
cd /opt/mizan
```
Run every command in this file that way, as root in `/opt/mizan`, unless it says otherwise.

## Rules
- **Secrets** stay in two places: `.env` on the server, and the owner's password manager. Never in git, chat, tickets or screenshots.
- **Never put HTTP basic auth in front of the site**, in Caddy or anywhere else. Browsers would then send an `Authorization` header, which means "client app" to Mizan, so every console request would be a 401.
- **After any change to a database role** (password, rights, membership), restart the app: `docker compose restart api worker`. The role is checked only when a connection opens, so old connections would carry on unchecked.
- **The database keeps its first passwords.** They are set once, when its volume is created. Changing them in `.env` later isn't enough, and locks the app out: see [Change a password](#change-a-password).
- **Never run `docker compose down -v`.** `-v` deletes the database and the certificates.

## First deploy

### 1. AWS and DNS
1. Create an instance role for EC2 with the AWS policy `AmazonSSMManagedInstanceCore`. Session Manager needs it.
2. Launch a t4g.small in `ap-south-1`: Ubuntu Server 24.04 LTS, **64-bit (Arm)**, 20 GB encrypted gp3 disk, **no key pair**, that instance role, and termination protection on.
3. Security group, inbound: TCP 80 and 443 from anywhere. Nothing else, and not port 22.
4. Give it an Elastic IP.
5. In Cloudflare, add an `A` record for the hostname with that IP, set to **DNS only**. Keep the proxy off: every visitor would seem to come from Cloudflare's addresses, and the login limit would block strangers together. Don't add an `AAAA` record. Wait until `nslookup <hostname>` shows the IP, or Caddy can't get a certificate.
6. In EC2 → Lifecycle Manager, create a **default policy for EBS snapshots**: every day, kept 7 days. It is what takes the nightly backups off the server.

Never write the IP address or any AWS account detail in this repository: it is public.

The internal network uses `172.30.0.0/24`. The default VPC (`172.31.0.0/16`) doesn't overlap with it; if you use another VPC, check.

### 2. The server
[Connect](#connect) with Session Manager and run `sudo -i`; `/opt/mizan` doesn't exist yet. Install Docker Engine with the Compose plugin from [Docker's own Ubuntu repository](https://docs.docker.com/engine/install/ubuntu/). `docker compose version` must say 2.24.4 or later. Then:
```
fallocate -l 2G /swapfile && chmod 600 /swapfile
mkswap /swapfile && swapon /swapfile
echo '/swapfile none swap sw 0 0' >>/etc/fstab
install -d -m 700 /var/backups/mizan
git clone https://github.com/adibansal06/mizan-360.git /opt/mizan
cd /opt/mizan
```
The swap is there because the image is built on the server, and 2 GB may be too little for that.

### 3. Settings
Create `.env` with only these lines, not a copy of `.env.example`. Generate `SECRET_KEY` and both database passwords with `openssl rand -hex 32`, a different one each time. Use hex because the passwords go inside a URL, where symbols would break it.
```
COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml
SITE_ADDRESS=<hostname only, without https://>
SECRET_KEY=<generated>
OWNER_DB_PASSWORD=<generated>
APP_DB_PASSWORD=<generated>
DEMO_PASSWORD=<at least 12 characters>
```
Then run `chmod 600 .env` in `/opt/mizan`, and save the values in the password manager.

Optional, for reading documents with AI. Only the worker gets these:
```
LLM_PROVIDER=<anthropic or gemini>
LLM_MODEL=<a model of that provider, see .env.example>
ANTHROPIC_API_KEY=<key with a spending limit set in Anthropic's console>
GEMINI_API_KEY=<only for gemini>
LLM_DAILY_BUDGET_USD=2.00
LLM_PER_DOCUMENT_BUDGET_USD=0.10
ASK_DAILY_CALLS=150
```
- `ASK_DAILY_CALLS`: the most calls to the AI for Ask Mizan, per client and Indian calendar day. After that the page says that today's questions are used up, and documents are still read.
- Without a key or a model, the site still works, and each document says "AI reading isn't set up yet". After adding them, press **Retry** on those documents.
- The daily budget is per client and Indian calendar day. At 0, no call is made. The limit in Anthropic's console is what covers all clients together.
- On Gemini's free tier nothing is paid, and the budgets count what the paid tier would cost. Google may use what is sent, so upload made-up documents only.
- After changing any of them, run `docker compose up -d --wait worker`.
- Never set `MIZAN_FAULT` here. The app refuses to start with it on the public site.

`COMPOSE_FILE` makes every plain `docker compose` command on the server use both files. Don't set it on your own computer.

### 4. Start and check
```
docker compose up -d --build --wait caddy worker
docker compose run --rm seed
curl -fsS https://<hostname>/readyz
docker compose ps
```
- `/readyz` says `"status":"ready"`, with `database`, `database_role` and `migrations` all `ok`.
- `docker compose ps` shows published ports (`0.0.0.0:…`) for `caddy` only.
- Log in from a phone on mobile data.
- Reboot once (`reboot`). The site must come back by itself. Then check the memory with `free -m`: on 25 Dec 2026 it showed 1196 MB available of 1834 MB, with 2047 MB of swap, unused.

### 5. Nightly backup
Run `bash docker/backup/backup.sh` once by hand. Then create `/etc/cron.d/mizan-backup` with this line (20:30 UTC is 02:00 in India):
```
30 20 * * * root bash /opt/mizan/docker/backup/backup.sh >> /var/log/mizan-backup.log 2>&1
```
The next day, check the log and that there is a new file in `/var/backups/mizan`. Within two days, check that a first snapshot exists in EC2 → Snapshots.

## Update
Back up first, and note the version you are leaving:
```
bash docker/backup/backup.sh
git rev-parse --short HEAD
git pull --ff-only
docker compose up -d --build --wait caddy worker
curl -fsS https://<hostname>/readyz
```
Migrations run before the new api starts. The site is down for a short time while the containers are replaced. If `docker/caddy/Caddyfile` changed, also run `docker compose restart caddy`.

**When a version adds a job type, start the new worker before the new api.** The old worker fails jobs that it doesn't know, for good. The Day 3 version adds two (`ingest` and `reconcile`), so for that update replace the `up` line above with these two:
```
docker compose up -d --build --wait worker
docker compose up -d --wait caddy
```
The first also runs the migrations. Until the second has finished, the old api runs on the new database, so run them directly after each other. This order hasn't been tried on the server yet.

**For the Day 4 version (vendors), stop the worker first:** `docker compose stop worker`, then the `up` line above. The migration queues every document that was already read, to find its vendor. An old worker would use up those jobs without linking anything.

**For the version that reads scans (Day 4), stop the worker first,** also for its migration 0011: an old worker can't save pages on the new database. Scans that failed before can then be read with **Retry**.

**For the Day 5 version (all checks, migration 0012), stop the worker first.** When the new worker starts, it checks every undecided invoice once with the new rules. An invoice may then be `MATCHED` for the first time; that means ready to clear, not approved.

**For the version with clear and approve (Day 5, migrations 0013 and 0014), stop the worker first.** Then run the seed once more: it adds `manager2`, the second Finance Manager, with the present `DEMO_PASSWORD`, and leaves the other users as they are. When the new worker starts, it checks every undecided invoice once with engine version 4.
```
docker compose stop worker
docker compose up -d --build --wait caddy worker
docker compose run --rm seed
```

**Memory for scans, on the live server (29 Dec):** the worker used at most 331 MB while it read a photo and a scan; its container has 700 MB. **The time per page isn't measured there yet.** On a normal computer, one try of OCR took 1 to 2 seconds, and about 3 in the Linux image. A page that is unclear is tried four ways (30 Dec), so it takes about four times as long, still 30 seconds at most in all (`OCR_SECONDS` in `mizan/pdf.py`). In the Linux image, a 50 megapixel photo without a note to turn it needed 464 MB for all four, of the 512 MB that the process may use. If the first try takes too long, the document fails with "Reading this scan took too long", and Retry reads on from that page. If the time ends during the turns, the page counts as unreadable.

**For the version that turns pages (migration 0020), stop the worker first:** `docker compose stop worker`, then the `up` line above. The migration queues every document that was refused as unreadable, because uploading the same file again only finds the refused one. An old worker would refuse them again. The AI is asked only for those that can be read now. This update hasn't been tried on the server yet.

Old images fill the disk: check with `df -h`, and clean up with `docker image prune`.

**For the version with Google Sheets (Day 6, migrations 0015 to 0017), start the new worker first**, because it adds a job type (`sheets_writeback`): use the two lines above. It works without any Google setting; to use the tracker, see "Google" below.

**The version with the investigation (Day 7, migration 0019) adds the job type `investigate`, so the same holds for it: the new worker first.** This update hasn't been tried on the server yet.

**For the version with the policy search (Day 7, migration 0018), start the new worker first**, because it adds a job type (`embed_policy`): use the two lines above. The api now gets `GEMINI_API_KEY` too. This update hasn't been tried on the server yet. Then load the policies, see below.

**The version with the vendor email (Day 7, migration 0021) adds the job types `email_draft` and `email_send`, so the new worker first here too.** This update hasn't been tried on the server yet.

## Policies
The search finds nothing until the documents are loaded. On a computer, from `backend/`, with the migrations done, the demo users created and the worker running:
```
uv run python -m mizan.policies
```
It loads the five documents of `eval/datasets/policies/` for the first demo client. `--client "NAME"` chooses another one, and `--folder PATH` another folder with a `manifest.json`. Running it again changes nothing. If a file doesn't match its SHA-256, nothing is loaded.

On the server the documents aren't in the image, so give the folder to the container:
```
docker compose run --rm -v "$PWD/eval/datasets/policies:/policies:ro" worker python -m mizan.policies --folder /policies
```
The worker then makes the embeddings, normally within seconds. Until then, and whenever Google can't be reached, the page says "Keyword search only". After a failure the worker tries again every 15 minutes. If the key was missing, set `GEMINI_API_KEY` and start the worker and the api again.

To show the fallback on a computer, start the api with `MIZAN_FAULT=embedding:500` and ask a question that wasn't asked before.

## Google
Mizan works without this. The Integrations page then says that Google isn't set up, and names the missing settings.

**Once, in the Google Cloud project** (console.cloud.google.com):
1. **APIs & Services → Library:** enable the **Google Sheets API**, the **Google Picker API** and the **Gmail API** (for the vendor email).
2. **Google Auth Platform → Audience:** external, publishing status **Testing**, and add the Google account that you will connect as a **test user**.
3. **Google Auth Platform → Data access:** add `openid`, `.../auth/userinfo.email`, `.../auth/drive.file` and `.../auth/gmail.send`, nothing more.
4. **Google Auth Platform → Clients:** a client of type **Web application**. The authorised redirect URI must be exactly `GOOGLE_OAUTH_REDIRECT_URI`.
5. **APIs & Services → Credentials:** an API key. Restrict it to the Google Picker API, and to the websites `http://localhost:8000/*` (or the public address) and `https://docs.google.com/*`.

**Settings in `.env`** (never in the repository):

| Setting | Value |
|---|---|
| `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET` | From step 4 |
| `GOOGLE_OAUTH_REDIRECT_URI` | `http://localhost:8000/api/v1/integrations/google/callback`, or `https://<hostname>/api/v1/integrations/google/callback` |
| `GOOGLE_PICKER_API_KEY` | From step 5 |
| `GOOGLE_PROJECT_NUMBER` | The number on the project's dashboard: digits only, not the project ID |
| `GOOGLE_TEST_MODE` | `true` while the project is in Testing mode (step 2). Without it, Mizan shows no end date and gives no warning before the permission ends |
| `TOKEN_ENCRYPTION_KEY` | Make one: `uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` in `backend/` |

Then start the api **and** the worker again: `docker compose up -d --wait api worker`. Open Mizan at the same host as in the redirect URI: with `127.0.0.1` instead of `localhost` the login isn't found when Google sends you back.

**Connect again after 7 days.** In Testing mode Google ends every permission after 7 days. With `GOOGLE_TEST_MODE=true` the Integrations page warns from day 5, and the Health page always shows the day. Decisions are still saved; their state is "Sync pending".
1. Log in as the admin, open **Integrations**, and press **Reconnect**. Leave every box ticked.
2. The tracker stays chosen. Press **Send the missing decisions**.

**If `TOKEN_ENCRYPTION_KEY` changes or is lost,** the stored permission can't be read any more: connect again. Keep the key in the password manager. A database backup without it gives nobody access to Google.

**Many decisions at once:** Google allows 60 reads and 60 writes a minute for one account, and Mizan needs two reads and one write for each decision. If some end as failed, wait a minute and press the button again.

## Vendor email
Mizan sends from the Google account that is connected on the Integrations page, and only after a person has confirmed the email. It can send, but can't read that mailbox.

| Setting in `.env` | Value |
|---|---|
| `EMAIL_ALLOWED_RECIPIENTS` | The only addresses that an email may go to: exact ones, separated by commas. Empty: nothing can be sent |

It replaces `EMAIL_RECIPIENT_ALLOWLIST`, which was never used. After a change, start the api **and** the worker again: `docker compose up -d --wait api worker`.

**Try it once, with your own second inbox:**
1. Google Cloud, **APIs & Services → Library:** enable the **Gmail API**.
2. In `.env`: `EMAIL_ALLOWED_RECIPIENTS=` and an inbox of your own. Not a supplier's address. Start the api and the worker again.
3. As the admin, **Integrations:** Google must be "Connected". If not, connect it and leave every box ticked.
4. As the Finance Manager, open the result of an invoice with a difference, such as D04. On the card **Vendor**, confirm the vendor, then add the same inbox under **Email addresses**. Wait for the new result.
5. On the card **Vendor email**: **Draft an email**, read it, **Check the email**, read the exact email and the address, and press **Send now**.
6. It must say "Sent to …". Look into the inbox, and for the reference (`MZ-…`) in the Sent folder of the connected account.
7. Afterwards, empty the setting again if nothing more may go out.

**"We don't know whether this email was sent":** look for the reference in the Sent folder of the connected account, then press **It was sent** or **It wasn't sent**. Mizan never sends it again by itself. With "The Gmail API is switched off", do step 1, wait a few minutes, press **It wasn't sent**, and then **Send again**.

## Backup
`docker/backup/backup.sh` writes `/var/backups/mizan/mizan-<UTC time>.dump` and deletes dumps older than 7 days. `BACKUP_DIR` changes the folder. If a dump fails, the script exits with an error, and nothing is saved or deleted.

- Nobody is alerted when a backup fails. Check `ls -lh /var/backups/mizan` and `/var/log/mizan-backup.log` every week, and that new snapshots appear in EC2 → Snapshots.
- A dump holds all client data and the password hashes. Treat it like a secret.
- Until the next disk snapshot, a dump exists only on the server.
- Dumps don't contain `.env` or the database roles.

## Restore

### On the same server
This restores into a new, empty database, then swaps the names. The current data is kept until you delete it.
```
docker compose stop api worker
docker compose exec -T db createdb -U mizan mizan_restore
docker compose exec -T db pg_restore -U mizan -d mizan_restore --single-transaction </var/backups/mizan/<file>.dump
```
If `pg_restore` printed no error, compare a count with what you expect:
```
docker compose exec -T db psql -U mizan -d mizan_restore -c 'SELECT count(*), max(occurred_at) FROM audit_events'
```
Then swap and start:
```
docker compose exec -T db psql -U mizan -d postgres -c 'ALTER DATABASE mizan RENAME TO mizan_before_restore'
docker compose exec -T db psql -U mizan -d postgres -c 'ALTER DATABASE mizan_restore RENAME TO mizan'
docker compose up -d --wait caddy worker
curl -fsS https://<hostname>/readyz
```
Once you are sure, delete the old data: `docker compose exec -T db dropdb -U mizan mizan_before_restore`.

### On a new server
Not tried on AWS yet. There is no SSH to copy files with, so the dump comes from a disk snapshot.
1. Follow steps 1–3 of [First deploy](#first-deploy), but move the existing Elastic IP to the new server, so DNS stays the same. Take `SECRET_KEY` from the password manager. The database passwords may be new.
2. In EC2 → Snapshots, create a volume from the latest snapshot, in the new server's availability zone, and attach it to the running server. Find its largest partition with `lsblk` (not the disk mounted at `/`, which is the server's own). **Don't reboot while the old disk is attached:** the server could start from the wrong disk. Then:
```
mount -o ro /dev/<partition> /mnt
ls -lh /mnt/var/backups/mizan
docker compose up -d --wait db
docker compose exec -T db pg_restore -U mizan -d mizan --single-transaction </mnt/var/backups/mizan/<file>.dump
docker compose up -d --build --wait caddy worker
umount /mnt
```
3. Detach and delete that volume. Then set up the nightly backup (step 5).

Don't start anything but `db` before the restore: the migrations would create the tables first.

## Rollback
First find out whether the update changed the database:
```
git diff --name-only <old version> HEAD -- backend/src/mizan/migrations/versions
```
- **Nothing listed:** run `git switch --detach <old version>`, then `docker compose up -d --build --wait caddy worker`.
- **Files listed:** the old code can't run on the new database. Fixing the problem in a new version is usually better, because it loses no data. Otherwise, restore the backup taken just before the update, and switch the code before the final `up`. **Everything saved since that backup is lost.**

Before the next update, run `git switch main`.

## Change a password
Change it in the database first. This asks for the new password (`openssl rand -hex 32`) without showing it:
```
docker compose exec db psql -U mizan -d mizan -c '\password mizan_app'
```
Then put the same value in `.env` (`APP_DB_PASSWORD`) and in the password manager, and run:
```
docker compose up -d --wait caddy worker
docker compose restart api worker
```
For the owner, use `\password mizan` and `OWNER_DB_PASSWORD`. Changing `SECRET_KEY` logs everyone out.

`DEMO_PASSWORD` is used only when the seed creates the users. Changing it later doesn't change existing users.

**A person's own password** is changed under Settings, "Your account". On the public site this is off (`ALLOW_PASSWORD_CHANGE` is false in `docker-compose.prod.yml`), because its accounts are shared. A forgotten password and new users aren't built: there is no reset by email and no page to add a user.

## Logs
```
docker compose ps
docker compose logs --tail 100 api worker
docker compose logs --since 1h -f caddy
```
- Every server error on screen shows a request ID: `docker compose logs api | grep <request ID>`.
- `db`, `api`, `worker` and `caddy` each keep at most 50 MB. Recreating a container (every update) deletes its logs.
- The app masks personal data in its logs. Postgres and Caddy don't, so read those before sharing them.

| Problem | Look at |
|---|---|
| The browser warns about the certificate | `docker compose logs caddy`; DNS; ports 80 and 443 in the security group; the Cloudflare record must be DNS only |
| Session Manager can't connect | The instance is running and still has its role with `AmazonSSMManagedInstanceCore` |
| 502 from Caddy | `docker compose ps`, then the api's logs |
| `/readyz` says `database: failed` | `docker compose logs db`; `df -h`; a password changed only in `.env` |
| `/readyz` says `database_role: failed` | The app isn't using `mizan_app`, or the role has too many rights. Don't work around it |
| Everyone gets "Too many failed logins" | The api sees one address for all visitors: check that the Cloudflare proxy is off, and `FORWARDED_ALLOW_IPS` in `docker-compose.prod.yml` |

## Shutdown
- **Pause:** `docker compose stop`, and later `docker compose up -d --wait caddy worker`. Containers stopped this way stay stopped after a reboot.
- **Save money:** also stop the instance in AWS. The disk, snapshots and Elastic IP are still charged.
- **For good:**
  1. Run a last backup, then create a snapshot of the disk by hand. It is the copy you keep; snapshots made by hand aren't deleted after 7 days.
  2. Turn off termination protection, then terminate the instance.
  3. Release the Elastic IP. Check that the disk is gone, and delete it if not.
  4. Delete the Lifecycle Manager policy and the snapshots you don't need.
  5. Remove the `A` record in Cloudflare.
