"""OpenAPI schema helpers: shared error envelope component and responses.

The error envelope ``{code, detail, field_errors?, request_id}`` is part of
the API contract (ADR 0012). ``ErrorEnvelopeSerializer`` registers it as a
named component, and ``add_standard_error_responses`` attaches the standard
documented error codes to every operation so generated clients see them.
"""

from typing import Any

from rest_framework import serializers

_ERROR_ENVELOPE_SCHEMA_NAME = "ErrorEnvelope"

# Standard codes documented on every operation. Safe methods cannot produce
# body-validation/conflict/payload errors, so those codes are only attached
# to operations that accept a request body.
_SAFE_METHOD_ERROR_CODES = ("401", "403", "404", "429", "500")
_UNSAFE_METHOD_EXTRA_CODES = ("400", "409", "413")
_ALL_ERROR_CODES = _SAFE_METHOD_ERROR_CODES + _UNSAFE_METHOD_EXTRA_CODES

_ERROR_RESPONSE_DESCRIPTION = (
    "Standard CornMark error envelope: {code, detail, field_errors?, request_id}."
)


class ErrorEnvelopeSerializer(serializers.Serializer[Any]):
    code = serializers.CharField()
    detail = serializers.CharField()
    field_errors = serializers.DictField(
        child=serializers.ListField(child=serializers.CharField()),
        required=False,
    )
    request_id = serializers.CharField()


def _error_response() -> dict[str, Any]:
    return {
        "description": _ERROR_RESPONSE_DESCRIPTION,
        "content": {
            "application/json": {
                "schema": {"$ref": f"#/components/schemas/{_ERROR_ENVELOPE_SCHEMA_NAME}"}
            }
        },
    }


def add_standard_error_responses(
    result: dict[str, Any],
    generator: object,
    request: object,
    public: bool,
) -> dict[str, Any]:
    """drf-spectacular postprocessing hook: document standard error responses."""
    for path_key, path_item in result.get("paths", {}).items():
        if not isinstance(path_item, dict):
            continue
        for method, operation in path_item.items():
            if method.startswith("x-") or not isinstance(operation, dict):
                continue
            if method == "get" and str(path_key).startswith("/api/v1/learner/courses/"):
                parameters = operation.setdefault("parameters", [])
                if not any(
                    parameter.get("name") == "observed_enrollment"
                    for parameter in parameters
                    if isinstance(parameter, dict)
                ):
                    parameters.append(
                        {
                            "name": "observed_enrollment",
                            "in": "query",
                            "required": False,
                            "description": (
                                "Observer target enrollment ID. Authorized observers only; "
                                "the response is read-only delegated learner context (ADR 0137)."
                            ),
                            "schema": {"type": "integer", "minimum": 1},
                        }
                    )
            responses = operation.setdefault("responses", {})
            codes = (
                _ALL_ERROR_CODES
                if method
                in {
                    "post",
                    "put",
                    "patch",
                    "delete",
                }
                else _SAFE_METHOD_ERROR_CODES
            )
            for code in codes:
                responses.setdefault(code, _error_response())

    schemas = result.setdefault("components", {}).setdefault("schemas", {})
    schemas.setdefault(
        _ERROR_ENVELOPE_SCHEMA_NAME,
        {
            "type": "object",
            "properties": {
                "code": {"type": "string"},
                "detail": {"type": "string"},
                "field_errors": {
                    "type": "object",
                    "additionalProperties": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
                "request_id": {"type": "string"},
            },
            "required": ["code", "detail", "request_id"],
        },
    )
    return result
