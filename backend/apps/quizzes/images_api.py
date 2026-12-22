"""Quiz image API (P26-02, ADR 0080).

- ``POST .../quizzes/<id>/images/`` — staff upload (multipart ``file``).
- ``GET .../quizzes/<id>/images/`` — staff list of uploaded images.
- ``GET .../quizzes/<id>/images/<image_id>/`` — byte serving: course
  staff always; approved learners only while the quiz is published
  (draft content must not leak to students).
- ``DELETE .../quizzes/<id>/images/<image_id>/`` — staff; blocked while
  any question body or quiz description references the image.
"""

from typing import Any, cast

from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses import services as course_services
from apps.courses.models import Course
from apps.quizzes import images
from apps.quizzes.api import _quiz
from apps.quizzes.models import Quiz, QuizImage
from apps.storage import UnsafeObjectKeyError, default_store

_UPLOAD_FRAMING_ALLOWANCE = 64 * 1024

_UPLOAD_REQUEST = {
    "multipart/form-data": {
        "type": "object",
        "properties": {"file": {"type": "string", "format": "binary"}},
        "required": ["file"],
    }
}


class QuizImageSerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.IntegerField(read_only=True)
    url = serializers.CharField(read_only=True)
    content_type = serializers.CharField(read_only=True)
    size_bytes = serializers.IntegerField(read_only=True)
    filename = serializers.CharField(read_only=True)
    created_at = serializers.DateTimeField(read_only=True)


class QuizImageListSerializer(serializers.Serializer[dict[str, Any]]):
    images = QuizImageSerializer(many=True, read_only=True)


def _image(request: Request, course_id: str, quiz_id: int, image_id: int) -> QuizImage:
    _course, quiz, _membership = _quiz(request, course_id, quiz_id)
    return get_object_or_404(QuizImage, pk=image_id, quiz=quiz)


def _image_scope(
    request: Request, course_id: str, quiz_id: int, image_id: int
) -> tuple[Course, Quiz, QuizImage]:
    """Course + quiz + image for the byte-serving route.

    Staff (any ``CourseMember``) always authorized; otherwise the caller
    must hold an approved learner enrollment *and* the quiz must be
    published — draft quiz content is not learner-visible (ADR 0080).
    """
    try:
        pk = int(course_id)
    except ValueError:
        raise Http404 from None
    course = get_object_or_404(Course, pk=pk)
    quiz = get_object_or_404(Quiz.objects.select_related("course"), pk=quiz_id, course=course)
    user = cast(User, request.user)
    membership = course_services.membership_for(user, course)
    if membership is None:
        enrollment = course_services.learner_enrollment_for_request(user, course, request)
        if enrollment is None or quiz.state != Quiz.State.PUBLISHED:
            raise Http404
    return course, quiz, get_object_or_404(QuizImage, pk=image_id, quiz=quiz)


def _reject_oversized_upload_request(request: Request) -> None:
    """Reject before multipart parsing buffers an oversize upload."""
    length = request.META.get("CONTENT_LENGTH")
    try:
        total = int(length) if length else None
    except ValueError:
        total = None
    if total is None or total < 0:
        raise serializers.ValidationError(
            {"file": "A valid Content-Length header is required for uploads."}
        )
    limit = images.MAX_QUIZ_IMAGE_BYTES + _UPLOAD_FRAMING_ALLOWANCE
    if total > limit:
        raise serializers.ValidationError(
            {"file": f"Upload exceeds the {images.MAX_QUIZ_IMAGE_BYTES}-byte limit."}
        )


def _read_upload_bounded(upload: Any) -> bytes:
    """Read an uploaded image without buffering past the configured cap."""
    limit = images.MAX_QUIZ_IMAGE_BYTES
    size = getattr(upload, "size", None)
    if size is not None and size > limit:
        raise serializers.ValidationError({"file": f"Image exceeds the {limit}-byte limit."})
    data: bytes = upload.read(limit + 1)
    if len(data) > limit:
        raise serializers.ValidationError({"file": f"Image exceeds the {limit}-byte limit."})
    return data


class QuizImagesView(APIView):
    """GET lists a quiz's images; POST uploads one (staff)."""

    @extend_schema(responses={200: QuizImageListSerializer})
    def get(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        return Response({"images": [images.image_document(i) for i in quiz.images.all()]})

    @extend_schema(
        request={"multipart/form-data": _UPLOAD_REQUEST["multipart/form-data"]},
        responses={201: QuizImageSerializer},
    )
    def post(self, request: Request, course_id: str, quiz_id: int) -> Response:
        _reject_oversized_upload_request(request)
        _course, quiz, _membership = _quiz(request, course_id, quiz_id)
        upload = request.FILES.get("file")
        if upload is None:
            raise serializers.ValidationError({"file": "An image file is required."})
        image = images.upload_quiz_image(
            quiz=quiz,
            data=_read_upload_bounded(upload),
            filename=getattr(upload, "name", "") or "",
            content_type=getattr(upload, "content_type", "") or "",
            user=request.user,
        )
        return Response(images.image_document(image), status=status.HTTP_201_CREATED)


class QuizImageDetailView(APIView):
    """GET serves image bytes; DELETE removes an unreferenced image."""

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="observed_enrollment",
                type=int,
                location=OpenApiParameter.QUERY,
                required=False,
                description=(
                    "Observer target enrollment ID. Authorized observers only; "
                    "the image is served in read-only delegated learner context (ADR 0137)."
                ),
            )
        ],
        responses={200: OpenApiTypes.BINARY},
    )
    def get(self, request: Request, course_id: str, quiz_id: int, image_id: int) -> HttpResponse:
        _course, _quiz_obj, image = _image_scope(request, course_id, quiz_id, image_id)
        try:
            data = default_store.open(image.object_key).read()
        except (FileNotFoundError, UnsafeObjectKeyError):
            raise Http404 from None
        response = HttpResponse(data, content_type=image.content_type)
        # Immutable, content-addressed-by-row bytes: safe to cache
        # privately and aggressively; never shared-cacheable.
        response["Cache-Control"] = "private, max-age=31536000, immutable"
        response["X-Content-Type-Options"] = "nosniff"
        return response

    @extend_schema(responses={204: None})
    def delete(self, request: Request, course_id: str, quiz_id: int, image_id: int) -> Response:
        image = _image(request, course_id, quiz_id, image_id)
        images.delete_quiz_image(quiz=image.quiz, image=image)
        return Response(status=status.HTTP_204_NO_CONTENT)
