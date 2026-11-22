"""Authorization audit: every API route must reject unauthenticated callers.

Walks ``config.api_urls.urlpatterns`` and issues an unauthenticated GET
against each concrete path. Session-authenticated endpoints must return
401 (``GradelySessionAuthentication`` supplies the authenticate header);
endpoints that are intentionally public are listed in ``PUBLIC_PATHS``
with their justification. This complements the per-app membership/role
tests — it proves no route was accidentally left unauthenticated when it
was added.
"""

import re
from typing import Any
from urllib.parse import urljoin

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import get_resolver
from django.urls.resolvers import RoutePattern

API_PREFIX = "/api/v1/"

# Intentionally unauthenticated endpoints (PLAN.md §4 / ADR 0003):
# - health: liveness probe, returns only {"status": "ok"}
# - auth/csrf: CSRF bootstrap required before login
# - auth/login: the login endpoint itself (throttled + CSRF-checked)
PUBLIC_PATHS = {
    "/api/v1/health/",
    "/api/v1/auth/csrf/",
    "/api/v1/auth/login/",
}

_PARAM_RE = re.compile(r"<(?:(?P<converter>[^:>]+):)?(?P<name>[^>]+)>")


def _concrete_path(route: str) -> str:
    """Substitute URL converters with dummy values for the audit request."""

    def repl(match: re.Match[str]) -> str:
        converter = match.group("converter") or "str"
        return "1" if converter == "int" else "audit"

    return _PARAM_RE.sub(repl, route)


def _api_routes() -> list[str]:
    """Every concrete /api/v1/ path reachable through the API urlconf."""
    resolver = get_resolver("config.api_urls")
    routes: list[str] = []

    def walk(patterns: Any, prefix: str) -> None:
        for pattern in patterns:
            if isinstance(pattern.pattern, RoutePattern):
                route = prefix + str(pattern.pattern)
                if pattern.callback is not None:
                    routes.append(_concrete_path(route))
            # URLResolver includes are not used under api_urls today;
            # recurse anyway so a future include cannot bypass the audit.
            patterns_attr = getattr(pattern, "url_patterns", None)
            if patterns_attr is not None:
                walk(list(patterns_attr), prefix + str(pattern.pattern))

    walk(list(resolver.url_patterns), "")
    return sorted(set(routes))


@pytest.fixture
def api_routes() -> list[str]:
    return _api_routes()


def test_urlconf_audit_covers_expected_surface(api_routes: list[str]) -> None:
    """Guard against the audit silently matching nothing."""
    assert len(api_routes) > 30, f"audit found suspiciously few routes: {api_routes}"


def test_every_api_route_rejects_unauthenticated_get(api_routes: list[str], client: Client) -> None:
    failures: list[tuple[str, int]] = []
    for route in api_routes:
        path = urljoin(API_PREFIX, route)
        if path in PUBLIC_PATHS:
            continue
        response = client.get(path)
        if response.status_code != 401:
            failures.append((path, response.status_code))
    assert not failures, (
        "API routes did not reject unauthenticated requests with 401: "
        + ", ".join(f"{p} -> {s}" for p, s in failures)
    )


# Authenticated-but-unrelated users: account endpoints legitimately
# respond to any logged-in user; member-scoped list endpoints return an
# empty page (they never leak other users' rows). Everything else must
# 404 — or 405 when the route is POST-only, since DRF rejects the method
# before view code runs (no data is returned either way; the mutation
# paths themselves are covered by the per-app role tests).
NON_MEMBER_OK_PATHS = {
    "/api/v1/auth/me/",
    "/api/v1/auth/logout/",  # POST-only; GET is 405 after auth
    "/api/v1/courses/",  # member-scoped list -> empty page
    "/api/v1/lms/connections/",  # owner-scoped list -> empty page
    "/api/v1/schema/",
    "/api/v1/schema/swagger/",
}
NON_MEMBER_OK_STATUSES = {404, 405}


@pytest.mark.django_db
def test_every_api_route_hides_data_from_non_members(api_routes: list[str], client: Client) -> None:
    user = get_user_model().objects.create_user(
        email="audit-nonmember@example.com", password="x" * 12
    )
    client.force_login(user)
    failures: list[tuple[str, int]] = []
    for route in api_routes:
        path = urljoin(API_PREFIX, route)
        if path in PUBLIC_PATHS or path in NON_MEMBER_OK_PATHS:
            continue
        response = client.get(path)
        if response.status_code not in NON_MEMBER_OK_STATUSES:
            failures.append((path, response.status_code))
    assert not failures, "API routes leaked data to non-members: " + ", ".join(
        f"{p} -> {s}" for p, s in failures
    )
