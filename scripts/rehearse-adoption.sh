#!/usr/bin/env bash
set -euo pipefail
umask 077
backup=${1:?Pass the directory containing the backup and live schema/counts}
image=$(docker build --quiet .)

# No published ports or Docker network. Only the migration container shares loopback.
pg=$(docker run -d --rm --network none -e POSTGRES_HOST_AUTH_METHOD=trust pgvector/pgvector:pg16)
trap 'docker stop "$pg" >/dev/null' EXIT
for attempt in {1..30}; do
    if docker exec "$pg" pg_isready -h 127.0.0.1 -U postgres -q; then break; fi
    sleep 1
done
docker exec "$pg" createdb -U postgres reference
docker exec "$pg" createdb -U postgres restored
docker exec -i "$pg" pg_restore --exit-on-error --no-owner --no-acl -U postgres -d restored < "$backup/pre-fp2.dump"

sql() {
    docker exec -i "$pg" psql -XAt -v ON_ERROR_STOP=1 -U postgres -d "$1"
}

migrate() {
    local database=$1
    shift
    docker run --rm --network "container:$pg" -e "DATABASE_URL=postgresql://postgres@127.0.0.1/$database" \
        "$image" alembic -c /app/alembic.ini "$@"
}

if [[ $(sql restored <<< "SELECT to_regclass('public.alembic_version') IS NULL") != t ]]; then
    echo "Already versioned: do not stamp this database." >&2
    exit 1
fi
migrate reference upgrade 0001_baseline
sql reference < docs/schema.sql > "$backup/reference.schema"
sql restored < docs/schema.sql > "$backup/restored.schema"
diff -u "$backup/reference.schema" "$backup/live.schema"
diff -u "$backup/reference.schema" "$backup/restored.schema"
sql restored < docs/counts.sql > "$backup/restored.counts"
diff -u "$backup/live.counts" "$backup/restored.counts"

migrate restored stamp 0001_baseline
migrate restored upgrade head
migrate restored check
sql restored < docs/verify-adoption.sql
sql restored < docs/counts.sql > "$backup/rehearsed.counts"
diff -u "$backup/live.counts" "$backup/rehearsed.counts"
echo "Restored copy matches the baseline and passed the upgrade."
