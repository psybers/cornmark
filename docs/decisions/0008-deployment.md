# ADR 0008: Self-managed Docker Compose deployment

- Status: Accepted for implementation planning; implementation not yet verified.
- Source: [PLAN.md](../../PLAN.md), sections 2–4 and 6–8; established user decisions reflected there.
- Affected phases: 0, 10.
- Supersedes: None.
- Superseded by: None.

## Context and problem

CornMark needs a reproducible deployment for the application, worker, database, and private student files.

## Options considered

The discussion presented a self-managed Docker server, managed cloud hosting, and a local pilot. The user selected a self-managed server using Docker Compose.

## Decision

Deploy built React assets through a same-origin reverse proxy with Django web, Celery workers, RabbitMQ, PostgreSQL, and persistent private volumes using Docker Compose.

## Rationale

This is the user’s confirmed hosting preference and the plan’s initial deployment topology.

## Consequences and tradeoffs

The operator owns TLS/proxy configuration, upgrades, limits, persistence, backups, restore verification, retention, and secrets. Specific reverse-proxy/web-server implementations and operating policies remain open; no managed hosting provider is selected.


See [ADR 0009](0009-celery-rabbitmq.md) for background execution and broker responsibilities.
