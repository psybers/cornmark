"""Portable assessment-package container format.

A package is a bounded ZIP archive with a versioned ``manifest.json``
and content-addressed asset entries under ``assets/``. This module is
the only ZIP trust boundary: readers enforce path, count, size,
compression-ratio, manifest-shape, checksum, and asset-reference rules
before any domain importer sees the payload. Manifest text remains
untrusted content; these checks are container/security validation, not
proof that assessment configuration is publishable.
"""

import hashlib
import io
import json
import zipfile
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from django.conf import settings

FORMAT = "cornmark-assessment-package"
FORMAT_VERSION = 1
MANIFEST_MAX_BYTES = 5 * 1024 * 1024
MAX_ASSESSMENTS = 100
MAX_ASSETS = 250
MAX_JSON_DEPTH = 40
MAX_COMPRESSION_RATIO = 8.0
ASSESSMENT_KINDS = {"exam", "pdf_assignment", "quiz", "code_project"}
_TEXT_MAX = 10000


class PackageError(ValueError):
    """Safe, user-displayable package validation failure."""


@dataclass(frozen=True)
class PackageAsset:
    id: str
    path: str
    filename: str
    content_type: str
    data: bytes
    sha256: str


@dataclass(frozen=True)
class PortableAssessment:
    key: str
    kind: str
    name: str
    points_possible: str
    settings: dict[str, Any]
    payload: dict[str, Any]
    asset_ids: list[str]


@dataclass(frozen=True)
class PortablePackage:
    includes_settings: bool
    teaching_defaults: dict[str, Any] | None
    assessments: list[PortableAssessment]
    assets: dict[str, PackageAsset]


def _json_depth(value: Any, depth: int = 0) -> int:
    if depth > MAX_JSON_DEPTH:
        raise PackageError("Package manifest is too deeply nested.")
    if isinstance(value, dict):
        return max([depth, *(_json_depth(v, depth + 1) for v in value.values())], default=depth)
    if isinstance(value, list):
        return max([depth, *(_json_depth(v, depth + 1) for v in value)], default=depth)
    return depth


def _loads_manifest(raw: bytes) -> dict[str, Any]:
    if len(raw) > MANIFEST_MAX_BYTES:
        raise PackageError("Package manifest is too large.")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise PackageError("Package manifest is not valid JSON.") from None
    if not isinstance(value, dict):
        raise PackageError("Package manifest must be a JSON object.")
    _json_depth(value)
    return value


def _read_member(archive: zipfile.ZipFile, member: Any) -> bytes:
    """Read one member, normalizing untrusted-input decompression failures.

    ``zipfile`` raises ``BadZipFile`` for corrupt member data/CRCs,
    ``NotImplementedError`` for unsupported compression methods, and
    ``RuntimeError``/``EOFError``/``OSError`` for other malformed-member
    failures. All of them are safe 400-style validation failures here,
    never server errors.
    """
    try:
        return archive.read(member)
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, OSError):
        raise PackageError("The selected file is not a valid CornMark package.") from None


def _string(value: Any, field: str, *, max_len: int = _TEXT_MAX, allow_blank: bool = False) -> str:
    if (
        not isinstance(value, str)
        or len(value) > max_len
        or (not allow_blank and not value.strip())
    ):
        raise PackageError(f"Package manifest has an invalid {field}.")
    return value


def _decimal_string(value: Any, field: str) -> str:
    text = _string(value, field, max_len=32)
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError):
        raise PackageError(f"Package manifest has an invalid {field}.") from None
    if not number.is_finite() or number < 0:
        raise PackageError(f"Package manifest has an invalid {field}.")
    exponent = number.as_tuple().exponent
    if not isinstance(exponent, int) or -exponent > 2:
        raise PackageError(f"Package manifest has an invalid {field}.")
    return text


def _safe_member_path(name: str) -> bool:
    if not name or len(name) > 512 or "\\" in name or name.startswith("/"):
        return False
    parts = name.split("/")
    return all(part not in {"", ".", ".."} for part in parts)


def _parse_asset_meta(raw: Any, key: str) -> dict[str, str | int]:
    if not isinstance(raw, dict):
        raise PackageError("Package asset metadata must be an object.")
    asset_id = _string(raw.get("id"), "asset id", max_len=64)
    path = _string(raw.get("path"), "asset path", max_len=512)
    filename = _string(raw.get("filename") or "asset", "asset filename", max_len=255)
    content_type = _string(raw.get("content_type"), "asset content type", max_len=100)
    sha256 = _string(raw.get("sha256"), "asset checksum", max_len=64)
    size = raw.get("size_bytes")
    if len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256):
        raise PackageError("Package asset checksum is invalid.")
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        raise PackageError("Package asset size is invalid.")
    if not asset_id.startswith("asset") or not path.startswith(f"assets/{key}/"):
        raise PackageError("Package asset ids and paths are invalid.")
    return {
        "id": asset_id,
        "path": path,
        "filename": filename,
        "content_type": content_type,
        "sha256": sha256,
        "size_bytes": size,
    }


def read_package(data: bytes) -> PortablePackage:
    """Validate and decode a package ZIP into memory.

    ``data`` itself is already bounded by upload/storage callers. The
    aggregate uncompressed cap is enforced before asset bytes are
    returned, making zip bombs fail before unbounded allocation.
    """
    compressed_limit = int(getattr(settings, "ASSESSMENT_PACKAGE_MAX_BYTES", 150 * 1024 * 1024))
    uncompressed_limit = int(
        getattr(settings, "ASSESSMENT_PACKAGE_MAX_UNCOMPRESSED_BYTES", 300 * 1024 * 1024)
    )
    if not data or len(data) > compressed_limit:
        raise PackageError(f"Package exceeds the {compressed_limit}-byte limit.")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise PackageError("The selected file is not a valid CornMark package.") from None
    with archive:
        infos = [info for info in archive.infolist() if not info.is_dir()]
        if len(infos) > MAX_ASSETS + 1:
            raise PackageError("Package contains too many files.")
        names = [info.filename for info in infos]
        if len(names) != len(set(names)):
            raise PackageError("Package contains duplicate files.")
        if any(not _safe_member_path(name) for name in names):
            raise PackageError("Package contains an unsafe file path.")
        if any((info.flag_bits & 0x1) for info in infos):
            raise PackageError("Encrypted package files are not supported.")
        for info in infos:
            if info.file_size > uncompressed_limit:
                raise PackageError("Package content is too large.")
            if (
                info.compress_size
                and info.file_size / max(info.compress_size, 1) > MAX_COMPRESSION_RATIO
                and info.file_size > 1024 * 1024
            ):
                raise PackageError("Package compression ratio is suspicious.")
        total_uncompressed = sum(info.file_size for info in infos)
        if total_uncompressed > uncompressed_limit:
            raise PackageError(f"Package content exceeds the {uncompressed_limit}-byte limit.")
        if "manifest.json" not in names:
            raise PackageError("Package is missing manifest.json.")
        manifest = _loads_manifest(_read_member(archive, "manifest.json"))
        if manifest.get("format") != FORMAT:
            raise PackageError("The selected file is not a CornMark assessment package.")
        if manifest.get("format_version") != FORMAT_VERSION:
            raise PackageError("This CornMark package version is not supported.")
        includes_settings = manifest.get("includes_settings")
        if not isinstance(includes_settings, bool):
            raise PackageError("Package includes_settings must be true or false.")
        raw_teaching = manifest.get("teaching_defaults")
        if raw_teaching is not None and not isinstance(raw_teaching, dict):
            raise PackageError("Package teaching defaults are invalid.")
        raw_assessments = manifest.get("assessments")
        if (
            not isinstance(raw_assessments, list)
            or not raw_assessments
            or len(raw_assessments) > MAX_ASSESSMENTS
        ):
            raise PackageError("Package must contain between 1 and 100 assessments.")

        member_infos = {info.filename: info for info in infos}
        assets: dict[str, PackageAsset] = {}
        assessments: list[PortableAssessment] = []
        assessment_keys: set[str] = set()
        expected_paths: set[str] = {"manifest.json"}
        for raw_assessment in raw_assessments:
            if not isinstance(raw_assessment, dict):
                raise PackageError("Package assessment entries must be objects.")
            key = _string(raw_assessment.get("key"), "assessment key", max_len=64)
            if key in assessment_keys:
                raise PackageError("Package contains duplicate assessment keys.")
            assessment_keys.add(key)
            kind = _string(raw_assessment.get("kind"), "assessment kind", max_len=32)
            if kind not in ASSESSMENT_KINDS:
                raise PackageError("Package contains an unsupported assessment type.")
            name = _string(raw_assessment.get("name"), "assessment name", max_len=255)
            points = _decimal_string(raw_assessment.get("points_possible"), "points_possible")
            settings_obj = raw_assessment.get("settings") or {}
            payload = raw_assessment.get("payload")
            raw_assets = raw_assessment.get("assets")
            if (
                not isinstance(settings_obj, dict)
                or not isinstance(payload, dict)
                or not isinstance(raw_assets, list)
            ):
                raise PackageError("Package assessment data is invalid.")
            asset_ids: list[str] = []
            for raw_asset in raw_assets:
                meta = _parse_asset_meta(raw_asset, key)
                asset_id = str(meta["id"])
                path = str(meta["path"])
                if asset_id in assets or path in expected_paths:
                    raise PackageError("Package contains duplicate assets.")
                member = member_infos.get(path)
                if member is None:
                    raise PackageError("Package is missing a referenced asset file.")
                data_bytes = _read_member(archive, member)
                if len(data_bytes) != int(meta["size_bytes"]):
                    raise PackageError("Package asset size does not match the manifest.")
                digest = hashlib.sha256(data_bytes).hexdigest()
                if digest != meta["sha256"]:
                    raise PackageError("Package asset checksum does not match the manifest.")
                assets[asset_id] = PackageAsset(
                    id=asset_id,
                    path=path,
                    filename=str(meta["filename"]),
                    content_type=str(meta["content_type"]),
                    data=data_bytes,
                    sha256=digest,
                )
                asset_ids.append(asset_id)
                expected_paths.add(path)
            if len(asset_ids) != len(set(asset_ids)):
                raise PackageError("Package contains duplicate asset references.")
            assessments.append(
                PortableAssessment(
                    key=key,
                    kind=kind,
                    name=name,
                    points_possible=points,
                    settings=settings_obj,
                    payload=payload,
                    asset_ids=asset_ids,
                )
            )
        extra = set(names) - expected_paths
        if extra:
            raise PackageError("Package contains unreferenced files.")
        if len(assets) > MAX_ASSETS:
            raise PackageError("Package contains too many assets.")
        return PortablePackage(
            includes_settings=includes_settings,
            teaching_defaults=raw_teaching,
            assessments=assessments,
            assets=assets,
        )


def write_package(
    *,
    assessments: list[dict[str, Any]],
    assets: dict[str, bytes],
    includes_settings: bool,
    teaching_defaults: dict[str, Any] | None = None,
) -> bytes:
    """Write a canonical package ZIP.

    Asset entries are stored, not compressed: PDFs/images are already
    compressed formats, and avoiding deflate keeps generation CPU and
    later compression-ratio validation predictable.
    """
    # Preflight against the reader's container limits so generation never
    # produces a package CornMark itself would refuse to import. Entries are
    # stored uncompressed, so input byte totals predict the archive size.
    compressed_limit = int(getattr(settings, "ASSESSMENT_PACKAGE_MAX_BYTES", 150 * 1024 * 1024))
    uncompressed_limit = int(
        getattr(settings, "ASSESSMENT_PACKAGE_MAX_UNCOMPRESSED_BYTES", 300 * 1024 * 1024)
    )
    if not assessments or len(assessments) > MAX_ASSESSMENTS:
        raise PackageError("Package must contain between 1 and 100 assessments.")
    asset_count = sum(len(assessment.get("assets", [])) for assessment in assessments)
    if asset_count > MAX_ASSETS:
        raise PackageError(
            "The selected assessments contain too many files for one package; "
            "export fewer assessments at once."
        )
    manifest = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "includes_settings": includes_settings,
        "assessments": assessments,
    }
    if teaching_defaults is not None:
        manifest["teaching_defaults"] = teaching_defaults
    manifest_bytes = json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    if len(manifest_bytes) > MANIFEST_MAX_BYTES:
        raise PackageError(
            "The selected assessments are too large for one package; "
            "export fewer assessments at once."
        )
    total_bytes = len(manifest_bytes) + sum(
        len(assets[meta["id"]])
        for assessment in assessments
        for meta in assessment.get("assets", [])
    )
    if total_bytes > compressed_limit or total_bytes > uncompressed_limit:
        raise PackageError(
            "The selected assessments exceed the package size limit; "
            "export fewer assessments at once."
        )
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("manifest.json", manifest_bytes)
        for assessment in assessments:
            for meta in assessment.get("assets", []):
                archive.writestr(meta["path"], assets[meta["id"]])
    return output.getvalue()


def asset_manifest_entry(
    *,
    asset_id: str,
    assessment_key: str,
    filename: str,
    content_type: str,
    data: bytes,
    extension: str,
) -> dict[str, Any]:
    safe_extension = "".join(c for c in extension.lower() if c.isalnum())[:12] or "bin"
    return {
        "id": asset_id,
        "path": f"assets/{assessment_key}/{asset_id}.{safe_extension}",
        "filename": filename[:255] or "asset",
        "content_type": content_type,
        "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
