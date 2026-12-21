#!/usr/bin/env bash
# Start a private Postgres inside the container, load the demo data, then run the API on :7860.
set -euo pipefail

PGBIN=$(ls -d /usr/lib/postgresql/*/bin | sort -V | tail -1)
export PGDATA="${PGDATA:-$HOME/pgdata}"
rand() { python -c "import secrets; print(secrets.token_urlsafe(24))"; }

# Fresh random passwords and JWT secret on every boot unless the Space sets them as secrets.
export PG_OWNER_PASSWORD="${PG_OWNER_PASSWORD:-$(rand)}"
export JANKI_APP_DB_PASSWORD="${JANKI_APP_DB_PASSWORD:-$(rand)}"
export JWT_SECRET="${JWT_SECRET:-$(rand)$(rand)}"

if [ ! -s "$PGDATA/PG_VERSION" ]; then
  pwfile=$(mktemp); echo "$PG_OWNER_PASSWORD" > "$pwfile"
  "$PGBIN/initdb" -D "$PGDATA" -U postgres --auth=scram-sha-256 --pwfile="$pwfile" -E UTF8 --locale=C.UTF-8 >/dev/null
  rm -f "$pwfile"
fi
"$PGBIN/pg_ctl" -D "$PGDATA" -l "$HOME/postgres.log" -w start \
  -o "-c listen_addresses=127.0.0.1 -c unix_socket_directories=/tmp -c timezone=Asia/Kolkata"

export PGPASSWORD="$PG_OWNER_PASSWORD"
"$PGBIN/psql" -h 127.0.0.1 -U postgres -tAc "select 1 from pg_database where datname='janki'" | grep -q 1 \
  || "$PGBIN/createdb" -h 127.0.0.1 -U postgres janki
unset PGPASSWORD

export DATABASE_OWNER_URL="postgresql://postgres:${PG_OWNER_PASSWORD}@127.0.0.1:5432/janki"
export DATABASE_URL="postgresql://janki_app:${JANKI_APP_DB_PASSWORD}@127.0.0.1:5432/janki"

python -m scripts.bootstrap
# Spaces sit behind Hugging Face's proxy, which is the only way in, so its forwarded client IP is trusted.
exec uvicorn app.api.main:app --host 0.0.0.0 --port 7860 --proxy-headers --forwarded-allow-ips='*'
