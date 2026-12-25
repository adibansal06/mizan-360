# Runbook: the public server

One AWS EC2 t4g.small (ARM, 2 GB) in Mumbai, `ap-south-1` (ADR-029), running Docker Compose. Caddy gets the HTTPS certificate and is the only service reachable from outside.

> **Not deployed yet.** `docker/smoke-test-prod.sh` tests this setup, including backup and restore, on ordinary (amd64) computers. The steps on AWS and on ARM are untested until the first deploy. Correct this file as you go.

Run every command on the server, from the repo folder (`~/mizan-360`), unless it says otherwise.

## Rules
- **Secrets** stay in two places: `.env` on the server, and the owner's password manager. Never in git, chat, tickets or screenshots.
- **Never put HTTP basic auth in front of the site**, in Caddy or anywhere else. Browsers would then send an `Authorization` header, which means "client app" to Mizan, so every console request would be a 401.
- **After any change to a database role** (password, rights, membership), restart the app: `docker compose restart api worker`. The role is checked only when a connection opens, so old connections would carry on unchecked.
- **The database keeps its first passwords.** They are set once, when its volume is created. Changing them in `.env` later isn't enough, and locks the app out: see [Change a password](#change-a-password).
- **Never run `docker compose down -v`.** `-v` deletes the database and the certificates.

## First deploy

### 1. AWS
1. Launch a t4g.small in `ap-south-1`: Ubuntu 24.04 LTS, **64-bit (Arm)**, 30 GB encrypted gp3 disk.
2. Security group, inbound: TCP 80 and 443 from anywhere, TCP 22 from your own IP only. Nothing else.
3. Give it an Elastic IP, and point the hostname's DNS `A` record at it. Don't add an `AAAA` record. Wait until `nslookup <hostname>` shows the IP, or Caddy can't get a certificate.
4. Set up a daily snapshot of the disk (EC2 → Lifecycle Manager), kept for 7 days. It is what takes the nightly backups off the server.

The internal network uses `172.30.0.0/24`. The default VPC (`172.31.0.0/16`) doesn't overlap with it; if you use another VPC, check.

### 2. The server
Install Docker Engine with the Compose plugin from [Docker's own Ubuntu repository](https://docs.docker.com/engine/install/ubuntu/). `docker compose version` must say 2.24.4 or later. Then:
```
sudo usermod -aG docker "$USER"      # log out and in again afterwards
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
sudo install -d -m 700 -o "$USER" /var/backups/mizan
git clone https://github.com/adibansal06/mizan-360.git ~/mizan-360
cd ~/mizan-360
```
If the repository is private, clone it with a read-only deploy key.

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
Then run `chmod 600 .env`, and save the values in the password manager.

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
- Reboot once (`sudo reboot`). The site must come back by itself.

### 5. Nightly backup
Run `bash docker/backup/backup.sh` once by hand. Then run `crontab -e` and add this line (20:30 UTC is 02:00 in India):
```
30 20 * * * /bin/bash $HOME/mizan-360/docker/backup/backup.sh >>$HOME/mizan-backup.log 2>&1
```
Check the log the next day.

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

Old images fill the disk: check with `df -h`, and clean up with `docker image prune`.

## Backup
`docker/backup/backup.sh` writes `/var/backups/mizan/mizan-<UTC time>.dump` and deletes dumps older than 7 days. `BACKUP_DIR` changes the folder. If a dump fails, the script exits with an error, and nothing is saved or deleted.

- Nobody is alerted when a backup fails. Check `ls -lh /var/backups/mizan` and `~/mizan-backup.log` every week.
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
1. Follow steps 1–3 of [First deploy](#first-deploy). Reuse the old `SECRET_KEY`. The database passwords may be new.
2. Copy the dump to the server as `mizan.dump` (git ignores it; delete it afterwards), then:
```
docker compose up -d --wait db
docker compose exec -T db pg_restore -U mizan -d mizan --single-transaction <mizan.dump
docker compose up -d --build --wait caddy worker
```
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
| The browser warns about the certificate | `docker compose logs caddy`; DNS; ports 80 and 443 in the security group |
| 502 from Caddy | `docker compose ps`, then the api's logs |
| `/readyz` says `database: failed` | `docker compose logs db`; `df -h`; a password changed only in `.env` |
| `/readyz` says `database_role: failed` | The app isn't using `mizan_app`, or the role has too many rights. Don't work around it |
| Everyone gets "Too many failed logins" | The api sees Caddy's address for all visitors: check `FORWARDED_ALLOW_IPS` in `docker-compose.prod.yml` |

## Shutdown
- **Pause:** `docker compose stop`, and later `docker compose up -d --wait caddy worker`. Containers stopped this way stay stopped after a reboot.
- **Save money:** also stop the instance in AWS. The disk, snapshots and Elastic IP are still charged.
- **For good:** take a last backup and copy it off the server. Then terminate the instance, release the Elastic IP, delete the disk, the snapshots and their schedule, and remove the DNS record.
