"""Request ID middleware.

Assigns a unique ID to every request, exposes it on ``request.id`` for the
error envelope, and returns it in the ``X-Request-ID`` response header.
"""

import uuid
from collections.abc import Callable
from typing import Any, cast

from django.http import HttpRequest, HttpResponse


class RequestIDMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        request_id = uuid.uuid4().hex
        cast(Any, request).id = request_id
        response = self.get_response(request)
        response["X-Request-ID"] = request_id
        return response
