"""LMS connection endpoints (P02-01).

A connection belongs to one instructor-owner; every endpoint is scoped to
``request.user`` so other users get 404 (no existence leak). Tokens are
write-only inputs — the API never returns credential material. Status is
the reconnect signal: ``revoked``/``error`` mean the owner must update
the token before sync can proceed.
"""

import io
from typing import Any, BinaryIO, ClassVar, cast

from django.db.models import QuerySet
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, serializers, status
from rest_framework.generics import ListAPIView, ListCreateAPIView
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.courses import services as course_services
from apps.courses.models import Course
from apps.exams import services as exams_services
from apps.exams.render import RenderError
from apps.jobs import services as job_services
from apps.jobs.api import JobDetailSerializer, JobSerializer
from apps.jobs.models import Job
from apps.lms import services
from apps.lms.models import LmsConnection, SubmissionFile, SubmissionVersion
from apps.lms.page_text import staff_page_text_document
from apps.storage import UnsafeObjectKeyError, default_store
from config.authentication import CornMarkSessionAuthentication


class LmsConnectionSerializer(serializers.ModelSerializer[LmsConnection]):
    id = serializers.CharField(read_only=True)

    class Meta:
        model = LmsConnection
        fields: ClassVar[list[str]] = [
            "id",
            "provider",
            "base_url",
            "status",
            "last_synced_at",
            "created_at",
        ]
        read_only_fields: ClassVar[list[str]] = fields


class ConnectionCreateSerializer(serializers.Serializer[Any]):
    provider = serializers.ChoiceField(choices=LmsConnection.Provider.values)
    base_url = serializers.CharField(max_length=2048)
    token = serializers.CharField(required=False, allow_blank=False)


class ConnectionUpdateSerializer(serializers.Serializer[Any]):
    base_url = serializers.CharField(required=False, max_length=2048)
    token = serializers.CharField(required=False, allow_blank=False)


def _owned_connection(request: Request, connection_id: int) -> LmsConnection:
    return get_object_or_404(LmsConnection, pk=connection_id, owner=cast(User, request.user))


class ConnectionListCreateView(ListCreateAPIView[LmsConnection]):
    """List the caller's connections; create + verify a new one."""

    serializer_class = LmsConnectionSerializer

    def get_queryset(self) -> QuerySet[LmsConnection]:
        # LTI deployment connections are platform anchors, not user
        # credentials — hidden from the connections UI (ADR 0096).
        return LmsConnection.objects.filter(owner=cast(User, self.request.user)).exclude(
            provider=LmsConnection.Provider.LTI
        )

    @extend_schema(request=ConnectionCreateSerializer, responses={201: LmsConnectionSerializer})
    def post(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        serializer = ConnectionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        connection = services.create_connection(
            owner=cast(User, request.user), **serializer.validated_data
        )
        return Response(
            LmsConnectionSerializer(connection, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class ConnectionDetailView(APIView):
    """Read, reconnect (PATCH token/base_url), or delete own connection."""

    @extend_schema(responses=LmsConnectionSerializer)
    def get(self, request: Request, connection_id: int) -> Response:
        connection = _owned_connection(request, connection_id)
        return Response(LmsConnectionSerializer(connection, context={"request": request}).data)

    @extend_schema(request=ConnectionUpdateSerializer, responses=LmsConnectionSerializer)
    def patch(self, request: Request, connection_id: int) -> Response:
        connection = _owned_connection(request, connection_id)
        serializer = ConnectionUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        connection = services.update_connection(connection, **serializer.validated_data)
        return Response(LmsConnectionSerializer(connection, context={"request": request}).data)

    @extend_schema(request=None, responses={204: None})
    def delete(self, request: Request, connection_id: int) -> Response:
        services.delete_connection(_owned_connection(request, connection_id))
        return Response(status=status.HTTP_204_NO_CONTENT)


class ConnectionAuthorizeView(APIView):
    """Return the provider authorize URL for an OAuth connection.

    Owner-only. Used both for fresh ``pending`` connections (after
    create) and to restart the flow for a ``revoked``/``error`` one.
    """

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request: Request, connection_id: int) -> Response:
        from apps.lms import oauth

        connection = _owned_connection(request, connection_id)
        return Response({"authorization_url": oauth.authorization_url(connection, request)})


@extend_schema(exclude=True)
class OAuthCallbackView(APIView):
    """OAuth redirect target: exchange ``code`` and activate the connection.

    Authentication is the Django session cookie (the owner's browser is
    redirected here top-level); ``state`` additionally binds the flow to
    a specific connection and is single-use-ish via its signature+expiry.
    On success the browser is sent back to the frontend settings page;
    failures redirect with an ``lms_oauth_error`` query flag rather than
    rendering an API error page the user can't act on.
    """

    # Session auth populates request.user for the owner check; GET is a
    # safe method so no CSRF token is required. Permission stays open —
    # the signed state + owner match inside complete_oauth_connection is
    # the authorization.
    authentication_classes = (CornMarkSessionAuthentication,)
    permission_classes = ()

    def get(self, request: Request) -> HttpResponse:
        from django.shortcuts import redirect

        from apps.lms import oauth

        code = str(request.query_params.get("code") or "")
        state = str(request.query_params.get("state") or "")
        error = str(request.query_params.get("error") or "")
        if error or not code or not state:
            return redirect("/settings?lms_oauth_error=1")
        try:
            oauth.complete_oauth_connection(
                code=code, state=state, request_user=request.user, request=request
            )
        except Exception:
            return redirect("/settings?lms_oauth_error=1")
        return redirect("/settings?lms_oauth_connected=1")


class ConnectionSyncView(APIView):
    """Start (or return the active) connection metadata sync job (P02-03)."""

    @extend_schema(request=None, responses={201: JobSerializer, 200: JobSerializer})
    def post(self, request: Request, connection_id: int) -> Response:
        connection = _owned_connection(request, connection_id)
        if connection.provider == LmsConnection.Provider.LTI:
            # LTI connections are platform anchors: there is no
            # "my courses" enumeration — sync is course-scoped via the
            # deep-linked LtiCourseLink (ADR 0096).
            raise exceptions.ValidationError(
                {"connection": "LTI connections sync per-course, not per-connection."}
            )
        job, created = job_services.create_job(
            kind="lms.connection_metadata",
            actor=cast(User, request.user),
            lms_connection=connection,
        )
        return Response(
            JobSerializer(job, context={"request": request}).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class ConnectionJobListView(ListAPIView[Job]):
    """List connection-scoped jobs for the owner (sync progress)."""

    serializer_class = JobSerializer

    def get_queryset(self) -> QuerySet[Job]:
        connection = _owned_connection(self.request, int(self.kwargs["connection_id"]))
        return Job.objects.filter(lms_connection=connection)


class ConnectionJobDetailView(APIView):
    """Connection job detail including per-item errors (owner only)."""

    @extend_schema(responses=JobDetailSerializer)
    def get(self, request: Request, connection_id: int, job_id: int) -> Response:
        connection = _owned_connection(request, connection_id)
        job = get_object_or_404(Job, pk=job_id, lms_connection=connection)
        return Response(JobDetailSerializer(job, context={"request": request}).data)


class SubmissionFileDownloadView(APIView):
    """Stream a cached submission PDF to course members (P02-06).

    Bytes come only from private storage — never the LMS — so files stay
    readable after provider download URLs expire. Any course member
    (instructor or TA) may download; non-members and files outside the
    course get the same 404. Only IMPORTED files with stored bytes are
    served; pending/failed/unsupported records are not downloadable.
    Under course anonymous grading, files backed by an uploaded exam
    packet serve the redacted raster variant instead of the raw scan —
    the scan's pixels contain the student's handwritten name/ID
    (ADR 0066). If the packet link was lost (``exam_packet`` is
    SET_NULL), no safe variant exists and the request 404s. Provider-
    imported files carry no marked regions and are served unchanged.
    """

    @extend_schema(responses={200: OpenApiTypes.BINARY})
    def get(self, request: Request, course_id: str, file_id: int) -> FileResponse:
        try:
            pk = int(course_id)
        except ValueError:
            raise Http404 from None
        course = get_object_or_404(Course, pk=pk)
        if course_services.membership_for(cast(User, request.user), course) is None:
            raise Http404
        submission_file = get_object_or_404(
            SubmissionFile.objects.select_related(
                "version__exam_packet__version__current_revision",
                "version__exam_packet__batch__version__current_revision",
                "version__exam_packet__template__current_revision",
                "version__exam_packet__assignment__course",
            ),
            pk=file_id,
            version__submission__assignment__course=course,
        )
        if (
            submission_file.status != SubmissionFile.Status.IMPORTED
            or not submission_file.object_key
        ):
            raise Http404
        packet = submission_file.version.exam_packet
        uploaded_exam = (
            submission_file.version.source_type == SubmissionVersion.SourceType.UPLOADED_EXAM
        )
        stream: BinaryIO
        if course.anonymous_grading and uploaded_exam:
            # Uploaded-exam files store the raw scan PDF, whose pixels
            # contain the student's handwritten name/ID. Serve the same
            # aligned raster the packet-file endpoint does, with the
            # marked regions blacked out (ADR 0066). exam_packet is
            # SET_NULL: a reordered-then-deleted packet leaves this file
            # pointing at orphaned raw scan bytes that no longer align
            # to any template — no safe variant exists, so fail closed.
            if packet is None:
                raise Http404
            try:
                raw = default_store.open(packet.object_key).read()
            except (FileNotFoundError, UnsafeObjectKeyError) as exc:
                raise Http404 from exc
            try:
                data = exams_services.packet_redacted_pdf(packet=packet, pdf_bytes=raw)
            except RenderError as exc:
                raise exceptions.ValidationError({"detail": str(exc)}) from exc
            stream = io.BytesIO(data)
        else:
            try:
                stream = default_store.open(submission_file.object_key)
            except (FileNotFoundError, UnsafeObjectKeyError) as exc:
                raise Http404 from exc
        response = FileResponse(stream, content_type="application/pdf")
        # Server-generated filename — provider filenames are untrusted and
        # never echoed into headers.
        response["Content-Disposition"] = (
            f'inline; filename="submission-file-{submission_file.pk}.pdf"'
        )
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class SubmissionFilePageTextSerializer(serializers.Serializer[dict[str, Any]]):
    status = serializers.CharField(read_only=True)
    pages = serializers.ListField(child=serializers.DictField(), read_only=True)


class SubmissionFilePageTextView(APIView):
    """GET the per-page text alternative for one submission file (staff).

    Serves both exam-scan and PDF-assignment submission files under the
    same course-membership authorization and scoping as the download
    endpoint — the grading workspace's file URL — so the transcript is
    available wherever staff read the scan (A11Y-01). First read
    lazy-triggers extraction for content created before the pipeline
    existed. Under course anonymous grading the text of packet pages
    whose template page carries a marked name/ID region is blanked:
    the full-page extracted text would leak the student's handwritten
    identity through a non-pixel channel (ADR 0066). When the page
    mapping cannot be determined the response fails closed and every
    page is redacted.
    """

    @extend_schema(responses={200: SubmissionFilePageTextSerializer})
    def get(self, request: Request, course_id: str, file_id: int) -> Response:
        try:
            pk = int(course_id)
        except ValueError:
            raise Http404 from None
        course = get_object_or_404(Course, pk=pk)
        if course_services.membership_for(cast(User, request.user), course) is None:
            raise Http404
        submission_file = get_object_or_404(
            SubmissionFile.objects.select_related(
                "version__exam_packet__version__current_revision",
                "version__exam_packet__batch__version__current_revision",
                "version__exam_packet__template__current_revision",
                "version__exam_packet__assignment__course",
            ),
            pk=file_id,
            version__submission__assignment__course=course,
        )
        if (
            submission_file.status != SubmissionFile.Status.IMPORTED
            or not submission_file.object_key
        ):
            raise Http404
        return Response(staff_page_text_document(submission_file, course=course))
