# CornMark operations runbook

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

`docker compose up -d --build` starts the long-running services below
plus the one-shot `migrate` gate (the sandbox image is a build-profile
target, not a running service):

| Service | Image / build | Role | Published ports |
|---|---|---|---|
| `web` | `backend/Dockerfile` (repo-root context) | gunicorn (2 workers) serving Django/DRF + built React assets same-origin via WhiteNoise on `:8000` | `127.0.0.1:8000` |
| `worker` | same image | Celery worker, `--concurrency=2`, ordinary late-acked tasks on the default `celery` queue (account delivery, notification/beat sweeps, smoke tasks) | none |
| `job-worker` | same image | Celery worker, `--concurrency=2`, job-only queue `sync` — routine PostgreSQL-backed job triggers (`jobs.run_job`) | none |
| `heavy-worker` | same image | Celery worker, `--concurrency=1`, job-only queue `heavy` — CPU-bound PDF/OCR job kinds (`jobs.run_job_heavy`, e.g. `exams.ocr_match`); grouping overlaps independent answers inside one job up to `CORNMARK_GROUPING_ITEM_PARALLELISM` (default 4, maximum 8, ADR 0149) | none |
| `extract-worker` | same image | Celery worker, `--concurrency=1`, ordinary late-acked queue `extract` — standalone per-file page-text extraction | none |
| `beat` | same image | Celery beat — `jobs.sweep_dispatch` every 30 s republishes jobs whose `dispatch_pending` intent outlived the grace period, stalled running jobs, and interrupted finalization (ADRs 0017/0148); `quizzes.submit_expired_attempts` every 30 s auto-submits quiz attempts past their optional time limit (ADR 0112) | none |
| `runner` | `backend/runner_service.Dockerfile` | Isolated code-runner service (M5, ADR 0039): narrow HTTP contract `GET /healthz`, `POST /v1/runs`, `POST /v1/environments`, `POST /v1/environments/prune`, `GET /v1/runs/{request_id}/debug`; launches gVisor (`runsc`) sandbox containers via the mounted Docker socket; per-request workspaces under `RUNNER_WORK_DIR` (host path mounted at the identical path) | none (internal only) |
| `runner-proxy` | same image | Allowlisting HTTP/CONNECT egress proxy for package installs (`python -m cornmark_runner.proxy`); sole peer of install containers on the `internal: true` `runner-pkg` network | none |
| `runner-worker` | same image as `web` | Celery worker, `--concurrency=2`, queue `runner` — code-project job kinds (registered by later P16 issues) so sandbox waits cannot starve routine/heavy work | none |
| `db` | `postgres:17-alpine` | PostgreSQL — authoritative store for all application records, jobs, progress, audit | none (internal only) |
| `rabbitmq` | `rabbitmq:3.13-management` | AMQP broker — internal only; management UI on `127.0.0.1:15672` | `127.0.0.1:15672` |

Build-profile target `sandbox-image` (`backend/sandbox.python.Dockerfile` — each language runtime declares its sandbox Dockerfile via `LanguageRuntime.sandbox_dockerfile()`;
profile `sandbox`) produces `cornmark-runner-sandbox:py3.13` — the
untrusted-execution image the runner launches per request. It is never
started by `up`; build it explicitly (§11).

Named volumes:

- `pgdata` → `/var/lib/postgresql/data` (database)
- `rabbitmq-data` → `/var/lib/rabbitmq` (broker definitions, queues, messages)
- `private-files` → `/data/private-files` mounted into `web` and every
  Celery worker (`DJANGO_PRIVATE_FILE_ROOT`). Holds every private
  PDF, crop, and rendered artifact; **never** served statically — only via
  authenticated same-origin endpoints.

All backend services share the `x-backend-env` anchor: `DJANGO_SECRET_KEY`,
`DJANGO_DEBUG=0`, `DB_*`/`AMQP_*` component variables that Django settings
percent-encode into `DATABASE_URL`/`CELERY_BROKER_URL`, and
`DJANGO_FRONTEND_DIST=/app/frontend-dist`. The Compose stack derives the
broker URL automatically; the broker is reachable **only** from the
Compose network — no host port is published for AMQP 5672.

Queue routing (`config/settings.py`) is deliberately split by execution
semantics, not merely by name. Durable job triggers route
`jobs.run_job` → `sync`, `jobs.run_job_heavy` → `heavy`, and
`jobs.run_job_runner` → `runner`; those queues are consumed only by
`job-worker`, `heavy-worker`, and `runner-worker` respectively. Ordinary
late-acked account/beat/notification tasks use the default `celery` queue
consumed by `worker`; standalone page-text extraction uses `extract`,
consumed by `extract-worker`. This process-level separation is required
because acknowledged multi-hour job triggers no longer count against
RabbitMQ prefetch: without it, a later ordinary late-acked task could sit
reserved but unacknowledged inside the same pool and hit the broker
acknowledgement timeout while waiting behind the job (ADR 0148).

Delivery is persistent; the global `CELERY_TASK_ACKS_LATE=True` and
`CELERY_TASK_REJECT_ON_WORKER_LOST=True` settings still apply to ordinary
non-job tasks. The three durable job wrappers (`jobs.run_job`,
`jobs.run_job_heavy`, `jobs.run_job_runner`) use a custom Celery request
that schedules acknowledgement of their ID-only broker trigger when the
consumer request is constructed — before ETA timer placement, pool
queuing, or execution — with `acks_late=False` as the idempotent
fallback. PostgreSQL `Job`/`JobItem` rows, claim leases, in-job retries,
and the beat sweeper own recovery (ADR 0148), so neither a multi-item
job nor a follower trigger queued behind one can hit RabbitMQ's
whole-delivery acknowledgement timeout merely by waiting/running for a
long time.
`CELERY_WORKER_PREFETCH_MULTIPLIER=1` still applies, but because job
triggers are acknowledged before pool queuing it no longer provides
broker-side backpressure against those acknowledged triggers accumulating
inside a busy worker. Application-level idempotency guards in PostgreSQL
prevent duplicate effects (ADR 0017/0009/0148). There is no Celery result backend; `Job`/`JobItem`
rows in PostgreSQL are authoritative. Job workers must use an
asynchronous Celery pool — the reference services use the default prefork
pool — never `--pool=solo`; a solo worker executes on the consumer event
loop and cannot flush even an early acknowledgement while the task runs.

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
| `CORNMARK_APP_ORIGIN` | Public origin embedded in password-reset links | Required outside debug; use `https://<public-host>` in production |
| `CORNMARK_LMS_TOKEN_KEY` | Fernet key(s) for LMS tokens | Comma-separated for rotation (see §8) |
| `CORNMARK_LMS_ALLOWED_HOSTS` | Approved Canvas API hosts | Required before any Canvas connection |

Optional production settings (defaults already secure when
`DJANGO_DEBUG=0`): `DJANGO_SESSION_COOKIE_SECURE`,
`DJANGO_CSRF_COOKIE_SECURE` (both default on), `DJANGO_SECURE_SSL_REDIRECT`
(default on), `DJANGO_SECURE_HSTS_SECONDS` (default 1 year; `0` disables),
`DJANGO_SESSION_COOKIE_AGE` (24 h), `DJANGO_LOGIN_THROTTLE_RATE`
(`10/min`), `DJANGO_REGISTRATION_THROTTLE_RATE` (`10/min`),
`CORNMARK_REGISTRATION_ALLOWED_EMAIL_DOMAINS` (empty = any domain;
comma-separated list — when set, student self-registration and
anonymous invite joins are limited to those exact domains; note the
demo seed requires it unset or to include `demo.cornmark.com`).

**Never commit `.env`.** The reference Compose file disables the
secure-cookie/SSL defaults (`DJANGO_SESSION_COOKIE_SECURE=0`,
`DJANGO_CSRF_COOKIE_SECURE=0`, `DJANGO_SECURE_SSL_REDIRECT=0`) because it
is plain HTTP on localhost — a production override must re-enable them
(see §3). `CORNMARK_DEMO_MODE` must remain unset/false in production;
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
3. Set `DJANGO_ALLOWED_HOSTS` to the public hostname,
   `DJANGO_CSRF_TRUSTED_ORIGINS=https://<public-host>`, and
   `CORNMARK_APP_ORIGIN=https://<public-host>`. The Compose localhost
   default is only for the reference stack; production must use the public
   HTTPS origin or startup fails/reset links point at the wrong host.
4. Remove the three plain-HTTP overrides in `docker-compose.yml`
   (`DJANGO_SESSION_COOKIE_SECURE=0`, `DJANGO_CSRF_COOKIE_SECURE=0`,
   `DJANGO_SECURE_SSL_REDIRECT=0`) or override them to the secure
   defaults; keep `DJANGO_DEBUG=0`.
5. Run `docker compose exec web python manage.py check --deploy` and
   resolve errors; W005/W021 (HSTS subdomains/preload) are deliberate
   operator decisions — enable `DJANGO_SECURE_HSTS_SECONDS` include-
   subdomains/preload equivalents only if the whole domain is HTTPS-only.

## 4. Deploy and upgrade

First deploy (the version arg stamps the image — ADR 0134; see
DEVELOPMENT.md "Versioning and releases"):

```sh
CORNMARK_VERSION=$(./scripts/version.sh) docker compose up -d --build
docker compose exec web python manage.py migrate
docker compose exec web python manage.py createsuperuser   # Django admin only; no public app signup
docker compose exec web python manage.py check --deploy    # review warnings
```

Course instructors can additionally create passwordless login accounts only while manually adding instructors/TAs from a course roster (ADR 0130). Those accounts cannot authenticate until the recipient completes the queued reset flow; operators retain full account administration and can deactivate or reset accounts through Django admin.

Upgrade:

```sh
git pull --ff-only            # or checkout the release tag
CORNMARK_VERSION=$(./scripts/version.sh) docker compose build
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
`worker`, `job-worker`, `heavy-worker`, `extract-worker`, and `beat`
together. This requires migrations
to be compatible with the previous release in both directions during the
window — old workers must tolerate the new schema, which is the same
expand/contract rule as §5 (add columns/tables first, contract later).
Killed job workers do not rely on broker redelivery: their ID-only
trigger was acknowledged on receipt, and PostgreSQL-backed item claims,
in-job retries, and the dispatch sweeper recover the durable work — this
is the designed recovery path, not data loss (§7, ADR 0148). Ordinary
non-job tasks still use the global late-ack/reject-on-lost policy.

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
jobs, LMS connection metadata with encrypted tokens, and all M5
code-project records: projects/versions, attempts, test runs, manual
scores, annotations, releases, export batches) and
`private-files` (every private PDF, crop, template, derived render,
student submission archive, and offloaded test-run payload — see §11
"Artifact retention").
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
# blocks on flock until the lock is free (waiting out an in-flight
# sweep), then writes a PER-RUN readiness marker
# .backup.lock.held.<run-id> — the wait loop below confirms the lock
# is REALLY held before the dump starts. If the host dies the
# container dies with it and the lock releases — the backup is dead
# too, so there is no stale-lock failure mode.
#
# STARTUP IS ATOMIC: `docker run --name` fails if the name is taken,
# so exactly one concurrent script proceeds past it — the loser exits
# under set -e before touching any shared state. The readiness marker
# is per-run, so a stale marker from a crashed run can never
# false-positive this run's poll, and no script-side deletion can
# disturb another run's marker (each run only ever removes its own
# .backup.lock.held.<run-id>).
RUN_ID="$(date +%s)-$$"
if docker container inspect cornmark-backup-lock >/dev/null 2>&1; then
  if [ "$(docker container inspect -f '{{.State.Running}}' \
       cornmark-backup-lock)" = "true" ]; then
    echo "another backup holds cornmark-backup-lock; refusing to start" >&2
    exit 1
  fi
  # Stopped leftover from a crashed run — clear it so the fixed name
  # does not block this backup.
  docker rm cornmark-backup-lock >/dev/null
fi
docker run -d --name cornmark-backup-lock \
  -e RUN_ID="$RUN_ID" \
  -v cornmark_private-files:/data alpine \
  sh -c 'rm -f /data/.backup.lock.held.* \
    && exec 9>/data/.backup.lock \
    && flock -x 9 \
    && touch "/data/.backup.lock.held.$RUN_ID" \
    && while :; do sleep 86400; done'
# Wait (bounded) until THIS run's lock is actually held — docker run
# -d returns before flock is acquired, so do not skip this.
lock_held=0
for _ in $(seq 1 60); do
  if docker run --rm -e RUN_ID="$RUN_ID" -v cornmark_private-files:/data \
      alpine test -f "/data/.backup.lock.held.$RUN_ID"; then
    lock_held=1; break
  fi
  sleep 1
done
if [ "$lock_held" != 1 ]; then
  echo "backup lock not acquired within 60s; aborting" >&2
  # Stop the waiting container so it cannot acquire the lock later
  # (it would hold it indefinitely and block future backups via the
  # name conflict), and remove this run's readiness marker — the
  # per-run filename means this cannot touch another run's marker.
  docker rm -f cornmark-backup-lock >/dev/null 2>&1 || true
  docker run --rm -v cornmark_private-files:/data alpine \
    rm -f "/data/.backup.lock.held.$RUN_ID"
  exit 1
fi

backup_ok=0
DB_ARCHIVE=""
FILES_ARCHIVE=""
release_lock() {
  # Remove THIS run's readiness marker (per-run filename — cannot
  # touch another run's) regardless of outcome.
  docker run --rm -v cornmark_private-files:/data alpine \
    rm -f "/data/.backup.lock.held.$RUN_ID"
  if [ "$backup_ok" = 1 ]; then
    docker rm -f cornmark-backup-lock >/dev/null 2>&1 || true
  else
    # FAIL CLOSED: leave the lock container running so cleanup keeps
    # deferring. Remove the partial archives so nobody restores a
    # truncated pair.
    [ -z "$DB_ARCHIVE" ] || rm -f "$DB_ARCHIVE"
    [ -z "$FILES_ARCHIVE" ] || rm -f "$FILES_ARCHIVE"
    cat >&2 <<'MSG'
BACKUP FAILED — .backup.lock is intentionally still held, so
cleanup_private_files keeps deferring. Investigate the error above,
fix the cause, then release manually:
  docker rm -f cornmark-backup-lock
  docker run --rm -v cornmark_private-files:/data alpine \
    rm -f '/data/.backup.lock.held.*'
MSG
  fi
}
trap release_lock EXIT

STAMP=$(date +%F)
DB_ARCHIVE="cornmark-db-${STAMP}.sql.gz"
FILES_ARCHIVE="cornmark-files-${STAMP}.tar.gz"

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

docker run --rm -v cornmark_private-files:/data -v "$PWD":/backup alpine \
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
`docker compose stop web worker job-worker heavy-worker extract-worker beat`, run the same two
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
docker compose stop web worker job-worker heavy-worker extract-worker beat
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
gunzip -c cornmark-db-YYYY-MM-DD.sql.gz | \
  docker compose exec -T db sh -c \
  'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1'
# Private files (into a fresh or emptied volume):
docker run --rm -v cornmark_private-files:/data -v "$PWD":/backup alpine \
  sh -c 'rm -rf /data/* && tar xzf /backup/cornmark-files-YYYY-MM-DD.tar.gz -C /data'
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
loads with its append-only audit entries. For code projects (M5), also
open a course project, expand a completed attempt's results, fetch the
staff run-output endpoint for an offloaded `TestRun`
(`output_object_key`), and download the submission source archive —
proving the `projects/` private-store keys survived with the database
rows that reference them. Before declaring the drill
passed, also verify the *archived* files satisfy the restored rows —
e.g. query every `object_key`/`crop_object_key` column
(`exams_scanbatch`, `exams_exampacket`, `exams_identityread.crop_object_key`,
`exams_templaterevision`, `lms_submissionfile`,
`apps_projects_codeattempt.archive_object_key`,
`apps_projects_testrun.output_object_key`) from the restored
database and assert each resolves under the restored
`private-files` volume — so coherence is proven against the recovery
point, not whatever happens to remain on the live host.

## 7. Broker persistence and graceful recovery

RabbitMQ persists definitions and messages in `rabbitmq-data`. Combined
with the Celery settings this gives at-least-once delivery:

- `CELERY_TASK_DEFAULT_DELIVERY_MODE=persistent` + durable queues:
  messages survive broker restart.
- Job-wrapper triggers acknowledge when Celery constructs their consumer
  request, before ETA/pool queuing (ADR 0148). A killed job worker's
  delivery is not broker-requeued once that acknowledgement has flushed;
  instead the item heartbeat stops, the four-minute claim lease expires,
  and either an in-job retry already active elsewhere or
  `jobs.sweep_dispatch` republishes the durable job. The sweeper also covers crashes before startup, between
  items, and during final job finalization. Successful sweeper
  republications are throttled per job through `recovery_published_at`
  so repeated sweeps only add recovery triggers at the lease cadence
  during an outage or queue backlog.
  Duplicate execution remains possible and is handled by row locks,
  fresh-claim skips, terminal-item skips, and application idempotency
  guards.
- `CELERY_TASK_ACKS_LATE` + `REJECT_ON_WORKER_LOST`: ordinary non-job
  Celery tasks that have not opted out still broker-redeliver after
  worker loss; password-reset and notification rows additionally use
  their durable intent/lease fences.
- `CELERY_WORKER_PREFETCH_MULTIPLIER=1`: ordinary unacknowledged task
  deliveries retain tight broker-side backpressure. Job-wrapper triggers
  are the documented exception: because they are acknowledged at consumer
  receipt, RabbitMQ prefetch no longer limits how many of those small
  ID-only triggers a busy worker can hold internally. Such captive
  triggers are not broker-redelivered on worker loss; recovery is the
  PostgreSQL lease/sweeper path. Sweeper duplicates also let another
  idle worker perform the durable job, with row guards making the later
  captive delivery harmless.
- `dispatch_pending` on `Job` rows + beat `jobs.sweep_dispatch` (30 s):
  if a job commits but its broker publish fails or the message is lost,
  the sweeper republishes — publication failure is not data loss.
  Password-reset intents use the same durable-intent pattern
  (`accounts.sweep_password_reset_dispatches`, 30 s): publication claims
  are fenced in PostgreSQL before publishing, delivery claims are fenced
  by Celery task ID, and SMTP retry backoff is bounded. A RabbitMQ
  redelivery keeps the original task ID and can reclaim a dead worker's
  fresh lease; separately published duplicates cannot claim the same row
  while that lease is live.
- Cooperative cancellation: workers check `Job.status` between bounded
  units; `docker compose stop worker job-worker heavy-worker extract-worker` sends SIGTERM and
  Celery warm-shuts-down (finish current task, then exit). Acknowledged
  job triggers already captive inside the worker but not yet executing
  may be discarded rather than broker-requeued; for both that case and a
  hard kill, item leases plus the sweeper cover recovery.

**Broker restart:** `docker compose restart rabbitmq` — workers reconnect
automatically. Persistent ordinary non-job messages still redeliver when
unacknowledged; job executions resume through their PostgreSQL rows,
leases, retries, and the sweeper rather than relying on redelivery of the
original job trigger. Verify with `docker compose logs worker job-worker
heavy-worker extract-worker` and the management UI at `http://127.0.0.1:15672`
(credentials = `RABBITMQ_DEFAULT_USER`/`PASS`).

**Worker restart/upgrade:** covered in §4. Never run two `beat`
instances — duplicate schedulers double-publish sweeps (harmless but
noisy); scale workers, not beat.

**Host-loss recovery:** `docker compose up -d` on the new host with the
same `.env` and restored volumes (§6) brings the stack back; jobs stuck
`running` from the lost host are recovered through expired item leases,
the dispatch/finalization sweeper, and any already-published retry
messages — check `Job` rows marked failed/interrupted and their
`JobItem`s before resuming grading work.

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
- `CORNMARK_LMS_TOKEN_KEY` (LMS token encryption): prepend the new key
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
| Code-project submissions (`CodeAttempt` archives, `TestRun` rows + offloaded outputs, manual scores, annotations, releases, export batches) | Immutable; preserved for provenance and regrade audit | Academic data owner | Retain per academic-records policy; student requests handled by the owner, not self-service |
| `Job`/`JobItem` history | Retained indefinitely | Deployment operator | Operational data; purge window set by operator (none implemented today) |
| Sessions | Expire after `DJANGO_SESSION_COOKIE_AGE` (24 h) | Deployment operator | Confirmed acceptable default |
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
  `IdentityRead` rows are replaced on OCR re-runs, files left by
  jobs that crashed between `put()` and the row commit, or stray
  `projects/` objects from intake races. The age grace
  protects files an in-flight job has written but not yet referenced;
  every key referenced by a template revision, scan batch, packet,
  identity read, submission file, code-attempt archive
  (`CodeAttempt.archive_object_key`), or offloaded test-run payload
  (`TestRun.output_object_key`) is always protected, so retained
  versions and student submissions are respected by construction. The sweep runs under the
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
- [ ] `CORNMARK_LMS_TOKEN_KEY` + `CORNMARK_LMS_ALLOWED_HOSTS` set if Canvas used
- [x] Backup schedule, RPO/RTO, and restore-test cadence **recorded** (§6 — daily snapshots shipped off-host for RPO 24 h)
- [ ] Off-host backup destination **designated** — location plus encryption-at-rest and access controls confirmed (§6; backups contain student PDFs and must be encrypted and access-restricted)
- [x] Retention/deletion/audit owners **assigned by role** (§9 — academic data owner, course instructor, deployment operator; named individuals designated at deployment)
- [ ] One successful restore drill recorded (§6 verification)
- [ ] Worker/broker restart drill recorded (§7)
- [ ] Live Canvas read/passback verified per `docs/live-lms-verification.md`
      (release blocker from P09-06 while unexecuted)
- [ ] LTI platform deployment registered per `docs/lti-platform-setup.md` and
      a live launch/NRPS/AGS round-trip verified
- [ ] Workload measurements and release budgets recorded (P10-05)
- [ ] `CORNMARK_DEMO_MODE` unset/false
- [ ] gVisor `runsc` installed on the Docker host and verified
      (`docker info` Runtimes lists it; §11) — the runner fails closed
      without it
- [ ] Sandbox image built for every `CORNMARK_CODE_PROJECT_PYTHON_VERSION`
      in use (`docker compose --profile sandbox build sandbox-image`,
      §11); `RUNNER_WORK_DIR` points at a daemon-visible host path
- [ ] `runner`, `runner-proxy`, `runner-worker` services up;
      `GET /healthz` on the runner reports `runtime_available: true`;
      `RUNNER_AUTH_TOKEN` set whenever the runner is reachable beyond
      the Compose network
- [ ] `RUNNER_PACKAGE_NETWORK` matches the `runner-pkg` network's real
      name (pinned to `cornmark-runner-pkg` in `docker-compose.yml`); a
      package-requiring submission resolves dependencies end to end
- [ ] `RUNNER_LIVE=1` live-boundary suite green on the deployment host
      or recorded CI run (`.github/workflows/runner-live.yml`, §11)
- [ ] Backup/restore drill includes a code project with a completed
      attempt (§6 verification list)

## 11. Code execution runner (M5, ADR 0039)

Student-submitted Python executes **only** inside gVisor (`runsc`)
containers launched by the dedicated `runner` service — never inside
application workers, and never under plain `runc`. The runner fails
closed: if the `runsc` runtime is not registered with Docker it answers
`503` with a `sandbox_unavailable` contract error and launches
nothing; there is no fallback runtime.

> **Dev-only exception:** `RUNNER_ALLOW_RUNC` (truthy: `1`/`true`/`yes`/`on`)
> lets the runner fall back to plain `runc` containers when `runsc` is
> absent — intended solely for local development on hosts that cannot
> run gVisor (e.g. macOS Docker Desktop). It changes **only** the
> container runtime; every other sandbox control (network isolation,
> read-only rootfs, dropped capabilities, unprivileged user, resource
> and wall-clock limits, package-proxy topology) is unchanged. **It must
> never be set in any deployed or shared environment** — plain `runc`
> is the weaker boundary ADR 0039 explicitly rejected, and production
> fail-closed behavior is unchanged. The Compose file passes it through
> from `.env` with a `0` default; set it only in a local `.env` alongside
> `DJANGO_DEBUG=1`, and expect `healthz` to report the effective
> runtime in `sandbox_runtime` (e.g. `"runc"`) while `runtime` still
> shows the configured `runsc` preference.

### Host prerequisites (operator, once per host)

1. Install the gVisor runtime on the Docker host —
   <https://gvisor.dev/docs/user_guide/install/> — and verify:
   `docker info --format '{{json .Runtimes}}'` lists `runsc`.
2. Build the sandbox image (unprivileged `65534` user, Python
   3.13 + pytest pinned by `RUNNER_PYTEST_VERSION`, `cornmark_runner`
   harness at `/opt/cornmark`):

   ```sh
   docker compose --profile sandbox build sandbox-image
   # or directly: docker build -f backend/sandbox.python.Dockerfile \
   #   -t cornmark-runner-sandbox:py3.13 .
   ```

   To build **every** language's sandbox image at once, run the
   `build_runner_sandbox_images` management command on the Docker host
   (export `.env` first when it pins `CORNMARK_CODE_PROJECT_*_VERSION`
   values):

   ```sh
   set -a; . .env; set +a
   (cd backend && uv run python manage.py build_runner_sandbox_images)
   # --language <name> for one language, --dry-run to preview,
   # --platform to override SANDBOX_PLATFORM
   ```

   It resolves each image tag through the same
   `RUNNER_*_IMAGE_TEMPLATE`/`SANDBOX_TAG_SUFFIX` scheme the runner
   uses, passes each Dockerfile's version `ARG`s explicitly, and
   dedupes shared images (C and C++ share `sandbox.c.Dockerfile`).

   Additional Python versions get their own tag via
   `RUNNER_IMAGE_TEMPLATE` (e.g. `cornmark-runner-sandbox:py{version}`);
   a missing image yields `image_unavailable`, also fail-closed.
   Each language owns its sandbox Dockerfile — the language runtime
   declares it via `LanguageRuntime.sandbox_dockerfile()` (Python:
   `backend/sandbox.python.Dockerfile`) and the Compose target
   defaults `SANDBOX_DOCKERFILE` to it; set `SANDBOX_DOCKERFILE` (or
   pass `dockerfile:`/`-f` directly) to build another language's
   image. Languages whose submissions must compile before running
   declare `LanguageRuntime.compile_argv`; the runner then runs a
   bounded compile stage (`RUNNER_COMPILE_TIMEOUT_SECONDS`, default
   300s; `/work/build` artifacts capped by
   `RUNNER_COMPILE_MAX_OUTPUT_BYTES`, default 2 GiB) after package
   install and before tests, mounts artifacts at
   `/work/build`, and reports failures as the `compile_error` contract
   code — refunded (never consumes the attempt limit) but not
   staff-retryable since recompilation is deterministic (ADR 0053).
   CPython returns `None` and skips the stage entirely.

   **Java:** `backend/sandbox.java.Dockerfile` (`eclipse-temurin` JDK,
   Maven, baked JUnit console-standalone jar) builds
   `cornmark-runner-sandbox:java<ver>` via `RUNNER_JAVA_IMAGE_TEMPLATE`
   (default `java{version}`); set `SANDBOX_DOCKERFILE` +
   `SANDBOX_IMAGE`/`RUNNER_JAVA_IMAGE_TEMPLATE` together when building
   it through the Compose `sandbox-image` target. Java submissions
   compile with `javac` in the compile stage and resolve
   `groupId:artifactId:version` Maven coordinates through the same
   allowlisting proxy — `repo.maven.apache.org`/`repo1.maven.org` are
   included in the `RUNNER_PACKAGE_ALLOWED_HOSTS` default for this
   reason (ADR 0057).

   **Kotlin:** `backend/sandbox.kotlin.Dockerfile` (`eclipse-temurin`
   JDK, Maven, pinned Kotlin compiler distribution under `/opt/kotlinc`,
   baked JUnit console-standalone jar, python3 for the trusted harness
   control plane) builds `cornmark-runner-sandbox:kotlin<ver>` via
   `RUNNER_KOTLIN_IMAGE_TEMPLATE` (default `kotlin{version}`); set
   `SANDBOX_DOCKERFILE` + `SANDBOX_IMAGE`/`RUNNER_KOTLIN_IMAGE_TEMPLATE`
   together when building it through the Compose `sandbox-image` target.
   `CORNMARK_CODE_PROJECT_KOTLIN_VERSION` (default `2.4.21`) is recorded
   into published `ProjectVersion` snapshots; the Dockerfile's
   `KOTLIN_VERSION`/`KOTLIN_SHA256` build args must match it, while
   `JAVA_VERSION` selects the Temurin JDK independently of the Java
   project's `CORNMARK_CODE_PROJECT_JAVA_VERSION` pin. Kotlin submissions
   compile every `.kt` under `/work/src` with `kotlinc` into
   `/work/build` in the compile stage and resolve the same Maven
   coordinates through the same allowlisting proxy as Java (ADR 0104).
   `kotlinc` has no `dir/*` classpath wildcard support, so the trusted
   compile/unit-test scripts enumerate stdlib, JUnit, and resolved jar
   paths explicitly; `java -cp` execution still uses wildcards.
   `unit_test` cases are JUnit 5 Kotlin sources compiled with `kotlinc`
   and run through the console launcher; `function`/`cli` discovery uses
   the shared JVM class index, including Kotlin `object` and
   `companion object` receivers.

   **C:** `backend/sandbox.c.Dockerfile` (Debian trixie `gcc`/`g++`,
   python3 for the trusted harness control plane, GoogleTest compiled
   once at image build — no cmake) builds
   `cornmark-runner-sandbox:c<ver>` via `RUNNER_C_IMAGE_TEMPLATE`
   (default `c{version}`); set `SANDBOX_DOCKERFILE` +
   `SANDBOX_IMAGE`/`RUNNER_C_IMAGE_TEMPLATE` together when building
   it through the Compose `sandbox-image` target. C submissions
   compile every `.c` under the archive into `/work/build` objects in
   the compile stage (each file's `main` renamed to a unique symbol —
   no linker flags needed) and support **no external packages**: any
   non-comment line in `dependencies.txt` is rejected at validation
   (ADR 0061). `unit_test` cases are C++ (`.cc`) GoogleTest sources
   compiled with `g++` against the project objects; function tests
   use the shared Python-literal argument format coerced onto the
   discovered C signature.

   **C++:** shares the C sandbox image — `backend/sandbox.c.Dockerfile`
   already ships `g++` and the baked GoogleTest archive, so
   `cornmark-runner-sandbox:c<ver>` serves both languages
   (`RUNNER_CPP_IMAGE_TEMPLATE` defaults to the same `c{version}` tag;
   `CORNMARK_CODE_PROJECT_CPP_VERSION` should match the C version).
   C++ submissions compile every `.cpp`/`.cc`/`.cxx`/`.c++`/`.C` source
   with `g++ -std=gnu++20` into `/work/build` objects in the compile
   stage (same `main`-renaming scheme as C) and support **no external
   packages** — the `dependencies.txt` manifest is rejected at
   validation, same as C (ADR 0062). `unit_test` cases are ordinary
   C++ GoogleTest sources (no `extern "C"` needed); function tests use
   the shared Python-literal argument format with an extended subset:
   `std::string` (by value or `const &`), `const T &`, `bool`, the C++
   integer types, `float`/`double`, and `char *`/`const char *` —
   including per-case **overload resolution** across same-name
   definitions. Mutable references, namespaces, classes/templates, and
   other constructs outside the subset report `unsupported_signature`.

   **JavaScript:** `backend/sandbox.javascript.Dockerfile` (official
   `node:<major>-bookworm-slim` + python3 for the trusted harness
   control plane; `node:test` is built in so unit tests need no
   framework install) builds `cornmark-runner-sandbox:js<ver>` via
   `RUNNER_JAVASCRIPT_IMAGE_TEMPLATE` (default `js{version}`); set
   `SANDBOX_DOCKERFILE` + `SANDBOX_IMAGE`/`RUNNER_JAVASCRIPT_IMAGE_TEMPLATE`
   together when building it through the Compose `sandbox-image`
   target. The Dockerfile's `NODE_VERSION` must match
   `CORNMARK_CODE_PROJECT_JAVASCRIPT_VERSION` (default `"22"`, the
   active LTS line). JavaScript submissions run interpreted — there is
   no compile stage — and resolve `name[@range]` npm specs through the
   same allowlisting proxy (`registry.npmjs.org` is included in the
   `RUNNER_PACKAGE_ALLOWED_HOSTS` default for this reason, ADR 0088).
   Per-run deps install into `/work/node_modules`; env-image deps are
   built into `/opt/cornmark-node` and exposed via a committed
   `/node_modules` symlink, so student-added packages shadow
   instructor-mandated ones exactly like pip's layering. Both CommonJS
   and ESM student code are supported — `.js` module format follows
   the nearest `package.json` `"type"` field, which a student ZIP may
   itself carry. `unit_test` cases are `.mjs` sources run under
   `node:test` (import student modules via `../src/...` relative
   paths); function tests use the shared Python-literal argument
   format with dict→plain-object, tuple→array-subclass, and
   `Uint8Array`↔bytes mappings (ADR 0088).

   **TypeScript:** `backend/sandbox.typescript.Dockerfile` (official
   `node:<major>-bookworm-slim` + the pinned `typescript` compiler
   installed under `/opt/cornmark-ts` + python3 for the trusted harness
   control plane) builds `cornmark-runner-sandbox:ts<ver>` via
   `RUNNER_TYPESCRIPT_IMAGE_TEMPLATE` (default `ts{version}`); set
   `SANDBOX_DOCKERFILE` + `SANDBOX_IMAGE`/`RUNNER_TYPESCRIPT_IMAGE_TEMPLATE`
   together when building it through the Compose `sandbox-image`
   target. The Dockerfile's `NODE_VERSION` must match
   `CORNMARK_CODE_PROJECT_TYPESCRIPT_VERSION` (default `"22"`); the
   `TYPESCRIPT_VERSION` build arg pins the compiler. Unlike JavaScript
   there **is** a compile stage: the service mounts `src` read-only at
   `/work/src` and `build` read-write at `/work/build` and runs the
   trusted `tsharness/compile.mjs` under `node` — per-file
   `ts.transpileModule` (ES2022 target; `.mts`→`.mjs` ESM,
   `.cts`→`.cjs` CJS, `.ts` module kind from the nearest
   `package.json` `"type"`, exactly Node's rule) with no type-checking,
   copying non-TS files (including `.js` helpers and `package.json`)
   verbatim and skipping `node_modules`/`*.d.ts`; the compiled tree is
   then mounted read-only into the exec stage where the JS harness
   control plane runs against `/work/build` (`build_dir` in the spec).
   Type errors are never diagnosed — transpile-only emit — so
   `compile_error` only covers harness-level failures (unreadable or
   oversized trees, or output-path collisions such as `foo.ts` +
   `foo.js` both emitting `foo.js`), never student syntax (ADR 0090).
   Source membership requires at least one `.ts`/`.mts`/`.cts` file —
   no `.tsx`, and `.d.ts` files are never runnable source or
   entrypoints — though `.js`/`.mjs`/`.cjs` helpers and `.js`
   entrypoints are legal in mixed submissions; dependencies reuse the
   JavaScript `dependencies.txt` `name[@range]` npm policy via
   `cornmark_runner/jsdeps`, and `unit_test`/`function` targets are
   discovered by scanning the *sources* (CJS emit would lose
   `export default <ident>` names; `export =` whole-module exports are
   not discoverable) while execution resolves the compiled tree —
   instructor tests keep the `../src/…` import convention (emitted
   extension, or the TS source extension which `compile.mjs test`
   maps), rewritten to `../build/…`.
   **Racket:** `backend/sandbox.racket.Dockerfile` (official
   `racket/racket:<ver>-full` — the `-full` variant is required for
   `raco make`/`raco pkg`; python3 for the trusted harness control
   plane) builds `cornmark-runner-sandbox:racket<ver>` via
   `RUNNER_RACKET_IMAGE_TEMPLATE` (default `racket{version}`); set
   `SANDBOX_DOCKERFILE` + `SANDBOX_IMAGE`/`RUNNER_RACKET_IMAGE_TEMPLATE`
   together when building it through the Compose `sandbox-image`
   target. `CORNMARK_CODE_PROJECT_RACKET_VERSION` (default `9.3`) is
   recorded into published `ProjectVersion` snapshots. Racket
   submissions compile with `raco make` over a writable `/work/build`
   copy in the compile stage; `dependencies.txt` lines are catalog
   package names with optional `:<40-or-64-hex-checksum>` pins resolved
   by `raco pkg install` through the same allowlisting proxy —
   `pkgs.racket-lang.org`, `download.racket-lang.org`,
   `mirror.racket-lang.org`, and `github.com` are in the
   `RUNNER_PACKAGE_ALLOWED_HOSTS` default because catalog entries
   resolve to git checkouts on GitHub (ADR 0093).
   `unit_test` cases are rackunit modules reporting per-check
   `passed`/`failed`/`error` cases (rackunit has no skip exception); `test-suite` forms are
   lazy and do not run. Function tests resolve top-level module
   bindings (no `provide` required) and map the shared Python-literal
   arguments onto Racket values (dicts → immutable hashes, `null` → `'()`,
   `true` → `#t`, complex → `make-rectangular`). CLI tests run
   `racket <file.rkt> <args>` with `(module+ main ...)` discovery when
   the spec omits `entrypoint`. Note the upstream `racket/racket` image
   publishes **linux/amd64 only** — arm64 hosts cannot run it (and
   amd64-under-Rosetta fails in Racket's boot loader), so Racket code
   projects require an amd64 runner host or a locally built arm64
   variant image via `RUNNER_RACKET_IMAGE_TEMPLATE`.

   **Haskell:** `backend/sandbox.haskell.Dockerfile` (GHC/cabal-install
   toolchain symlinked into `/opt/cornmark-haskell/bin`, python3 for the
   trusted harness control plane) builds
   `cornmark-runner-sandbox:haskell<ver>` via `RUNNER_HASKELL_IMAGE_TEMPLATE`
   (default `haskell{version}`); set `SANDBOX_DOCKERFILE` +
   `SANDBOX_IMAGE`/`RUNNER_HASKELL_IMAGE_TEMPLATE` together when building
   it through the Compose `sandbox-image` target.
   `CORNMARK_CODE_PROJECT_HASKELL_VERSION` (default `9.12.4`) is the
   app-side pin recorded into published snapshots. Haskell submissions
   have **no service compile stage**: `haskell_harness.py` compiles a
   generated `Main` wrapper per CLI case set, per function worker, and
   per HUnit suite inside the same bounded container. Dependencies are
   Hackage `name`/`name==version` specs in `dependencies.txt`; cabal
   resolves them through the allowlisting proxy
   (`hackage.haskell.org` is in the default allowed hosts) into a Cabal
   package environment. Because package environments cannot be layered
   onto the committed env image, run payloads carry the merged
   instructor+student requirement set and the runner resolves all of it
   per attempt (ADR 0092). `unit_test` sources define
   `cornmarkTests :: Test` (HUnit) and report per-case `CMCASE` lines;
   function tests use the shared Python-literal argument format encoded
   through aeson tagged JSON. **Resource note:** a cold Hackage
   resolution (first publish env-build, or any run before the env
   image exists) compiles dozens of GHC packages — observed to exceed
   the default `RUNNER_MEMORY=512m` (parallel `$ncpus` jobs are capped
   at `-j2`, but even serial GHC builds of e.g. `vector`/`primitive`
   need >512 MB) and the global `RUNNER_PACKAGE_TIMEOUT_SECONDS=600`.
   The runner therefore gives Haskell separate bounded defaults:
   `RUNNER_HASKELL_MEMORY=2g` and
   `RUNNER_HASKELL_PACKAGE_TIMEOUT_SECONDS=1800`. Operators may tune
   those variables without loosening the global limits for other
   languages, and should prefer the publish-time env image so attempts
   reuse the seeded Cabal store instead of recompiling. The package
   timeout is per-attempt only; first-publish env builds remain governed
   by `RUNNER_ENV_BUILD_TIMEOUT_SECONDS`. **Migration note:** Haskell
   now ignores the global `RUNNER_MEMORY`/`RUNNER_PACKAGE_TIMEOUT_SECONDS`
   knobs, so deployments that previously raised those globals for
   Haskell must move the values to the Haskell-specific variables.

   **Prolog:** `backend/sandbox.prolog.Dockerfile` (Debian trixie
   `swi-prolog` + python3 for the trusted harness control plane) builds
   `cornmark-runner-sandbox:prolog<ver>` via `RUNNER_PROLOG_IMAGE_TEMPLATE`
   (default `prolog{version}`); set `SANDBOX_DOCKERFILE` +
   `SANDBOX_IMAGE`/`RUNNER_PROLOG_IMAGE_TEMPLATE` together when building
   it through the Compose `sandbox-image` target.
   `CORNMARK_CODE_PROJECT_PROLOG_VERSION` selects the SWI-Prolog major
   (`9` on trixie). Prolog has **no compile stage and no packages** —
   `dependencies.txt` is rejected at validation (ADR 0094). Function
   tests target `name/arity` predicates with raw Prolog term arguments;
   `unit_test` cases are plunit sources run through the in-sandbox
   `prolog_driver.pl` control plane; CLI cases run
   `swipl -q -s <entrypoint> -- <argv>`.

   **Go:** `backend/sandbox.go.Dockerfile` (`golang:<ver>-bookworm` +
   python3 for the trusted harness control plane, plus the baked
   `goindex` AST indexer at `/opt/cornmark-goindex`) builds
   `cornmark-runner-sandbox:go<ver>` via `RUNNER_GO_IMAGE_TEMPLATE`
   (default `go{version}`); set `SANDBOX_DOCKERFILE` +
   `SANDBOX_IMAGE`/`RUNNER_GO_IMAGE_TEMPLATE` together when building it
   through the Compose `sandbox-image` target.
   `CORNMARK_CODE_PROJECT_GO_VERSION` selects the Go `MAJOR.MINOR`
   (default `1.25`). `dependencies.txt` holds pinned
   `module/path@version` specs resolved through `proxy.golang.org` +
   `sum.golang.org` (both in the `RUNNER_PACKAGE_ALLOWED_HOSTS`
   default). Submissions are materialized into a generated module by
   `goenv.py` (student `go.mod`/`go.sum`/`_test.go` stripped), compiled
   with `go build ./...`, and graded by `go_harness.py` driving `go
   test`/`go build` subprocesses (ADR 0106). Env images store the module
   cache and instructor manifest under `/opt/cornmark-go` so
   `docker commit` captures them.
   **Rust:** `backend/sandbox.rust.Dockerfile` (official
   `rust:<ver>-slim-bookworm` toolchain + python3/gcc/ca-certificates
   for the trusted harness control plane) builds
   `cornmark-runner-sandbox:rust<ver>` via `RUNNER_RUST_IMAGE_TEMPLATE`
   (default `rust{version}`); set `SANDBOX_DOCKERFILE` +
   `SANDBOX_IMAGE`/`RUNNER_RUST_IMAGE_TEMPLATE` together when building
   it through the Compose `sandbox-image` target.
   `CORNMARK_CODE_PROJECT_RUST_VERSION` (default `1.85.0`) is the
   app-side pin recorded into published snapshots.
   `RUNNER_RUST_MEMORY` (default `4g`) raises the per-container memory
   bound for Rust stages — `rustc`/linking exceed the global
   `RUNNER_MEMORY` default. Rust has **no compile stage**: the harness
   generates a Cargo project per run (`cornmark_lib.rs` with `#[path]`
   modules over the flat `.rs` archive, `include!`-based worker bins
   under `src/bin/`, std-only tagged-JSON codec — no serde_json dep).
   Dependencies are Cargo manifest entries in `dependencies.txt`
   (name/version/features/default-features only — no git/path/registry
   sources); the package stage fetches them through the allowlisting
   proxy (`index.crates.io`/`static.crates.io` are in the default
   allowed hosts) into `CARGO_HOME=/work/home/cargo` with
   `CARGO_TARGET_DIR=/work/home/target`, and builds run `--offline`
   afterwards. Because Cargo needs a writable home even with zero
   dependencies, `RustRuntime.requires_package_stage()` returns `True`
   so the stage always runs and seeds `/work/home` (ADR 0108).
   `unit_test` sources are `#[test]` integration tests linked against
   the generated `cornmark_student` library (items under test must be
   `pub`); function tests target `name` or `module::name` with
   scalar/`String`/`Vec` arguments through the shared literal contract.

   **Swift:** `backend/sandbox.swift.Dockerfile` (official
   `swift:<ver>-noble` toolchain — `swiftc` + XCTest — plus python3 for
   the trusted harness control plane) builds
   `cornmark-runner-sandbox:swift<ver>` via
   `RUNNER_SWIFT_IMAGE_TEMPLATE` (default `swift{version}`); set
   `SANDBOX_DOCKERFILE` + `SANDBOX_IMAGE`/`RUNNER_SWIFT_IMAGE_TEMPLATE`
   together when building it through the Compose `sandbox-image`
   target. `CORNMARK_CODE_PROJECT_SWIFT_VERSION` selects the toolchain
   (`6.4` tracks the 6.4.x patch line; pin `6.4.3` for an exact
   release). Swift has **no packages** — `dependencies.txt` is rejected
   at validation (ADR 0107). A whole-module `swiftc -typecheck` compile
   stage reports `compile_error` early; the harness then compiles
   per-test binaries inside the execution container: function workers
   (generated `@main` drivers + `swift_support.swift` tagged-JSON
   codec), XCTest bundles (generated `XCTMain` runner), and CLI
   executables. Function/unit compiles run with `-parse-as-library`,
   so `main.swift` top-level code is rejected there — `@main` entry
   types are supported (the attribute is neutralized for library
   compiles). The Swift sandbox image is several GB; expect the first
   pull/build to be slow.

   **Supported Python version:** `CORNMARK_CODE_PROJECT_PYTHON_VERSION`
   (default `3.13`) is recorded into each published `ProjectVersion`
   snapshot and sent with every run request; the runner resolves the
   image as `RUNNER_IMAGE_TEMPLATE.format(version=...)`. Change the
   app-side version only together with a matching sandbox image build —
   attempts pinned to older snapshots keep requesting their recorded
   version, so keep old image tags available while those versions can
   still be regraded.

   **Non-native architectures (dev-only):** the Compose `sandbox-image`
   target accepts `SANDBOX_PLATFORM` (passed to the build as
   `--platform`) and `SANDBOX_TAG_SUFFIX` (tag suffix, e.g. `-amd64`);
   the tag's Python version always comes from
   `CORNMARK_CODE_PROJECT_PYTHON_VERSION`, the same setting stamped into
   `ProjectVersion` snapshots, and `SANDBOX_IMAGE` remains a full-tag
   override escape hatch. The intended use is Apple Silicon Docker
   Desktop building `linux/amd64` sandbox images under Rosetta
   emulation so packages that only publish `manylinux_x86_64` wheels
   resolve — set `SANDBOX_PLATFORM` and `SANDBOX_TAG_SUFFIX` together;
   the runner's `RUNNER_IMAGE_TEMPLATE` default folds in the same
   suffix automatically (`RUNNER_IMAGE_TEMPLATE`/`SANDBOX_IMAGE` remain
   full-override escape hatches). This path requires
   the dev-only `RUNNER_ALLOW_RUNC` exception below (gVisor cannot run
   the emulated arch) and is never appropriate for a real deployment —
   see DEVELOPMENT.md "Code runner on macOS".
3. The `runner-pkg` Compose network is `internal: true` — package-install
   containers have **no external route** and can reach exactly one peer:
   the `runner-proxy` service, an allowlisting HTTP/CONNECT proxy
   (`RUNNER_PACKAGE_ALLOWED_HOSTS`, default `pypi.org,files.pythonhosted.org,repo.maven.apache.org,repo1.maven.org,registry.npmjs.org,hackage.haskell.org,pkgs.racket-lang.org,download.racket-lang.org,mirror.racket-lang.org,github.com,proxy.golang.org,sum.golang.org`,
   ports 80/443 only, `RUNNER_PACKAGE_INDEX_URL` pinned). The proxy is a
   separate container precisely so hostile package-build code on
   `runner-pkg` can never reach the runner's `/v1/runs` API — the `runner`
   service itself is deliberately not attached to `runner-pkg`.

   gVisor cannot reach Docker's embedded DNS server (`127.0.0.11`) on
   user-defined networks, so package-install containers must not rely on
   service-name resolution for the proxy hop. The runner resolves
   `RUNNER_PROXY_HOST` to the matching endpoint's IPv4 address through
   the Engine API for each install/build; keep it configured as the
   Compose service name/alias (`runner-proxy`) rather than a hard-coded
   IP so proxy restarts are picked up automatically.

   Install containers join the package network **by Docker network
   name** (`RUNNER_PACKAGE_NETWORK`, default `cornmark-runner-pkg`),
   resolved by the Docker daemon — not by Compose service DNS. The
   shipped `docker-compose.yml` pins the network's real name to
   `cornmark-runner-pkg` via `name:` so the default works regardless of
   the checkout directory; a Compose network without an explicit
   `name:` would be `<project>_runner-pkg` and installs would fail.
   For a co-located (non-Compose) deployment create the network
   yourself (`docker network create --internal cornmark-runner-pkg`,
   as `.github/workflows/runner-live.yml` does) or set
   `RUNNER_PACKAGE_NETWORK` to the name you created. The proxy can also
   run in-process inside `cornmark_runner.server` (it starts one
   automatically when the allowlist is non-empty); the Compose stack
   instead uses the dedicated `runner-proxy` service so untrusted build
   code on `runner-pkg` can never reach the `/v1/runs` API. For a
   remote-runner deployment keep the runner's HTTP port firewalled
   from the package network or require `RUNNER_AUTH_TOKEN`.
   Requirements lines that try to
   bypass the index (URLs, VCS, `-e`, `--index-url`, local paths) are
   rejected before install (`invalid_requirements`). Resolved versions
   are frozen via `pip freeze` and returned for reproducible regrading.
4. `RUNNER_WORK_DIR` must be a host path mounted into the `runner`
   container at the **identical** path (Compose does this). The Docker
   daemon resolves bind-mount sources on the host, so per-request
   workspaces created by the runner must live under a directory the
   daemon can see; the default `/var/lib/cornmark/runner-work` works on
   Linux hosts, while Docker Desktop operators should point
   `RUNNER_WORK_DIR` at a shared location (e.g. under `/tmp` or
   `/Users`). Leaving it unset is only correct when running
   `cornmark_runner.server` directly on the Docker host.

### Configuration

App side (`web`/`worker`/`runner-worker`): `CORNMARK_CODE_RUNNER_URL`
(default `http://runner:8080`), `CORNMARK_CODE_RUNNER_TOKEN` (optional
shared bearer; set `RUNNER_AUTH_TOKEN` on the runner to the same value —
required for any remotely reachable runner),
`CORNMARK_CODE_RUNNER_TIMEOUT_SECONDS` (must exceed
`RUNNER_MAX_RUN_SECONDS` plus the applicable package-stage bound —
normally `RUNNER_PACKAGE_TIMEOUT_SECONDS`, or
`RUNNER_HASKELL_PACKAGE_TIMEOUT_SECONDS` for Haskell).

Runner side (`RUNNER_*`, see `.env.example`): `RUNNER_WORK_DIR`
(host-visible workspace root, see prerequisite 4), concurrency
(`RUNNER_MAX_CONCURRENT`), per-container CPU/memory/PID/tmpfs bounds,
wall-clock limits for the package stage and whole execution,
per-test timeout cap, output/archive byte caps, proxy allowlist. The
execution container additionally gets `--network none`, read-only
rootfs, `no-new-privileges`, all capabilities dropped, and tmpfs-only
scratch; expected outputs/matcher expressions never enter the sandbox
(the spec is sanitized service-side and deleted by the harness before
student code runs).

Every `/v1/runs` request also leaves a bounded staff-debug record at
`RUNNER_WORK_DIR/debug/<request_id>/` (`record.json` plus per-stage
`<stage>.stdout.log`/`<stage>.stderr.log` files, each capped at 64
KiB): request metadata, per-container exit codes/timing/runtime, a
Docker inspect subset, resolved requirements, and the final
status/error — captured on success and failure alike, including runs
that never reached a container. The app surfaces it through
`GET /api/v1/courses/{cid}/code-projects/{pid}/attempts/{aid}/debug/`
(same instructor+TA scoping as attempt detail) on the attempt page's
Debug button; the runner keys records by `request_id` (`attempt-<pk>`),
so retries/regrades overwrite the previous record. Records may contain
student code output — treat them like source archives. Retention is
bounded: entries older than `RUNNER_DEBUG_RETENTION_SECONDS` (default
24h) are deleted on each write, and at most `RUNNER_DEBUG_MAX_RECORDS`
(default 200) are kept; non-positive values disable that bound. A runner
restart preserves records (they live on the host work dir); wiping
`RUNNER_WORK_DIR` removes them.

### Prebuilt environment images (ADR 0044)

Each published `ProjectVersion` gets a derived sandbox image
`<RUNNER_ENV_IMAGE_PREFIX>:py<ver>-<hash>` (default prefix
`cornmark-runner-env`) containing the version's instructor
`required_packages` plus the pinned pytest. The tag hash covers the
Python version, the validated requirement lines, the pytest pin, and
the base image's content ID — a sandbox-image rebuild (harness fix,
Python bump) produces new tags and forces env rebuilds. The app
enqueues a `projects.env_build` job on publish and lazily on the
first attempt;
the runner installs the requirements inside the same gVisor +
internal package network + proxy isolation as per-attempt installs,
then `docker commit`s the layer (`POST /v1/environments`, idempotent
on the content-hash tag). Attempts send `environment_image` and only
install *student-added* requirements into a `--system-site-packages`
venv — or skip the package stage entirely when the student adds
nothing. A version whose build has not finished (or recorded
`failed`) fails attempts as `dependency_resolution` (refunded,
staff-retryable); there is no silent per-attempt fallback.

Env builds and prunes are capped by `RUNNER_ENV_MAX_CONCURRENT`
(default 1) independent of the run semaphore — excess requests get
`503 busy` and are retried by the app's lazy/publish triggers.
`CORNMARK_CODE_RUNNER_ENV_BUILD_TIMEOUT_SECONDS` (default 1900) is the
app-side HTTP timeout for build calls and must exceed
`RUNNER_ENV_BUILD_TIMEOUT_SECONDS`.

Transient build failures never mark a version `failed`: runner 503s
(`busy`, `build_timeout`, `sandbox_unavailable`, `infrastructure`)
fail the job item retryable, and the `projects.sweep_env_builds` beat
task (every 5 minutes) re-enqueues builds for every live version
still lacking an image — this is also what lands regrades that were
deferred while the image built. Only contract-level rejections
(`invalid_requirements`, `dependency_resolution`) record `failed`,
which parks attempts/regrades until the instructor republishes.

Versions published before this feature shipped have no environment
record; run `manage.py build_project_environments` once after deploy
to enqueue builds for every live version lacking an image instead of
letting each version's first attempt absorb one refunded failure.

**Security note:** the build container is the one place package code
runs as root with a writable rootfs (required for `docker commit` to
capture the layer). It stays inside the same gVisor/network/proxy/
resource isolation, and its inputs are instructor-supplied,
policy-validated, index-only requirements. Execution containers are
unchanged (nobody + read-only rootfs + `--network none`).

`projects.env_prune` jobs (enqueued after each successful build) call
`POST /v1/environments/prune` to delete env images no live version
references — the keep-set covers active versions plus versions pinned
by pending or refunded-failed attempts. The runner additionally never
prunes images younger than `RUNNER_ENV_PRUNE_GRACE_SECONDS` (default
3600) to close the commit→record race. `RUNNER_ENV_BUILD_TIMEOUT_SECONDS`
(default 1800) bounds a single build. If the runner host loses images
(e.g. `docker image prune`), the next run reporting
`image_unavailable` resets the version's environment record and
rebuilds lazily.

### Health and failure taxonomy

`GET http://runner:8080/healthz` (inside the Compose network) reports
`runtime_available`; `503`/`sandbox_unavailable` means runsc is missing
or Docker is unreachable — fix the host, never work around it. Contract
errors are data (`{"status": "error", "error": {"code": ...}}`):
`invalid_source`, `invalid_requirements`, `dependency_resolution`,
`execution_timeout`, per-test `passed`/`failed`/`error`. Transport-level
unavailability surfaces to app workers as `RunnerUnavailable`
(retryable flag set) so infrastructure failures never consume student
attempts — that classification is wired by the P16 job layer (see
"Incident recovery" for what actually happens next).

### Queues, concurrency, and capacity

Heavy PDF/OCR job triggers stay on the single-concurrency `heavy-worker`.
That Celery concurrency value bounds independent heavy jobs; it is not
the per-run parallelism contract. Answer grouping is the one current
kind opted into intra-job parallelism: `CORNMARK_GROUPING_ITEM_PARALLELISM`
(default 4, registry maximum 8) bounds concurrent answer items inside a
single grouping job. Every concurrent answer can spawn its own bounded
render/OCR/mark subprocesses, so size hosts for roughly that multiple of
the per-sandbox CPU/memory working set and lower the setting on small
hosts. Raising heavy-worker Celery concurrency instead would let
independent heavy jobs overlap and can starve the queue; do not use it
as the grouping tuning knob.

Code-project execution is isolated from routine and heavy work at
three levels:

- **Celery queue:** `jobs.run_job_runner` publishes attempt-run and
  publish-regrade jobs to the dedicated `runner` queue, consumed only
  by `runner-worker` (`celery -Q runner`, `--concurrency=2` in the
  shipped Compose file). Long sandbox waits cannot starve `sync` or
  `heavy` work, and routine jobs cannot starve executions. Scale
  executions by adding `runner-worker` replicas or raising its
  `--concurrency`; keep `worker`/`job-worker`/`heavy-worker`/`extract-worker`/`beat` counts as §1.
- **Runner semaphore:** `RUNNER_MAX_CONCURRENT` (default 2) bounds
  simultaneous `/v1/runs` executions inside the runner process; excess
  requests get `503 busy`, which the app classifies as a retryable
  infrastructure failure (below). Raise it only with the host's
  CPU/memory headroom for `RUNNER_MAX_CONCURRENT × (RUNNER_CPU,
  RUNNER_MEMORY)` plus package-stage venv disk under `RUNNER_WORK_DIR`.
  Rust/Haskell per-language memory overrides can exceed `RUNNER_MEMORY`,
  so size headroom from the largest enabled language bound.
- **Per-container bounds:** each sandbox gets `RUNNER_CPU`,
  `RUNNER_MEMORY`, `RUNNER_PIDS`, `RUNNER_TMPFS_SIZE` (+
  `RUNNER_JT_TMPFS_SIZE` for pytest scratch); the package-install
  stage uses the larger, executable `RUNNER_PACKAGE_TMPFS_SIZE`
  scratch because pip stages downloads and build-isolation overlays
  under `TMPDIR` and must `dlopen` build backends (Docker tmpfs
  defaults to `noexec`, which `runc` enforces); the exec stage's
  `/work/jt` tmpfs is likewise `exec` because compiled-language
  harnesses (C/C++/Haskell) link and run test binaries from it —
  `/tmp` there stays `noexec`; wall clocks are
  `RUNNER_PACKAGE_TIMEOUT_SECONDS` (install stage; Haskell uses
  `RUNNER_HASKELL_PACKAGE_TIMEOUT_SECONDS`) and
  `RUNNER_MAX_RUN_SECONDS` (whole execution), with
  `RUNNER_MAX_TEST_TIMEOUT_SECONDS` capping each test and
  `RUNNER_MAX_OUTPUT_BYTES`/`RUNNER_MAX_ARCHIVE_BYTES` bounding
  payloads. Keep `CORNMARK_CODE_RUNNER_TIMEOUT_SECONDS` greater than
  `RUNNER_MAX_RUN_SECONDS` plus the applicable package-stage bound or
  the app gives up before the runner's own limits fire.

### Artifact retention and cleanup

- **Runner workspaces:** each `/v1/runs` request gets a fresh
  `cornmark-run-*` directory under `RUNNER_WORK_DIR` (source archive,
  requirements, optional `venv`, sanitized `spec.json`); the service
  deletes it in a `finally` after every request — success or failure.
  Contents are student code plus installed packages and are never
  archived. A runner *process* crash (SIGKILL) can orphan a workspace
  and leave its `cornmark-pkg-*`/`cornmark-exec-*` containers running
  (they are resource-capped but have no self-imposed wall clock — the
  runner normally enforces it). On runner restart or host reboot,
  sweep leftovers: `docker ps -a --filter name=cornmark-` and remove
  stale `cornmark-pkg-*`/`cornmark-exec-*` containers, and delete
  `cornmark-run-*` directories under `RUNNER_WORK_DIR` older than the
  longest possible run (`RUNNER_MAX_RUN_SECONDS` plus the longest
  configured per-language package-stage bound). There is no automatic
  sweeper.
  The sibling `debug/` tree holds bounded staff-debug records (above);
  it self-prunes by age/count on write, but a crashed-then-abandoned
  runner still leaves whatever the last write retained — delete
  `debug/` alongside stale workspaces if a full wipe is needed.
- **Submission archives:** the canonical ZIP of each accepted attempt
  lives in private storage (`projects/<project>/submissions/<uuid>.zip`)
  keyed by `CodeAttempt.archive_object_key`; it is immutable and
  required for source viewing, regrades, and audit — retained like
  every other academic record (§9).
- **Test-run payloads:** per-test results are bounded inline in
  `TestRun.details`; payloads over 32 KiB are offloaded to private
  storage (`projects/…/runs/<test_ref>.json`) and served only through
  the staff-only run-output endpoint. Both key kinds are covered by
  `cleanup_private_files`' referenced-key protection and by the §6
  backup pair — no separate runner-side retention exists or is needed.

### Incident recovery

- **Runner service down / unreachable / unhealthy:** `runner-worker`
  jobs fail their item; `RunnerClient` raises `RunnerUnavailable` for
  transport errors, non-200 health, and HTTP 503 (`busy`,
  `sandbox_unavailable`, `image_unavailable`, `infrastructure`). The
  attempt handler marks the attempt `failed` with
  `failure_kind=infrastructure` — it does **not** consume the
  student's attempt limit or cooldown, and the job item ends `FAILED`
  (there is no automatic retry of the attempt itself; staff can
  re-dispatch refunded failures via
  `POST .../attempts/<id>/retry/`). `dependency_resolution` failures
  are refunded the same way — environmental package faults (index
  outage, sandbox bug since fixed) can succeed on re-run — and are
  likewise staff-retryable; `invalid_source`/`student_runtime` remain
  consuming and non-retryable. Recovery: fix
  the runner (§11 prerequisites, `docker compose up -d runner
  runner-proxy`, check `docker logs runner`), then staff retries the
  attempt or the learner resubmits — both are free because refunded
  failures never count. Completed attempts keep their last good results; failed
  regrade items stay `FAILED` on their job and are re-driven by the
  next publish-triggered or manual (`POST .../regrade/`, TA-allowed)
  regrade once the runner answers — review approval and export stay
  blocked while `pending_regrade_attempts` is nonzero.
- **Runner host loss:** identical to §7 host-loss recovery — restore
  the host, `docker compose up -d`, then apply the stale
  container/workspace sweep above before accepting new runs.
- **Queue/worker loss:** `runner-worker` job wrappers use the same
  acknowledge-on-receipt policy as other application jobs (ADR 0148);
  killed in-flight items are not broker-redelivered, but stale claims
  are reclaimed after lease expiry through the beat sweeper
  (`jobs.sweep_dispatch`, 30 s), and `dispatch_pending` republishes
  jobs whose broker publish was lost. Duplicate deliveries are safe —
  attempt execution and `TestRun` persistence are idempotent.
- **runsc missing after host change:** every `/v1/runs` returns 503
  `sandbox_unavailable` → infrastructure failures as above; `/healthz`
  reports `runtime_available: false`. Reinstall/re-register runsc —
  never work around by pointing the app at a non-gVisor runtime.

### Separate-host topology

The same contract supports an operator-provisioned remote runner host:
run `cornmark_runner.server` there (e.g. the `runner` Compose service
published on a private interface or a VM), install runsc + build the
sandbox image on that host, set `RUNNER_AUTH_TOKEN`, and point
`CORNMARK_CODE_RUNNER_URL` at it. The package network/proxy topology is
unchanged — run `cornmark_runner.proxy` as a separate container on both
networks (the Compose `runner-proxy` service) and `cornmark_runner.server`
on the API host only.

### Live verification

`tests/runner/test_live.py` exercises the real gVisor boundary (runtime
registration, sandbox image, end-to-end evaluate, network denial,
wall-clock kill). `tests/runner/test_live_languages.py` parametrizes the
same `/v1/runs` `evaluate` path across every registered code-project
language (function, cli, and unit_test kinds each), skipping languages
whose sandbox image is not built and the amd64-only Racket image on
arm64 hosts. Both are skipped unless explicitly enabled and **cannot
run on macOS** (runsc is Linux-only):

```sh
RUNNER_LIVE=1 uv run pytest tests/runner/test_live.py tests/runner/test_live_languages.py -v
```

On a dev macOS host the documented `RUNNER_ALLOW_RUNC=1` fallback plus a
package proxy reachable as `RUNNER_PROXY_HOST` (the Compose `runner`
service uses `runner-proxy`; `.env` does not set it) is enough:

```sh
set -a; . .env; set +a
RUNNER_LIVE=1 RUNNER_ALLOW_RUNC=1 RUNNER_PROXY_HOST=runner-proxy \
  uv run pytest tests/runner/test_live_languages.py -v
```

When `SANDBOX_TAG_SUFFIX` is set (e.g. `-amd64` for the arm64 dev
images), the suite folds it into the `RUNNER_*_IMAGE_TEMPLATE` defaults
the same way `docker-compose.yml` does for the deployed runner. Run the
suites on the Linux deployment host after installing runsc and building
the sandbox images; record results in `docs/PROGRESS.md`. The remainder
of `tests/runner/` verifies contract validation, archive/requirements
policy, literal/matcher safety, harness execution semantics (real
subprocesses, no mocks), service orchestration against a scripted Docker
client, the package proxy allowlist, HTTP plumbing, and the app-side
client — all host-independent.
