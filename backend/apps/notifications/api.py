"""Per-user notification preference API.

``GET``/``PATCH /api/v1/notifications/preferences/`` — every
authenticated user manages their own six email toggles (staff and
learner kinds; all default on). Unknown keys are rejected like other
strict serializers.
"""

from typing import Any, cast

from drf_spectacular.utils import extend_schema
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
    """Email toggles; PATCH sends ``partial=True`` so subsets validate."""

    staff_join_request = serializers.BooleanField()
    staff_regrade_request = serializers.BooleanField()
    staff_grade_release = serializers.BooleanField()
    learner_assignment_open = serializers.BooleanField()
    learner_grade_release = serializers.BooleanField()
    learner_regrade_request = serializers.BooleanField()
    learner_submission_receipt = serializers.BooleanField()
    learner_deadline_reminder = serializers.BooleanField()
    learner_digest_frequency = serializers.ChoiceField(choices=services.DIGEST_FREQUENCIES)


class NotificationAudiencesSerializer(serializers.Serializer[dict[str, bool]]):
    """Which notification audiences the caller can receive mail for."""

    staff = serializers.BooleanField(read_only=True)
    learner = serializers.BooleanField(read_only=True)


class NotificationPreferencesResponseSerializer(_StrictSerializer):
    """Preference document plus the caller's audience flags (read-only)."""

    staff_join_request = serializers.BooleanField(read_only=True)
    staff_regrade_request = serializers.BooleanField(read_only=True)
    staff_grade_release = serializers.BooleanField(read_only=True)
    learner_assignment_open = serializers.BooleanField(read_only=True)
    learner_grade_release = serializers.BooleanField(read_only=True)
    learner_regrade_request = serializers.BooleanField(read_only=True)
    learner_submission_receipt = serializers.BooleanField(read_only=True)
    learner_deadline_reminder = serializers.BooleanField(read_only=True)
    learner_digest_frequency = serializers.ChoiceField(
        choices=services.DIGEST_FREQUENCIES, read_only=True
    )
    audiences = NotificationAudiencesSerializer(read_only=True)


class NotificationPreferencesView(APIView):
    """Read/update the caller's notification email toggles."""

    serializer_class = NotificationPreferencesSerializer

    @extend_schema(responses=NotificationPreferencesResponseSerializer)
    def get(self, request: Request) -> Response:
        return Response(services.preferences_payload(cast(User, request.user)))

    @extend_schema(
        request=NotificationPreferencesSerializer,
        responses=NotificationPreferencesResponseSerializer,
    )
    def patch(self, request: Request) -> Response:
        serializer = NotificationPreferencesSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        user = cast(User, request.user)
        services.update_preferences(user, data=serializer.validated_data)
        return Response(services.preferences_payload(user))
