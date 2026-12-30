#!/usr/bin/env bash
# Checks the production stack, with Caddy and HTTPS: bash docker/smoke-test-prod.sh
# Runs on Linux and on Windows (Git Bash).
#
# Like smoke-test.sh, it works on a temporary copy of the repo's files (never .env or
# data/private/), with made-up passwords and its own project name, volumes, network and ports, so
# it can't touch your development setup. If the network range is taken, set EDGE_PREFIX.
set -euo pipefail
export MSYS_NO_PATHCONV=1 # stop Git Bash rewriting container paths such as /app

export COMPOSE_PROJECT_NAME=mizan-prod-smoke # backup.sh uses it too
export MIZAN_IMAGE=mizan:prod-smoke LOG_LEVEL=INFO SITE_ADDRESS=localhost
export HTTP_PORT=127.0.0.1:18080 HTTPS_PORT=127.0.0.1:18443 EDGE_PREFIX=${EDGE_PREFIX:-10.213.47}
export OWNER_DB_PASSWORD=smoke-owner-password APP_DB_PASSWORD=smoke-app-password
export SECRET_KEY=$(printf "x%.0s" {1..40}) DEMO_PASSWORD=smoke-test-password
# No AI key, whatever is set in this shell.
export ANTHROPIC_API_KEY= GEMINI_API_KEY= LLM_PROVIDER= LLM_MODEL= MIZAN_FAULT=
SITE=https://localhost:18443

cd "$(dirname "$0")/.."
WORK=$(mktemp -d)
# Tracked and new files, minus everything git ignores.
git ls-files -z --cached --others --exclude-standard | tar --null -T - -cf - | tar -xf - -C "$WORK"
cd "$WORK"
: >empty.env
export COMPOSE_ENV_FILES=empty.env BACKUP_DIR=$WORK/backup-test

compose() { docker compose -f docker-compose.yml -f docker-compose.prod.yml "$@"; }
step() { echo "== $*"; }
fail() {
  echo "FAILED: $*" >&2
  exit 1
}
remove_stack() { compose --profile tools down --volumes --timeout 5 >/dev/null 2>&1 || true; }
cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then compose logs --tail 40 migrate api worker caddy || true; fi
  remove_stack
  docker image rm "$MIZAN_IMAGE" >/dev/null 2>&1 || true
  cd / && rm -rf "$WORK"
  exit "$status"
}
trap cleanup EXIT

# Bodies go to a file, because curl on Windows can't write to /dev/null here.
# --insecure: for "localhost", Caddy signs the certificate itself.
web() {
  curl -sS --insecure --max-time 20 --resolve localhost:18443:127.0.0.1 \
    --resolve localhost:18080:127.0.0.1 "$@" | tr -d '\r'
}
# try_login USERNAME PASSWORD [CURL OPTION...]: prints the status code.
try_login() {
  local body="{\"username\":\"$1\",\"password\":\"$2\"}"
  shift 2
  web -o response.txt -w '%{http_code}' -H "Content-Type: application/json" -d "$body" "$@" \
    "$SITE/api/v1/auth/login"
}
ready() { web "$SITE/readyz" 2>/dev/null | grep -q '"status":"ready"'; }
wait_until_ready() {
  local deadline=$((SECONDS + 90))
  until ready; do
    [ "$SECONDS" -lt "$deadline" ] || fail "the site didn't become ready again"
    sleep 1
  done
}
owner_sql() { compose exec -T db psql -v ON_ERROR_STOP=1 -qAt -U mizan -d "$1" -c "$2"; }
# Through the host name "db", because Postgres skips the password check on 127.0.0.1.
app_sql() {
  compose exec -T -e PGPASSWORD="${3:-$APP_DB_PASSWORD}" db \
    psql -v ON_ERROR_STOP=1 -qAt -h db -U mizan_app -d "$1" -c "$2"
}

remove_stack # left over from a run that was killed

step "The production defaults are still in the file"
defaults=$(unset HTTP_PORT HTTPS_PORT EDGE_PREFIX && compose config)
for expected in 'published: "80"' 'published: "443"' 'subnet: 172.30.0.0/24' \
  'ipv4_address: 172.30.0.10' 'FORWARDED_ALLOW_IPS: 172.30.0.10' \
  'ALLOW_PASSWORD_CHANGE: "false"'; do
  [[ $defaults == *"$expected"* ]] || fail "missing: $expected"
done
[[ $defaults != *host_ip* ]] || fail "a port is bound to one address only"

step "Build and start the stack"
compose build --quiet
compose up --detach --wait --wait-timeout 180 caddy worker
compose run --rm -T seed >/dev/null

step "Only Caddy publishes ports"
published=$(compose ps --all --quiet | xargs docker inspect --format \
  '{{$name := index .Config.Labels "com.docker.compose.service"}}{{range $port, $_ := .HostConfig.PortBindings}}{{$name}} {{$port}}{{"\n"}}{{end}}' |
  sed '/^$/d' | sort)
[ "$published" = $'caddy 443/tcp\ncaddy 80/tcp' ] || fail "published ports: $published"

step "/readyz reports everything ok"
health=$(web "$SITE/readyz")
[[ $health == *'"status":"ready"'* ]] || fail "$health"
for check in database database_role migrations; do
  [[ $health == *"\"$check\":\"ok\""* ]] || fail "$check in $health"
done

step "Plain HTTP redirects to HTTPS"
redirect=$(web -o response.txt -w '%{http_code} %{redirect_url}' http://localhost:18080/login)
[ "$redirect" = "308 https://localhost/login" ] || fail "got: $redirect"

step "Login works over HTTPS, and the cookies are Secure"
[ "$(try_login clerk "$DEMO_PASSWORD" -D headers.txt -c cookies.txt)" = 200 ] || fail "login"
[ "$(grep -ic '^set-cookie:' headers.txt)" = 2 ] || fail "expected two cookies"
[ "$(grep -i '^set-cookie:' headers.txt | grep -ic '; *secure')" = 2 ] || fail "not Secure"
web -b cookies.txt "$SITE/api/v1/auth/me" | grep -q '"username":"clerk"' || fail "session"

step "The app has no owner password and limited rights"
for service in api worker; do
  settings=$(compose exec -T "$service" env)
  [[ $settings == *"//mizan_app:"* ]] || fail "$service doesn't connect as mizan_app"
  [[ $settings != *"$OWNER_DB_PASSWORD"* ]] || fail "$service has the owner's password"
done
for key in ANTHROPIC_API_KEY GEMINI_API_KEY; do
  [[ $(compose exec -T worker env) == *$key=* ]] || fail "the worker can't get $key"
done
[[ $(compose exec -T api env) != *ANTHROPIC_API_KEY* ]] || fail "the api can see ANTHROPIC_API_KEY"
[[ $(compose exec -T api env) == *GEMINI_API_KEY=* ]] || fail "the api can't embed a question"
[ "$(app_sql mizan 'SELECT current_user')" = mizan_app ] || fail "mizan_app can't connect"
if app_sql mizan 'SELECT 1' mizan_app >/dev/null 2>&1; then fail "the local password works"; fi
answer=$(app_sql mizan 'DELETE FROM audit_events' 2>&1 || true)
[[ $answer == *"permission denied for table audit_events"* ]] || fail "delete said: $answer"

step "Forged X-Forwarded-For headers don't get past the login limit"
# The limit is 5 failures per username and address. If a forged address counted, each attempt
# would look like a new visitor, and the 6th would be a 401.
codes=""
for i in 1 2 3 4 5 6; do
  codes+="$(try_login clerk wrong-password -H "X-Forwarded-For: 203.0.113.$i") "
done
[ "$codes" = "401 401 401 401 401 429 " ] || fail "through Caddy: $codes"

# Caddy replaces the header, so also call the api directly: it must believe nobody but Caddy.
codes=$(compose exec -T worker python - <<'PY'
import json, urllib.error, urllib.request

for i in range(1, 7):
    request = urllib.request.Request(
        "http://api:8000/api/v1/auth/login",
        json.dumps({"username": "manager", "password": "wrong-password"}).encode(),
        {"Content-Type": "application/json", "X-Forwarded-For": f"203.0.113.{i}"},
    )
    try:
        print(urllib.request.urlopen(request).status, end=" ")
    except urllib.error.HTTPError as error:
        print(error.code, end=" ")
PY
)
[ "$codes" = "401 401 401 401 401 429 " ] || fail "directly to the api: $codes"

step "A visitor at another address isn't blocked with them"
# Fails if the api sees Caddy's address instead of the visitor's.
code=$(docker run --rm -i --network "${COMPOSE_PROJECT_NAME}_edge" -e DEMO_PASSWORD \
  "$MIZAN_IMAGE" python - <<'PY'
import http.client, json, os, socket, ssl

connection = http.client.HTTPSConnection("localhost")
connection.sock = ssl._create_unverified_context().wrap_socket(
    socket.create_connection(("caddy", 443), timeout=20), server_hostname="localhost"
)
body = json.dumps({"username": "clerk", "password": os.environ["DEMO_PASSWORD"]})
connection.request("POST", "/api/v1/auth/login", body, {"Content-Type": "application/json"})
print(connection.getresponse().status)
PY
)
[ "$code" = 200 ] || fail "the other visitor got $code"

step "index.html is always checked for a new version, also on a 304"
for encoding in identity gzip; do
  headers=$(web -o response.txt -D - -H "Accept-Encoding: $encoding" "$SITE/")
  grep -qi '^cache-control: no-cache$' <<<"$headers" || fail "200, $encoding: $headers"
  etag=$(sed -n 's/^etag: //Ip' <<<"$headers")
  [ -n "$etag" ] || fail "no ETag ($encoding)"
  headers=$(web -o response.txt -D - -H "Accept-Encoding: $encoding" -H "If-None-Match: $etag" "$SITE/")
  [[ $headers == "HTTP/"*" 304"* ]] || fail "not a 304 ($encoding): $headers"
  grep -qi '^cache-control: no-cache$' <<<"$headers" || fail "304, $encoding: $headers"
done

step "The site recovers when the api restarts before the database is back"
db=$(compose ps --quiet db)
docker stop "$db" >/dev/null
docker restart "$(compose ps --quiet api)" >/dev/null
sleep 3
if ready; then fail "ready without a database"; fi
docker start "$db" >/dev/null
wait_until_ready

step "A backup restores into an empty database (docs/RUNBOOK.md, Restore)"
# One line per table: name|rows.
COUNTS="SELECT table_name, (xpath('/row/n/text()', query_to_xml(
          format('SELECT count(*) AS n FROM public.%I', table_name), false, true, '')))[1]
        FROM information_schema.tables WHERE table_schema = 'public' ORDER BY 1"
compose stop api worker >/dev/null 2>&1 # so the counts can't change
before=$(owner_sql mizan "$COUNTS")
grep -q '^audit_events|[1-9]' <<<"$before" || fail "no audit rows to back up: $before"
bash docker/backup/backup.sh
dumps=("$BACKUP_DIR"/*)
[ "${#dumps[@]}" = 1 ] && [[ ${dumps[0]} == *.dump ]] || fail "backup folder: ${dumps[*]}"
compose exec -T db createdb -U mizan mizan_restore
compose exec -T db pg_restore -U mizan -d mizan_restore --single-transaction <"${dumps[0]}"
after=$(owner_sql mizan_restore "$COUNTS")
[ "$before" = "$after" ] || fail "row counts differ. Before: $before After: $after"

step "Row-level security is still on in the restored database"
[ "$(app_sql mizan_restore 'SELECT count(*) FROM audit_events')" = 0 ] ||
  fail "mizan_app sees audit rows with no client set"
org=$(owner_sql mizan_restore 'SELECT org_id FROM audit_events WHERE org_id IS NOT NULL LIMIT 1')
seen=$(app_sql mizan_restore "SET app.org_id = '$org'; SELECT count(*) FROM audit_events")
[ "$seen" -gt 0 ] || fail "mizan_app can't see its own client's audit rows"

step "The site runs on the restored database"
owner_sql postgres 'ALTER DATABASE mizan RENAME TO mizan_before_restore'
owner_sql postgres 'ALTER DATABASE mizan_restore RENAME TO mizan'
compose up --detach --wait --wait-timeout 180 caddy worker
wait_until_ready
[ "$(try_login admin "$DEMO_PASSWORD")" = 200 ] || fail "login after the restore"

step "A failed backup is reported and leaves nothing behind"
compose stop db >/dev/null 2>&1
if bash docker/backup/backup.sh >/dev/null 2>&1; then fail "backup.sh hid the failure"; fi
[ "$(find "$BACKUP_DIR" -type f | wc -l)" -eq 1 ] || fail "a partial dump was left"

echo "All production smoke tests passed"
