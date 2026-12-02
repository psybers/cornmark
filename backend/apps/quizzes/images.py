"""Quiz image upload/serving services (P26-02, ADR 0080).

Images embedded in quiz question Markdown are private artifacts: bytes
live in ``default_store`` under server-generated object keys and are
only reachable through the authorized serving endpoint. Uploads are
immutable rows — question bodies reference the serving URL (which
embeds the row id), so a body can never point at a path outside this
quiz's image set.
"""

import hashlib
import uuid
from typing import Any

from django.db import transaction
from rest_framework import exceptions

from apps.quizzes.models import Quiz, QuizImage, QuizQuestion
from apps.storage import default_store

MAX_QUIZ_IMAGE_BYTES = 5 * 1024 * 1024
MAX_FILENAME_CHARS = 255

# content_type -> (magic-byte prefix(es), file extension). The declared
# content type is never trusted alone; the stored bytes must match one
# of the allowlisted signatures.
_IMAGE_TYPES: dict[str, tuple[tuple[bytes, ...], str]] = {
    "image/png": ((b"\x89PNG\r\n\x1a\n",), "png"),
    "image/jpeg": ((b"\xff\xd8\xff",), "jpg"),
    "image/gif": ((b"GIF87a", b"GIF89a"), "gif"),
    "image/webp": ((b"RIFF",), "webp"),
}


def _validate_image_bytes(data: bytes, content_type: Any) -> str:
    """Return the canonical content type or raise ValidationError."""
    if not isinstance(content_type, str) or content_type not in _IMAGE_TYPES:
        raise exceptions.ValidationError({"file": "Upload a PNG, JPEG, GIF, or WebP image."})
    if not data:
        raise exceptions.ValidationError({"file": "The uploaded file is empty."})
    if len(data) > MAX_QUIZ_IMAGE_BYTES:
        raise exceptions.ValidationError(
            {"file": f"Images are limited to {MAX_QUIZ_IMAGE_BYTES} bytes."}
        )
    signatures, _ext = _IMAGE_TYPES[content_type]
    if content_type == "image/webp":
        # RIFF container: bytes 0-3 'RIFF', bytes 8-11 'WEBP'.
        valid = data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    else:
        valid = data.startswith(signatures)
    if not valid:
        raise exceptions.ValidationError(
            {"file": "File content does not match the declared image type."}
        )
    return content_type


def upload_quiz_image(
    *,
    quiz: Quiz,
    data: bytes,
    filename: Any,
    content_type: Any,
    user: Any = None,
) -> QuizImage:
    """Validate and store one image for ``quiz``; returns the row."""
    content_type = _validate_image_bytes(data, content_type)
    _signatures, ext = _IMAGE_TYPES[content_type]
    clean_filename = ""
    if isinstance(filename, str):
        clean_filename = filename[:MAX_FILENAME_CHARS]
    object_key = f"quiz-images/{quiz.course_id}/{quiz.pk}/{uuid.uuid4().hex}.{ext}"
    # Same accepted crash window as other private uploads: a commit
    # failure after put orphans the uuid-keyed object, which the
    # private-store cleanup sweep owns (QuizImage rows protect keys).
    default_store.put(object_key, data)
    return QuizImage.objects.create(
        quiz=quiz,
        object_key=object_key,
        content_type=content_type,
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        filename=clean_filename,
        created_by=user if getattr(user, "is_authenticated", False) else None,
    )


def image_is_referenced(image: QuizImage) -> bool:
    """Whether any Markdown surface embeds this image's serving URL.

    The marker ``/images/<pk>/`` is globally unique to the row, so the
    check is deliberately unscoped: a body or description in *any* quiz
    can embed the absolute serving path, and deleting the image would
    break that embed wherever it lives.
    """
    marker = f"/images/{image.pk}/"
    if QuizQuestion.objects.filter(body__contains=marker).exists():
        return True
    return Quiz.objects.filter(description__contains=marker).exists()


def delete_quiz_image(*, quiz: Quiz, image: QuizImage) -> None:
    """Delete an unreferenced image row and its stored object.

    Referenced images (embedded in a question body or quiz description)
    are rejected — removing them would silently break published content;
    the author must remove the Markdown reference first. The check runs
    under the quiz row lock that every question mutation holds, so a
    concurrent body edit cannot slip a reference past the guard.
    """
    with transaction.atomic():
        Quiz.objects.select_for_update().get(pk=quiz.pk)
        if image_is_referenced(image):
            raise exceptions.ValidationError(
                {"detail": "This image is embedded in content; remove the reference first."}
            )
        key = image.object_key
        image.delete()
    default_store.delete(key)


def image_document(image: QuizImage) -> dict[str, Any]:
    return {
        "id": image.pk,
        "url": f"/api/v1/courses/{image.quiz.course_id}/quizzes/{image.quiz_id}/images/{image.pk}/",
        "content_type": image.content_type,
        "size_bytes": image.size_bytes,
        "filename": image.filename,
        "created_at": image.created_at,
    }
