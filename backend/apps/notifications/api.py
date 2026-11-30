"""Per-user notification preference API.

``GET``/``PATCH /api/v1/notifications/preferences/`` — every
authenticated user manages their own six email toggles (staff and
learner kinds; all default on). Unknown keys are rejected like other
strict serializers.
"""

from typing import Any, cast

from rest_framework import exceptions, serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.notifications import services


class _StrictSerializer(serializers.Serializer[dict[str, Any]]):
    """Reject unknown keys instead of silently dropping them (PLAN.md §3)."""

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if isinstance(data, dict):
            known = {
                name
                for name, field in self.fields.items()
                if not field.read_only and not field.write_only
            }
            unknown = sorted(set(data) - known)
            if unknown:
                raise exceptions.ValidationError({key: "Unsupported field." for key in unknown})
        return cast(dict[str, Any], super().to_internal_value(data))


class NotificationPreferencesSerializer(_StrictSerializer):
    """All six toggles; PATCH sends ``partial=True`` so subsets validate."""

    staff_join_request = serializers.BooleanField()
    staff_regrade_request = serializers.BooleanField()
    staff_grade_release = serializers.BooleanField()
    learner_assignment_open = serializers.BooleanField()
    learner_grade_release = serializers.BooleanField()
    learner_regrade_request = serializers.BooleanField()


class NotificationPreferencesView(APIView):
    """Read/update the caller's notification email toggles."""

    serializer_class = NotificationPreferencesSerializer

    def get(self, request: Request) -> Response:
        return Response(services.preferences_document(cast(User, request.user)))

    def patch(self, request: Request) -> Response:
        serializer = NotificationPreferencesSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        return Response(
            services.update_preferences(cast(User, request.user), data=serializer.validated_data)
        )
