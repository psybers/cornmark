# syntax=docker/dockerfile:1
# Reference application image: builds the React frontend, installs the
# locked Python dependencies, and serves Django + static assets same-origin.
# Build context is the repository root so both frontend/ and backend/ are
# available (see docker-compose.yml).

FROM node:22-alpine AS frontend
WORKDIR /build/frontend
RUN corepack enable
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
# frontend/src/assets/logo.svg symlinks to docs/logo.svg (README logo source).
COPY docs/logo.svg /build/docs/logo.svg
RUN pnpm build

FROM python:3.13-slim AS backend
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy
RUN pip install --no-cache-dir "uv==0.13.0"

WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev
COPY backend/ ./
COPY --from=frontend /build/frontend/dist /app/frontend-dist
# Software version stamp (ADR 0134): compose passes CORNMARK_VERSION as a
# build arg (git describe output); "dev" when unstamped.
ARG CORNMARK_VERSION=dev
ENV DJANGO_FRONTEND_DIST=/app/frontend-dist \
    PATH="/app/backend/.venv/bin:$PATH" \
    CORNMARK_VERSION=${CORNMARK_VERSION}


EXPOSE 8000
# Collect static assets (WhiteNoise) then serve Django. The worker service
# reuses this image with a different command.
CMD ["sh", "-c", "python manage.py collectstatic --no-input && gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers 2"]
