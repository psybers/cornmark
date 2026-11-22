# Gradely operations runbook

Deployment, upgrade, backup/restore, and ownership procedures for the
Docker Compose stack defined in `docker-compose.yml` (ADR 0008/0009/0013).
This document describes the **reference topology as shipped**; production
hardening deltas (TLS termination, named-individual owners, off-host
backup storage) are called out explicitly. Backup schedule, recovery
targets, and role-level policy ownership are recorded policy (§6/§9);
naming individuals and designating storage remain deployment tasks
(PLAN.md §8 "Retention and operational ownership").

Status: procedures below are written against the Compose file and Django
settings as implemented; they have not been exercised against a live
production host. Treat every step as a procedure to rehearse during the
first deployment, not as verified fact.

## 1. Topology

`docker compose up -d --build` starts six services:

| Service | Image / build | Role | Published ports |
|---|---|---|---|
| `web` | `backend/Dockerfile` (repo-root context) | gunicorn (2 workers) serving Django/DRF + built React assets same-origin via WhiteNoise on `:8000` | `127.0.0.1:8000` |
| `worker` | same image | Celery worker, `--concurrency=2`, queues `sync,celery` — routine sync/export job kinds | none |
| `heavy-worker` | same image | Celery worker, `--concurrency=1`, queue `heavy` — CPU-bound PDF/OCR kinds (`jobs.run_job_heavy`, e.g. `exams.ocr_match`) | none |
| `beat` | same image | Celery beat — `jobs.sweep_dispatch` every 30 s republishes jobs whose `dispatch_pending` intent outlived the grace period (ADR 0017) | none |
| `db` | `postgres:17-alpine` | PostgreSQL — authoritative store for all application records, jobs, progress, audit | none (internal only) |
| `rabbitmq` | `rabbitmq:3.13-management` | AMQP broker — internal only; management UI on `127.0.0.1:15672` | `127.0.0.1:15672` |

Named volumes:

- `pgdata` → `/var/lib/postgresql/data` (database)
- `rabbitmq-data` → `/var/lib/rabbitmq` (broker definitions, queues, messages)
- `private-files` → `/data/private-files` mounted into `web`, `worker`,
  and `heavy-worker` (`DJANGO_PRIVATE_FILE_ROOT`). Holds every private
  PDF, crop, and rendered artifact; **never** served statically — only via
  authenticated same-origin endpoints.

All backend services share the `x-backend-env` anchor: `DJANGO_SECRET_KEY`,
`DJANGO_DEBUG=0`, `DB_*`/`AMQP_*` component variables that Django settings
percent-encode into `DATABASE_URL`/`CELERY_BROKER_URL`, and
`DJANGO_FRONTEND_DIST=/app/frontend-dist`. The Compose stack derives the
broker URL automatically; the broker is reachable **only** from the
Compose network — no host port is published for AMQP 5672.

Queue routing (`config/settings.py`): `jobs.*` → `sync` (plus the default
`celery` queue for unrouted tasks such as `core.smoke`); `jobs.run_job_heavy`
→ `heavy`. Delivery is persistent; `CELERY_TASK_ACKS_LATE=True`,
`CELERY_TASK_REJECT_ON_WORKER_LOST=True`,
`CELERY_WORKER_PREFETCH_MULTIPLIER=1` — at-least-once redelivery with
frequent cancellation checks; application-level idempotency guards in
PostgreSQL prevent duplicate effects (ADR 0017/0009). There is no Celery
result backend; `Job`/`JobItem` rows in PostgreSQL are authoritative.

## 2. Secrets and configuration

All secrets come from `.env` (gitignored; template `.env.example`).
Required by Compose interpolation (`:?` fails fast if unset):

| Variable | Purpose | Notes |
|---|---|---|
| `DJANGO_SECRET_KEY` | Django signing/session key | Generate per `.env.example`; rotate = invalidate all sessions |
| `POSTGRES_PASSWORD` | `db` superuser/app password | Any chars except `$` (Compose interpolation) |
| `RABBITMQ_DEFAULT_PASS` | Broker user password | Broker is internal-only but credentials are still required |
| `DJANGO_ALLOWED_HOSTS` | Host header allowlist | Must include the public hostname in production |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | CSRF origin allowlist | `https://<public-host>` once TLS exists |
| `GRADELY_LMS_TOKEN_KEY` | Fernet key(s) for LMS tokens | Comma-separated for rotation (see §8) |
| `GRADELY_LMS_ALLOWED_HOSTS` | Approved Canvas API hosts | Required before any Canvas connection |

Optional production settings (defaults already secure when
`DJANGO_DEBUG=0`): `DJANGO_SESSION_COOKIE_SECURE`,
`DJANGO_CSRF_COOKIE_SECURE` (both default on), `DJANGO_SECURE_SSL_REDIRECT`
(default on), `DJANGO_SECURE_HSTS_SECONDS` (default 1 year; `0` disables),
`DJANGO_SESSION_COOKIE_AGE` (8 h), `DJANGO_LOGIN_THROTTLE_RATE`
(`10/min`).

**Never commit `.env`.** The reference Compose file disables the
secure-cookie/SSL defaults (`DJANGO_SESSION_COOKIE_SECURE=0`,
`DJANGO_CSRF_COOKIE_SECURE=0`, `DJANGO_SECURE_SSL_REDIRECT=0`) because it
is plain HTTP on localhost — a production override must re-enable them
(see §3). `GRADELY_DEMO_MODE` must remain unset/false in production;
`seed_demo`/`reset_demo` additionally require `DJANGO_DEBUG=1` and a
local database host, but the flag itself must never be enabled where live
LMS writes are possible.

## 3. TLS and reverse proxy (production requirement)

The shipped Compose stack terminates no TLS — it binds `127.0.0.1` and is
a development/reference topology (ADR 0008 leaves the proxy
implementation open). Before production:

1. Put a TLS-terminating reverse proxy (e.g. nginx/Caddy/Traefik —
   operator's choice, not selected by an ADR) in front of `web:8000`.
2. Proxy to `http://web:8000` and set `X-Forwarded-Proto`; Django trusts
   it via `SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")`.
3. Set `DJANGO_ALLOWED_HOSTS` to the public hostname and
   `DJANGO_CSRF_TRUSTED_ORIGINS=https://<public-host>`.
4. Remove the three plain-HTTP overrides in `docker-compose.yml`
   (`DJANGO_SESSION_COOKIE_SECURE=0`, `DJANGO_CSRF_COOKIE_SECURE=0`,
   `DJANGO_SECURE_SSL_REDIRECT=0`) or override them to the secure
   defaults; keep `DJANGO_DEBUG=0`.
5. Run `docker compose exec web python manage.py check --deploy` and
   resolve errors; W005/W021 (HSTS subdomains/preload) are deliberate
   operator decisions — enable `DJANGO_SECURE_HSTS_SECONDS` include-
   subdomains/preload equivalents only if the whole domain is HTTPS-only.

## 4. Deploy and upgrade

First deploy:

```sh
docker compose up -d --build
docker compose exec web python manage.py migrate
docker compose exec web python manage.py createsuperuser   # Django admin only; no app signup
docker compose exec web python manage.py check --deploy    # review warnings
```

Upgrade:

```sh
git pull --ff-only            # or checkout the release tag
docker compose build
# Recreate ONLY web on the new image; workers/beat keep running the
# previous image until migrations have run.
docker compose up -d web
docker compose exec web python manage.py migrate
# Now roll workers and beat onto the new image.
docker compose up -d
```

Order matters: `docker compose up -d` recreates **every** service whose
image changed, so running it before `migrate` would put new-code workers
on the old schema. Bringing up `web` alone first keeps the old workers
alive while the new schema lands; the final `up -d` then recreates
`worker`, `heavy-worker`, and `beat` together. This requires migrations
to be compatible with the previous release in both directions during the
window — old workers must tolerate the new schema, which is the same
expand/contract rule as §5 (add columns/tables first, contract later).
Celery's late-ack/reject-on-lost policy means a killed worker's unacked
tasks are redelivered — this is the designed recovery path, not data
loss (§7).

Rollback: there is no automatic down-migration. Restore the pre-upgrade
database backup (§6) and redeploy the previous image tag/commit together;
see §5 for migration-specific cautions.

## 5. Migrations and rollback

- Migrations are Django-standard and run via `manage.py migrate` inside
  `web` (or `uv run python manage.py migrate` for host-run dev).
- Schema changes must be **backward compatible with the previous
  release** where practical (expand/contract): add columns/tables first,
  deploy code that tolerates both shapes, then contract in a later
  release. This keeps the rollback path (previous image + current DB)
  viable.
- Simple reversals: `python manage.py migrate <app> <previous-migration>`
  is acceptable only for reversible, low-risk migrations on small data;
  **never** rely on it for production data — prefer backup restore.
- Data migrations that rewrite grading/audit rows are one-way by design
  (append-only audit); do not reverse them in place.

## 6. Backup and restore

**What must be backed up:** `pgdata` (all application state — courses,
submissions, immutable versions, grading results and append-only audit,
jobs, LMS connection metadata with encrypted tokens) and
`private-files` (every private PDF, crop, template, derived render).
`rabbitmq-data` is **not** required for recovery — undelivered task
messages are recoverable from PostgreSQL `dispatch_pending` intent via
the beat sweeper (ADR 0017); back it up only if you want to preserve
in-flight queue state for forensics.

**Backup schedule, recovery targets, and ownership — recorded policy.**
The deployment records the following policy (role-level ownership;
named individuals are designated by the institution at deployment):

| Item | Recorded value | Owner (role) |
|---|---|---|
| Backup schedule | Daily coordinated snapshot — `pg_dump` taken **before** the `private-files` tar so the pair shares a consistent point (write-once files; see procedure notes), and **every snapshot shipped off-host** (the off-host copy is the disaster-recovery point if the host is lost) | Deployment operator |
| Recovery point objective (RPO) | **24 hours** — matches the daily backup interval; the newest off-host pair is at most one day old | Deployment operator |
| Recovery time objective (RTO) | **1 hour** — target for a full restore to verified working service | Deployment operator |
| Backup storage location / encryption at rest | Off-host location and at-rest encryption are designated by the deployment operator; backups contain student PDFs and must be encrypted and access-restricted accordingly | Deployment operator |
| Restore-test cadence | Quarterly minimum; each drill must pass the §6 verification checklist | Deployment operator |
| Retention/deletion/audit policy | Per-data-class ownership in §9 | Academic data owner (institution) |

The RPO equals the backup interval: because every snapshot is shipped
off-host, losing the host entirely still leaves a recovery point no
older than 24 h. If a tighter RPO is ever required, shorten the
snapshot *and* off-host shipping interval together — a local-only
hourly copy does not improve disaster recovery.

**Backup procedure (run daily per the recorded schedule; save it as a
script — `pipefail` requires bash, which a pasted interactive snippet
does not guarantee):**

```sh
#!/bin/bash
# Fail-closed backup: any failed step aborts BEFORE the lock is
# released, leaving .backup.lock held so cleanup_private_files keeps
# deferring until an operator investigates. A successful run is the
# ONLY path that releases the lock.
set -euo pipefail
cd "$(dirname "$0")"   # run from the directory holding .env

# COORDINATION — hold the shared backup lock for the whole
# dump→archive window. cleanup_private_files takes the same flock(2)
# on .backup.lock inside the private-files volume and defers while it
# is held, so no sweep can delete a key the dumped database still
# references (a row deletion — e.g. an OCR re-run replacing
# IdentityRead rows — landing between the dump and the archive would
# otherwise orphan-then-delete a referenced file). The lock container
# removes any stale readiness marker, blocks on flock until the lock
# is free (waiting out an in-flight sweep), then touches
# .backup.lock.held — the wait loop below confirms the lock is REALLY
# held before the dump starts. If the host dies the container dies
# with it and the lock releases — the backup is dead too, so there is
# no stale-lock failure mode.
# Refuse to start if another backup's lock container is RUNNING —
# checked BEFORE touching the readiness marker, because removing the
# marker under a live backup could make that run miss its readiness
# signal, time out, and kill its own lock container mid-backup.
if docker container inspect gradely-backup-lock >/dev/null 2>&1; then
  if [ "$(docker container inspect -f '{{.State.Running}}' \
       gradely-backup-lock)" = "true" ]; then
    echo "another backup holds gradely-backup-lock; refusing to start" >&2
    exit 1
  fi
  # Stopped leftover from a crashed run — clear it so the fixed name
  # does not block this backup.
  docker rm gradely-backup-lock >/dev/null
fi
# Remove any stale readiness marker SYNCHRONOUSLY before launch. The
# lock container also removes it, but asynchronously — a poll could
# otherwise observe a marker left by a crashed run and start the
# backup while the lock is not held. After this point the only writer
# of the marker is this run's container, so its presence proves THIS
# run holds the flock.
docker run --rm -v gradely_private-files:/data alpine \
  rm -f /data/.backup.lock.held
docker run -d --name gradely-backup-lock \
  -v gradely_private-files:/data alpine \
  sh -c 'rm -f /data/.backup.lock.held && exec 9>/data/.backup.lock \
    && flock -x 9 && touch /data/.backup.lock.held \
    && while :; do sleep 86400; done'
# Wait (bounded) until the lock is actually held — docker run -d
# returns before flock is acquired, so do not skip this.
lock_held=0
for _ in $(seq 1 60); do
  if docker run --rm -v gradely_private-files:/data alpine \
      test -f /data/.backup.lock.held; then lock_held=1; break; fi
  sleep 1
done
if [ "$lock_held" != 1 ]; then
  echo "backup lock not acquired within 60s; aborting" >&2
  # Stop the waiting container so it cannot acquire the lock later
  # (it would hold it indefinitely and block future backups via the
  # name conflict), and remove any readiness marker it may have
  # touched in the gap between the last poll and the kill.
  docker rm -f gradely-backup-lock >/dev/null 2>&1 || true
  docker run --rm -v gradely_private-files:/data alpine \
    rm -f /data/.backup.lock.held
  exit 1
fi

backup_ok=0
DB_ARCHIVE=""
FILES_ARCHIVE=""
release_lock() {
  if [ "$backup_ok" = 1 ]; then
    docker rm -f gradely-backup-lock >/dev/null 2>&1 || true
    docker run --rm -v gradely_private-files:/data alpine \
      rm -f /data/.backup.lock.held
  else
    # FAIL CLOSED: leave the lock held so cleanup keeps deferring.
    # Remove the partial archives so nobody restores a truncated pair.
    [ -z "$DB_ARCHIVE" ] || rm -f "$DB_ARCHIVE"
    [ -z "$FILES_ARCHIVE" ] || rm -f "$FILES_ARCHIVE"
    cat >&2 <<'MSG'
BACKUP FAILED — .backup.lock is intentionally still held, so
cleanup_private_files keeps deferring. Investigate the error above,
fix the cause, then release manually:
  docker rm -f gradely-backup-lock
  docker run --rm -v gradely_private-files:/data alpine \
    rm -f /data/.backup.lock.held
MSG
  fi
}
trap release_lock EXIT

STAMP=$(date +%F)
DB_ARCHIVE="gradely-db-${STAMP}.sql.gz"
FILES_ARCHIVE="gradely-files-${STAMP}.tar.gz"

# ORDER MATTERS — database dump FIRST, file archive SECOND. Private
# files are write-once and never deleted, so every file a dumped row
# can reference already existed when the dump ran and is captured by
# the later tar; files created in the gap are harmless unreferenced
# extras. Reversing the order could leave DB rows pointing at files
# missing from the archive.
# pipefail (set above) makes a pg_dump failure fail the pipeline even
# though gzip exits 0; the sh -c wrapper lets the db container expand
# its own POSTGRES_* env vars — the host shell does not have them.
docker compose exec db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  | gzip > "$DB_ARCHIVE"
# Archive validity: gzip -t verifies the stream is intact, not merely
# that gzip exited 0 on partial input.
gzip -t "$DB_ARCHIVE"

docker run --rm -v gradely_private-files:/data -v "$PWD":/backup alpine \
  tar czf "/backup/$FILES_ARCHIVE" --exclude='.backup.lock*' -C /data .
# Archive validity: tar must be able to list the whole stream.
docker run --rm -v "$PWD":/backup alpine tar tzf "/backup/$FILES_ARCHIVE" \
  >/dev/null

# REQUIRED: ship BOTH archives off-host (operator's chosen
# transfer/encryption) — only the off-host copy survives host loss.
# Wire this into the same script (e.g. rclone/aws s3 cp) so a failed
# upload also fails the backup; it is deliberately not automated here.
backup_ok=1
echo "Backup pair verified: $DB_ARCHIVE + $FILES_ARCHIVE"
```

Every step is checked: `set -euo pipefail` aborts on the first failure
(including a `pg_dump` error masked by a successful `gzip`), `gzip -t`
and `tar tzf` verify both archives are actually readable, and only a
fully verified run releases `.backup.lock`. On any failure the partial
archives are deleted and the lock stays held — cleanup keeps deferring
(fail closed) until an operator fixes the cause and releases it
manually. A backup that cannot be verified is treated as no backup.

The lock files are excluded from the archive so a restored volume
carries no stale lock state (flock is not preserved by tar anyway —
the file itself is just an inode the next locker reuses).

This ordering gives a consistent pair **as long as private files are
never modified in place** — true today (uploads, crops, and renders are
written once and only referenced afterwards). If that ever changes, or
for the strictest guarantee, quiesce writes for the snapshot instead:
`docker compose stop web worker heavy-worker beat`, run the same two
commands, then `docker compose up -d` — schedule during low use.

Retain local pairs for at least 7 days as a convenience cache, but the
off-host copy is the authoritative recovery point; prune off-host
archives per the retention policy only after newer verified copies
exist.

**Restore procedure:** always restore into a **fresh, empty database** —
replaying a plain SQL dump over an existing database produces
"already exists" errors and, without error-stop, a silently partial
restore. With the app services stopped (above), drop and recreate the
database, then load the dump with `ON_ERROR_STOP` so the first SQL
error aborts the restore instead of continuing:

```sh
docker compose stop web worker heavy-worker beat
# Recreate an empty database (connect to the postgres maintenance DB;
# FORCE terminates any lingering connections — services are stopped).
docker compose exec -T db sh -c \
  'psql -U "$POSTGRES_USER" -d postgres -v ON_ERROR_STOP=1 \
   -c "DROP DATABASE IF EXISTS \"$POSTGRES_DB\" WITH (FORCE);" \
   -c "CREATE DATABASE \"$POSTGRES_DB\";"'
# Database — ON_ERROR_STOP makes psql exit non-zero on the first SQL
# error (same sh -c wrapper so the container expands POSTGRES_*;
# use the timestamped pair matching your chosen recovery point):
set -o pipefail   # bash/zsh: so a failed psql/gunzip fails the pipeline
gunzip -c gradely-db-YYYY-MM-DD.sql.gz | \
  docker compose exec -T db sh -c \
  'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1'
# Private files (into a fresh or emptied volume):
docker run --rm -v gradely_private-files:/data -v "$PWD":/backup alpine \
  sh -c 'rm -rf /data/* && tar xzf /backup/gradely-files-YYYY-MM-DD.tar.gz -C /data'
docker compose up -d
```

If the `psql` load fails partway, the database is left partially
restored — drop and recreate it again and rerun from the same dump pair
rather than trying to continue. The private-files step is already
idempotent (the volume is emptied first).

**Verification (required after every restore drill):** `manage.py check`,
log in as an instructor, open a course with submissions, load a private
PDF page and an identity crop endpoint (proves DB↔file integrity), check
`Job`/`JobItem` rows render in review, and confirm a grading result
loads with its append-only audit entries. Before declaring the drill
passed, also verify the *archived* files satisfy the restored rows —
e.g. query every `object_key`/`crop_object_key` column
(`exams_scanbatch`, `exams_exampacket`, `exams_identityread.crop_object_key`,
`exams_templaterevision`, `lms_submissionfile`) from the restored
database and assert each resolves under the restored
`private-files` volume — so coherence is proven against the recovery
point, not whatever happens to remain on the live host.

## 7. Broker persistence and graceful recovery

RabbitMQ persists definitions and messages in `rabbitmq-data`. Combined
with the Celery settings this gives at-least-once delivery:

- `CELERY_TASK_DEFAULT_DELIVERY_MODE=persistent` + durable queues:
  messages survive broker restart.
- `CELERY_TASK_ACKS_LATE` + `REJECT_ON_WORKER_LOST`: a killed worker's
  in-flight tasks are requeued and redelivered; duplicate delivery is
  expected and handled by application idempotency guards.
- `CELERY_WORKER_PREFETCH_MULTIPLIER=1`: workers hold one task each, so
  cancellation checks and shutdown are prompt.
- `dispatch_pending` on `Job` rows + beat `jobs.sweep_dispatch` (30 s):
  if a job commits but its broker publish fails or the message is lost,
  the sweeper republishes — publication failure is not data loss.
- Cooperative cancellation: workers check `Job.status` between bounded
  units; `docker compose stop worker heavy-worker` sends SIGTERM and
  Celery warm-shuts-down (finish current task, then exit). For a hard
  kill, redelivery covers it.

**Broker restart:** `docker compose restart rabbitmq` — workers reconnect
automatically; in-flight unacked messages redeliver. Verify with
`docker compose logs worker heavy-worker` and the management UI at
`http://127.0.0.1:15672` (credentials = `RABBITMQ_DEFAULT_USER`/`PASS`).

**Worker restart/upgrade:** covered in §4. Never run two `beat`
instances — duplicate schedulers double-publish sweeps (harmless but
noisy); scale workers, not beat.

**Host-loss recovery:** `docker compose up -d` on the new host with the
same `.env` and restored volumes (§6) brings the stack back; jobs stuck
`running` from the lost host are recovered by worker-loss redelivery and
the dispatch sweeper — check `Job` rows marked failed/interrupted and
their `JobItem`s before resuming grading work.

## 8. Secrets rotation

- `DJANGO_SECRET_KEY`: rotating invalidates all sessions — schedule
  during low use; users re-login.
- `POSTGRES_PASSWORD`: changing the Compose variable alone does **not**
  rotate the password — `POSTGRES_PASSWORD` only seeds the role at
  first volume init, and the persisted `pgdata` volume keeps the old
  password. Coordinate both sides (expect a brief connection outage;
  run during low use):

  ```sh
  # 1. Put the new password in .env (and DATABASE_URL if you set one
  #    explicitly for host-run tools).
  # 2. Recreate services so app containers pick up the new env. DB
  #    connections fail from this point until step 3.
  docker compose up -d
  # 3. Change the live role password inside the db container. Local
  #    (unix-socket) connections inside the container are trusted, so
  #    no password is needed here; \password prompts twice.
  docker compose exec -it db sh -c \
    'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
  #    then at the psql prompt:  \password
  #    (prompts for the connected user, i.e. $POSTGRES_USER, twice;
  #    or non-interactively: ALTER ROLE "user" WITH PASSWORD 'new';)
  # 4. Verify: app health endpoint, worker logs reconnection, and
  #    `docker compose exec web python manage.py check`.
  ```

  Alternatively run steps 2–3 in the opposite order (ALTER ROLE first,
  then `up -d`) — the outage window is identical; pick whichever is
  operationally simpler. Never leave the role and `.env` out of sync.
- `RABBITMQ_DEFAULT_PASS`: same persisted-volume caveat — the default
  user/password are only seeded at first `rabbitmq-data` init. Prefer
  the management UI (`http://127.0.0.1:15672` → Admin → Users) or
  `docker compose exec rabbitmq sh -c 'rabbitmqctl -p "$RABBITMQ_DEFAULT_VHOST" change_password "$RABBITMQ_DEFAULT_USER" "<new-password>"'` — the `sh -c` wrapper lets the container expand
  its own `RABBITMQ_DEFAULT_*` vars (the host shell does not have them;
  `.env` is not exported). The password appears in shell history —
  clear it afterwards. Then update `.env` and
  `docker compose up -d` so workers reconnect with the new credential.
  Change the live user and the app env together or workers lose the
  broker.
- `GRADELY_LMS_TOKEN_KEY` (LMS token encryption): prepend the new key
  (`<new>,<old>`), deploy, run
  `docker compose exec web python manage.py reencrypt_lms_tokens`,
  confirm zero failures, then set the variable to `<new>` alone and
  redeploy. Each rewrite is conditional on the stored ciphertext, so a
  concurrent token update is preserved. Tokens are never printed —
  counts only. Full procedure: DEVELOPMENT.md "Token key rotation".

## 9. Retention, deletion, and audit ownership

Policy ownership is assigned by role (named individuals are designated
by the institution at deployment, per §6):

- **Academic data owner (institution)** — owns retention/deletion
  policy for all student academic records: grading results and
  `GradingResultEntry` audit, submission versions, packets, identity
  crops, OCR reads, templates, scan batches, and private files.
- **Course instructor** — executes per-course deletion/archival
  requests within the academic data owner's policy; the only role that
  may authorise removal of retained records.
- **Deployment operator** — owns operational data (`Job`/`JobItem`
  history, sessions, broker data) and executes any approved purge.

Recorded policy posture (retention *periods* for academic records are
set by the academic data owner in the institution's records policy —
they are not inventable here and remain the owner's decision):

| Data class | Current behaviour | Owner | Policy posture |
|---|---|---|---|
| Grading results + `GradingResultEntry` audit | Append-only by design; never deleted by the app | Academic data owner | Retain for the institution's academic-records period; no application deletion path exists |
| Submission versions, packets, identity crops, OCR reads | Immutable; preserved for provenance | Academic data owner | Retain per academic-records policy; student requests handled by the owner, not self-service |
| Templates, scan batches, derived renders | Preserved while referenced by retained versions | Academic data owner | Same retention as the records they evidence; unreferenced-file cleanup requires owner approval |
| `Job`/`JobItem` history | Retained indefinitely | Deployment operator | Operational data; purge window set by operator (none implemented today) |
| Sessions | Expire after `DJANGO_SESSION_COOKIE_AGE` (8 h) | Deployment operator | Confirmed acceptable default |
| Private files | No automatic deletion exists | Academic data owner (content) / deployment operator (volume) | Deletion only via the approved procedure below |
| LMS connections | Owner-scoped; deleting refused while courses designated | Course instructor (owner) | Token revocation at the provider plus connection delete; audited by ownership rules |

Deletion of any retained version, audit row, or private file requires an
explicit instructor/admin procedure — none exists today beyond the
demo-only `reset_demo` (debug+local-DB guarded). Two maintenance commands
implement the safe-cleanup half of this policy:

- `docker compose exec web python manage.py cleanup_private_files`
  (dry-run; add `--commit` to delete, `--min-age-hours` to tune the
  grace period, default 24 h) removes files under `PRIVATE_FILE_ROOT`
  that **no database row references** — e.g. crop PNGs orphaned when
  `IdentityRead` rows are replaced on OCR re-runs, or files left by
  jobs that crashed between `put()` and the row commit. The age grace
  protects files an in-flight job has written but not yet referenced;
  every key referenced by a template revision, scan batch, packet,
  identity read, or submission file is always protected, so retained
  versions are respected by construction. The sweep runs under the
  store's `backup_lock` — the same `flock(2)` on `.backup.lock` the
  backup procedure holds for the dump→archive window (§6) — so a sweep
  defers while a backup runs and a backup waits for an in-flight
  sweep; no deletion can land inside a backup window.
- `docker compose exec web python manage.py purge_terminal_jobs
  --older-than-days N` (dry-run; `--commit` to delete) removes `Job`/
  `JobItem` rows in a terminal status finished before the cutoff —
  the operator-set retention window for operational history. Active
  jobs are structurally ineligible, and `ScanBatch.job`/`ExportBatch.job`
  references are `SET_NULL` so pointers clear rather than dangle.
  Academic audit (`GradingResultEntry`) is append-only and untouched.

Schedule both from cron/systemd on the host (e.g. daily
`cleanup_private_files --commit` and a quarterly
`purge_terminal_jobs --older-than-days 90 --commit` once the operator
sets the window); the academic data owner decides whether academic
records themselves ever need a purge job — none exists today.

## 10. Production readiness checklist

Blockers that must be cleared before a production deployment:

- [ ] TLS reverse proxy configured; secure-cookie/SSL-redirect overrides removed (§3)
- [ ] `check --deploy` clean on the production host; W005/W021 decided
- [ ] `.env` secrets generated uniquely; `.env` never committed
- [ ] `GRADELY_LMS_TOKEN_KEY` + `GRADELY_LMS_ALLOWED_HOSTS` set if Canvas used
- [x] Backup schedule, RPO/RTO, and restore-test cadence **recorded** (§6 — daily snapshots shipped off-host for RPO 24 h)
- [ ] Off-host backup destination **designated** — location plus encryption-at-rest and access controls confirmed (§6; backups contain student PDFs and must be encrypted and access-restricted)
- [x] Retention/deletion/audit owners **assigned by role** (§9 — academic data owner, course instructor, deployment operator; named individuals designated at deployment)
- [ ] One successful restore drill recorded (§6 verification)
- [ ] Worker/broker restart drill recorded (§7)
- [ ] Live Canvas read/passback verified per `docs/live-lms-verification.md`
      (release blocker from P09-06 while unexecuted)
- [ ] Workload measurements and release budgets recorded (P10-05)
- [ ] `GRADELY_DEMO_MODE` unset/false
