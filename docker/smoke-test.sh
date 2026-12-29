#!/usr/bin/env bash
# Builds the image and checks the whole stack: bash docker/smoke-test.sh
# Runs on Linux and on Windows (Git Bash).
#
# It works on a temporary copy of the repo's files (never .env or data/private/), with made-up
# settings and its own project name, ports and volume, so it can't touch your development setup.
set -euo pipefail
export MSYS_NO_PATHCONV=1 # stop Git Bash rewriting container paths such as /app

PROJECT=mizan-smoke
CANARY=mizan-smoke-canary
PASSWORD=smoke-test-password
export MIZAN_IMAGE=mizan:smoke DB_PORT=15433 API_PORT=18000
export APP_ENV=ci LOG_LEVEL=INFO SECRET_KEY=$(printf "x%.0s" {1..40}) DEMO_PASSWORD=$PASSWORD
# No AI key, whatever is set in this shell.
export ANTHROPIC_API_KEY= GEMINI_API_KEY= LLM_PROVIDER= LLM_MODEL= MIZAN_FAULT=
API=http://127.0.0.1:$API_PORT

cd "$(dirname "$0")/.."
WORK=$(mktemp -d)
# Tracked and new files, minus everything git ignores.
git ls-files -z --cached --others --exclude-standard | tar --null -T - -cf - | tar -xf - -C "$WORK"
cd "$WORK"
: >empty.env

compose() { docker compose --project-name "$PROJECT" --env-file empty.env "$@"; }
step() { echo "== $*"; }
fail() {
  echo "FAILED: $*" >&2
  exit 1
}
cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then compose logs --tail 40 migrate api worker || true; fi
  compose --profile tools down --volumes --timeout 5 >/dev/null 2>&1 || true
  docker image rm "$MIZAN_IMAGE" >/dev/null 2>&1 || true
  cd / && rm -rf "$WORK"
  exit "$status"
}
trap cleanup EXIT

# wait_for SECONDS DESCRIPTION COMMAND...: try the command every second until it succeeds.
wait_for() {
  local deadline=$((SECONDS + $1)) what=$2
  shift 2
  until "$@"; do
    [ "$SECONDS" -lt "$deadline" ] || fail "timed out waiting for: $what"
    sleep 1
  done
}

step "Private files never reach the image build"
mkdir -p data/private backend/data/private backend/src/mizan/private
for file in .env .env.local backend/.env backend/src/mizan/.env backend/src/mizan/.env.demo \
  frontend/.env frontend/.env.production frontend/src/.env data/private/invoice.txt \
  backend/data/private/invoice.txt backend/src/mizan/private/invoice.txt; do
  echo "VITE_LEAK=$CANARY" >"$file"
done
# Copy everything the build can see, then search it. pyproject.toml proves the copy worked.
docker build --quiet --file - . >/dev/null <<DOCKERFILE || fail "a private file reached the build"
FROM pgvector/pgvector:pg16
COPY . /context
RUN test -f /context/backend/pyproject.toml && ! grep -r "$CANARY" /context
DOCKERFILE

step "Build and start the stack"
compose build --quiet
compose up --detach --wait --wait-timeout 120 api worker

step "The app containers are limited"
for service in api worker; do
  [ "$(compose exec -T "$service" id -u)" != 0 ] || fail "$service runs as root"
  settings=$(compose exec -T "$service" env)
  [[ $settings == *"//mizan_app:"* ]] || fail "$service doesn't connect as mizan_app"
  [[ $settings != *MIGRATION_DATABASE_URL* && $settings != *"//mizan:"* ]] ||
    fail "$service has the owner's database URL"
done

for key in ANTHROPIC_API_KEY GEMINI_API_KEY; do
  [[ $(compose exec -T worker env) == *$key=* ]] || fail "the worker can't get $key"
done
[[ $(compose exec -T api env) != *ANTHROPIC_API_KEY* ]] || fail "the api can see ANTHROPIC_API_KEY"
[[ $(compose exec -T api env) == *GEMINI_API_KEY=* ]] || fail "the api can't embed a question"
compose exec -T worker python -c \
  "from mizan.extraction.read import prompt_version; prompt_version()" || fail "no prompt files"
compose exec -T worker python -c '
import sys, pymupdf
from mizan import pdf
page = pymupdf.open(stream=sys.stdin.buffer.read())[0]
scan = pymupdf.open()
scan.new_page().insert_image(page.rect, stream=page.get_pixmap(dpi=200).tobytes("jpeg"))
read = pdf.read_scan(scan.tobytes(), 1)
assert read and "UB-7724" in read.text' <eval/datasets/ap_cases/D04/invoice.pdf || fail "OCR"
! compose exec -T worker python -c "import tests" 2>/dev/null || fail "test code is in the image"

step "The API and the frontend respond"
curl -fsS "$API/readyz" | grep -q '"status":"ready"' || fail "/readyz"
page=$(curl -fsS -H "Accept: text/html" "$API/login")
[[ $page == *'id="root"'* ]] || fail "the frontend is not served"
asset=$(grep -o '/assets/[^"]*\.js' <<<"$page" | head -1)
curl -fsS "$API$asset" >/dev/null || fail "asset $asset"
for path in /api/v1/nope /assets/nope.js; do
  code=$(curl -s -w '\n%{http_code}' -H "Accept: text/html" "$API$path" | tail -1)
  [ "$code" = 404 ] || fail "$path returned $code, not 404"
done

step "A demo user can log in"
compose run --rm -T seed >/dev/null
curl -fsS -H "Content-Type: application/json" \
  -d "{\"username\":\"clerk\",\"password\":\"$PASSWORD\"}" "$API/api/v1/auth/login" |
  grep -q '"role":"clerk"' || fail "login"

step "The worker reads an uploaded PDF"
jar=cookies.txt # relative paths, which curl for Windows understands too
curl -fsS -c "$jar" -H "Content-Type: application/json" \
  -d "{\"username\":\"clerk\",\"password\":\"$PASSWORD\"}" "$API/api/v1/auth/login" >/dev/null
csrf=$(awk '$6 == "mizan_csrf" { print $7 }' "$jar")
# Prints the status code. Arguments: the file, then its type.
upload() {
  curl -s -b "$jar" -H "X-CSRF-Token: $csrf" -F "file=@$1" -F "doc_type=$2" \
    -o reply.json -w '%{http_code}' "$API/api/v1/documents"
}
invoice=eval/datasets/ap_cases/D01/invoice.pdf
[ "$(upload "$invoice" invoice)" = 202 ] || fail "upload: $(cat reply.json)"
id=$(grep -o '"id":"[^"]*"' reply.json | head -1 | cut -d'"' -f4)
page_ready() {
  curl -s -b "$jar" -o page.png "$API/api/v1/documents/$id/pages/1/image"
  head -c 4 page.png | grep -q PNG
}
wait_for 60 "the page image" page_ready
not_configured() {
  curl -s -b "$jar" "$API/api/v1/documents/$id" | grep -q '"failure_reason":"ai_not_configured"'
}
wait_for 60 "the plain answer that no AI is set up" not_configured
[ "$(upload "$invoice" invoice)" = 200 ] || fail "the same file was accepted twice"
head -c 3000 "$invoice" >cut.pdf
[ "$(upload cut.pdf invoice)" = 422 ] || fail "a damaged file was accepted"

worker=$(compose ps --quiet worker)
state() { docker inspect --format "{{.$1}}" "$worker"; }
starts() { compose logs --no-log-prefix worker | grep -c '"worker_started"' || true; }
stops() { compose logs --no-log-prefix worker | grep -c '"worker_stopped"' || true; }
restarted() { [ "$(state RestartCount)" -ge "$1" ] && [ "$(starts)" -ge $(($1 + 1)) ]; }
wait_for 30 "the worker's first start" restarted 0

step "The worker restarts after a clean exit (SIGTERM from inside the container)"
compose exec -T worker python -c "import os, signal; os.kill(1, signal.SIGTERM)"
wait_for 60 "restart after SIGTERM" restarted 1
[ "$(stops)" = 1 ] || fail "the worker didn't exit cleanly"

step "The worker restarts after a crash (SIGKILL)"
# Linux ignores a SIGKILL sent to PID 1 from inside its container, and Docker doesn't restart
# after 'docker kill'. So a helper kills the process from the host's process list.
docker run --rm --pid=host --user 0 "$MIZAN_IMAGE" \
  python -c "import os, signal; os.kill($(state State.Pid), signal.SIGKILL)"
wait_for 60 "restart after SIGKILL" restarted 2
[ "$(stops)" = 1 ] || fail "SIGKILL should not look like a clean exit"

step "docker stop is clean, and the worker stays stopped"
docker stop "$worker" >/dev/null # uses the 60 s grace period from docker-compose.yml
[ "$(state State.ExitCode)" = 0 ] || fail "exit code $(state State.ExitCode)"
[ "$(stops)" = 2 ] || fail "no clean-stop log line"
[ "$(state State.Running)" = false ] || fail "the worker came back after docker stop"

echo "All smoke tests passed"
