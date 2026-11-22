# Gradely operations runbook

Deployment, upgrade, backup/restore, and ownership procedures for the
Docker Compose stack defined in `docker-compose.yml` (ADR 0008/0009/0013).
This document describes the **reference topology as shipped**; production
hardening deltas (TLS termination, assigned owners, backup schedule) are
called out explicitly and remain **production blockers until assigned**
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

**Schedule and targets — ASSIGN BEFORE PRODUCTION (blocker).** The
repository cannot choose these; the deployment owner must record:

| Item | Value | Owner |
|---|---|---|
| Backup schedule (e.g. daily `pg_dump` + nightly file-volume snapshot) | _TBD_ | _TBD_ |
| Recovery point objective (max data loss window) | _TBD_ | _TBD_ |
| Recovery time objective (max restore duration) | _TBD_ | _TBD_ |
| Backup storage location / encryption at rest | _TBD_ | _TBD_ |
| Restore-test cadence | _TBD_ (recommend quarterly minimum) | _TBD_ |

**Backup procedure (example, adjust to the assigned schedule):**

```sh
# Consistent-enough snapshot while the stack runs. The sh -c wrapper
# lets the db container expand its own POSTGRES_* env vars — the host
# shell does not have them (Compose reads .env, it does not export it).
docker compose exec db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  | gzip > gradely-db-$(date +%F).sql.gz
docker run --rm -v gradely_private-files:/data -v "$PWD":/backup alpine \
  tar czf /backup/gradely-files-$(date +%F).tar.gz -C /data .
```

For a fully consistent point-in-time backup, quiesce writes first
(`docker compose stop web worker heavy-worker beat`), snapshot, then
restart — schedule during low use.

**Restore procedure:**

```sh
docker compose stop web worker heavy-worker beat
# Database (same sh -c wrapper so the container expands POSTGRES_*):
gunzip -c gradely-db-YYYY-MM-DD.sql.gz | \
  docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
# Private files (into a fresh or emptied volume):
docker run --rm -v gradely_private-files:/data -v "$PWD":/backup alpine \
  sh -c 'rm -rf /data/* && tar xzf /backup/gradely-files-YYYY-MM-DD.tar.gz -C /data'
docker compose up -d
```

**Verification (required after every restore drill):** `manage.py check`,
log in as an instructor, open a course with submissions, load a private
PDF page and an identity crop endpoint (proves DB↔file integrity), check
`Job`/`JobItem` rows render in review, and confirm a grading result
loads with its append-only audit entries.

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
  `docker compose exec rabbitmq rabbitmqctl -p \
  "$RABBITMQ_DEFAULT_VHOST" change_password \
  "$RABBITMQ_DEFAULT_USER" '<new-password>'` (the password appears in
  shell history — clear it afterwards). Then update `.env` and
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

## 9. Retention, deletion, and audit ownership (ASSIGN BEFORE PRODUCTION)

Retention periods and accountable owners are **deployment decisions —
production is blocked until assigned** (PLAN.md §8). Proposed policy
areas the owner must decide:

| Data class | Current behaviour | Decision needed |
|---|---|---|
| Grading results + `GradingResultEntry` audit | Append-only by design; never deleted by the app | Retention period; whether export/archival is required |
| Submission versions, packets, identity crops, OCR reads | Immutable; preserved for provenance | Retention after course end / student request |
| Templates, scan batches, derived renders | Preserved while referenced by retained versions | Cleanup rules for unreferenced files |
| `Job`/`JobItem` history | Retained indefinitely | Purge window for terminal jobs |
| Sessions | Expire after `DJANGO_SESSION_COOKIE_AGE` (8 h) | Confirm acceptable |
| Private files | No automatic deletion exists | Who authorises deletion; audit of deletions |
| LMS connections | Owner-scoped; deleting refused while courses designated | Credential revocation procedure |

Deletion of any retained version, audit row, or private file requires an
explicit instructor/admin procedure — none exists today beyond the
demo-only `reset_demo` (debug+local-DB guarded). Implementing retention
enforcement is out of scope for this runbook; assign an owner to decide
whether a cleanup job is needed before go-live.

## 10. Production readiness checklist

Blockers that must be cleared before a production deployment:

- [ ] TLS reverse proxy configured; secure-cookie/SSL-redirect overrides removed (§3)
- [ ] `check --deploy` clean on the production host; W005/W021 decided
- [ ] `.env` secrets generated uniquely; `.env` never committed
- [ ] `GRADELY_LMS_TOKEN_KEY` + `GRADELY_LMS_ALLOWED_HOSTS` set if Canvas used
- [ ] Backup schedule, RPO/RTO, storage, and restore-test cadence **assigned** (§6)
- [ ] Retention/deletion/audit owners **assigned** (§9)
- [ ] One successful restore drill recorded (§6 verification)
- [ ] Worker/broker restart drill recorded (§7)
- [ ] Live Canvas read/passback verified per `docs/live-lms-verification.md`
      (release blocker from P09-06 while unexecuted)
- [ ] Workload measurements and release budgets recorded (P10-05)
- [ ] `GRADELY_DEMO_MODE` unset/false
