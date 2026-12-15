#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."

database=zhizheng_textbook_test
if [[ "${1:-}" == api-query ]]; then
    shift
    container=zhizheng-pg-lab-postgres-1
    if [[ "${1:-}" == --container ]]; then
        container="${2:?Provide the PostgreSQL container name}"
        shift 2
    fi
    [[ "$container" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ]] || exit 2
    exec docker exec -i -e PGCLIENTENCODING=UTF8 "$container" \
        psql -X -w -qAt -v ON_ERROR_STOP=1 -U postgres -d "$database" "$@" -f -
fi

umask 077
mkdir -p outputs/postgres
password_file=outputs/postgres/lab-password.env
if [[ ! -s "$password_file" ]]; then
    printf 'ZHIZHENG_PG_LAB_PASSWORD=%s\n' "$(python3 -c 'import secrets; print(secrets.token_hex(24))')" > "$password_file"
fi

compose=(docker compose --env-file "$password_file" -f data/postgres/compose.test.yml -f data/postgres/compose.local.yml)
export ZHIZHENG_PG_LAB_PASSWORD
ZHIZHENG_PG_LAB_PASSWORD="$(cut -d= -f2 "$password_file")"
case "${1:-}" in
    start)
        "${compose[@]}" up -d --wait
        ;;
    verify)
        receipt="${2:?Provide a new receipt path}"
        python3 -B scripts/verify_postgres_textbooks.py import --compose --database "$database" --receipt "$receipt"
        "${compose[@]}" restart postgres
        "${compose[@]}" up -d --wait
        python3 -B scripts/verify_postgres_textbooks.py after-restart --compose --database "$database" --receipt "$receipt"
        ;;
    query)
        "${compose[@]}" exec -T -e PGCLIENTENCODING=UTF8 postgres psql -X -w -U postgres -d "$database" --csv -f - \
            < outputs/postgres/2026-12-07-first-import/search_example.psql
        ;;
    *)
        printf '%s\n' 'Usage: run_postgres_textbook_lab.sh {start|verify RECEIPT|query}' >&2
        exit 2
        ;;
esac
