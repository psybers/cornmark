# syntax=docker/dockerfile:1
# Isolated code-runner control-plane service (P16-01, ADR 0039).
#
# Deliberately minimal: stdlib + httpx only. This image NEVER contains
# Django, application credentials, broker settings, or the database —
# the runner's only privileged resource is the Docker socket, which is
# used solely to launch gVisor-sandboxed containers and is never
# mounted into submissions.
#
# Build context is the repository root (same as backend/Dockerfile).

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
RUN pip install --no-cache-dir "httpx==0.28.1"

WORKDIR /app
COPY backend/cornmark_runner ./cornmark_runner
ENV PYTHONPATH=/app

EXPOSE 8080 8899
CMD ["python", "-m", "cornmark_runner.server"]
