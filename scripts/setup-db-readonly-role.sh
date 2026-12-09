#!/usr/bin/env bash
# Create (or converge) the read-only Postgres role used by local
# read-only tooling such as the postgres MCP server. Idempotent: safe
# to re-run; an existing role keeps its password unless
# CORNMARK_RO_PASSWORD is set (a missing role always gets a generated
# password, printed at the end). Run from the checkout that owns the
# running Compose stack.
#
# Optional env:
#   CORNMARK_RO_ROLE        role name            (default cornmark_ro)
#   CORNMARK_RO_PASSWORD    role password        (must not contain '"'
#                           or a newline)
set -euo pipefail

ROLE="${CORNMARK_RO_ROLE:-cornmark_ro}"
PASSWORD="${CORNMARK_RO_PASSWORD:-}"

if ! [[ "$ROLE" =~ ^[a-z_][a-z0-9_]*$ ]]; then
  echo "CORNMARK_RO_ROLE must be a plain lowercase identifier" >&2
  exit 1
fi
if [[ "$PASSWORD" == *\"* || "$PASSWORD" == *$'\n'* ]]; then
  echo "CORNMARK_RO_PASSWORD must not contain '\"' or newlines" >&2
  exit 1
fi

# A missing role needs a password to be usable at all; generate one.
# An existing role only gets a new password when CORNMARK_RO_PASSWORD
# was provided, so re-runs never invalidate stored credentials.
GENERATED=0
if [ -z "$PASSWORD" ]; then
  # Peek without mutating. $ROLE is regex-validated above, so direct
  # interpolation into the probe query is safe; container env vars are
  # escaped for the host shell.
  EXISTS="$(docker compose exec -T db sh -c \
    "PGUSER=\$POSTGRES_USER PGDATABASE=\$POSTGRES_DB exec psql -tAc \"SELECT 1 FROM pg_roles WHERE rolname = '$ROLE'\"")"
  if [ "$EXISTS" != "1" ]; then
    PASSWORD="$(openssl rand -hex 24)"
    GENERATED=1
  fi
fi

# psql runs inside the Compose db container as its own superuser; the
# role name/password travel as positional args into psql -v variables.
docker compose exec -T db sh -c \
  'PGUSER=$POSTGRES_USER PGDATABASE=$POSTGRES_DB exec psql -v ON_ERROR_STOP=1 -v ro_role="$1" -v ro_password="$2"' \
  _ "$ROLE" "$PASSWORD" <<'SQL'
SELECT format(
  '%s ROLE %I WITH LOGIN%s;',
  CASE WHEN EXISTS (SELECT FROM pg_roles WHERE rolname = :'ro_role')
       THEN 'ALTER' ELSE 'CREATE' END,
  :'ro_role',
  CASE WHEN :'ro_password' <> ''
       THEN ' PASSWORD ' || quote_literal(:'ro_password')
       ELSE '' END)
\gexec

SELECT format('GRANT CONNECT ON DATABASE %I TO %I;', current_database(), :'ro_role')
\gexec
SELECT format('GRANT USAGE ON SCHEMA public TO %I;', :'ro_role')
\gexec
SELECT format('GRANT SELECT ON ALL TABLES IN SCHEMA public TO %I;', :'ro_role')
\gexec
SELECT format('GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO %I;', :'ro_role')
\gexec
SELECT format(
  'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
  || 'GRANT SELECT ON TABLES TO %I;', current_user, :'ro_role')
\gexec
SELECT format(
  'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
  || 'GRANT SELECT ON SEQUENCES TO %I;', current_user, :'ro_role')
\gexec
SQL

if [ "$GENERATED" = "1" ]; then
  echo "Created role '$ROLE' with generated password:"
  echo "  $PASSWORD"
  echo "Store it in .devin/mcp_config.local.json (gitignored)."
else
  echo "Role '$ROLE' converged."
fi
