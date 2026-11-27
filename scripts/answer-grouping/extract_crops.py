"""Extract answer-region crops for the Phase 11 grouping benchmark.

Runs INSIDE the Compose ``web`` container (it needs the private file
store and Django settings). Usage:

    docker compose cp scripts/answer-grouping/extract_crops.py web:/tmp/extract_crops.py
    docker compose exec -T web python /tmp/extract_crops.py /tmp/bench-out
    docker compose cp web:/tmp/bench-out benchmarks/answer-grouping/out

Produces, under the output dir:

- ``crops/<packet_id>/q<question_id>.png`` — one PNG per marked
  question region per confirmed packet, cut with the production
  ``apps.exams.render.extract_crops`` path (150 dpi, template rotation,
  scan→template page alignment). When the student-ink enhancer
  produces a variant, ``q<question_id>.ink.png`` sits beside it
  (handwriting tinted dark red) for the labeling UI's ink toggle —
  crop ids and manifest rows are unchanged.
- ``packets.json`` — per-packet metadata: ids, enrollment/student,
  detected exam version, page map, revision pin.
- ``manifest.csv`` — ``answer-crops-manifest.csv`` schema rows, all
  ``label_status=pending`` for the human labeling pass.

Exam/version scope is hard-coded to the real "CornMark Test" / "Exam 1"
uploaded-scans assignment surveyed for issue #127; Version A/C/D
packet filtering happens on the host when the manifest is finalized
(packets whose page-1 header does not read Version A/C/D are excluded).
"""

import csv
import io
import json
import os
import re
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
sys.path.insert(0, "/app/backend")

import django  # noqa: E402

django.setup()

from PIL import Image  # noqa: E402

from apps.exams import render  # noqa: E402
from apps.exams.models import ExamPacket, TemplateRevision  # noqa: E402
from apps.storage import default_store  # noqa: E402

ASSIGNMENT_ID = 6  # "Exam 1" on course "CornMark Test"
DATASET_VERSION = "v2025-11-unlabeled"
OUT_DIR = sys.argv[1] if len(sys.argv) > 1 else "/tmp/bench-out"

_VERSION_RE = re.compile(r"version\s*([A-Za-z])", re.IGNORECASE)


_engine = None


def _ocr_engine():
    global _engine
    if _engine is None:
        from rapidocr import RapidOCR

        _engine = RapidOCR()
    return _engine


def detect_version(pdf_bytes: bytes, template_pdf: bytes) -> str | None:
    """OCR the page-1 header strip for the printed 'Version X' label."""
    png = render.render_page_png(pdf_bytes, 0, dpi=150.0, align_pdf=template_pdf, align_page=0)
    img = Image.open(io.BytesIO(png)).convert("RGB")
    strip = img.crop((0, 0, img.width, int(img.height * 0.15)))
    buf = io.BytesIO()
    strip.save(buf, format="PNG")
    path = "/tmp/_version_strip.png"
    with open(path, "wb") as fh:
        fh.write(buf.getvalue())
    try:
        result = _ocr_engine()(path)
    except Exception:
        return None
    texts = list(getattr(result, "txts", None) or [])
    joined = " ".join(texts)
    match = _VERSION_RE.search(joined)
    return match.group(1).upper() if match else None


def main() -> None:
    revision = (
        TemplateRevision.objects.filter(template__assignment_id=ASSIGNMENT_ID)
        .order_by("-revision")
        .first()
    )
    assert revision is not None
    template_pdf = default_store.open(revision.object_key).read()
    question_regions = [r for r in revision.regions if r.get("kind") == "question"]
    regions_by_page: dict[int, list[dict]] = {}
    for region in question_regions:
        regions_by_page.setdefault(int(region["page"]), []).append(region)

    from apps.assignments.models import Question

    question_ids = {int(r["question_id"]) for r in question_regions}
    questions = {q.pk: q for q in Question.objects.filter(pk__in=question_ids)}

    packets = (
        ExamPacket.objects.filter(assignment_id=ASSIGNMENT_ID, status="confirmed")
        .select_related("enrollment__student", "batch")
        .order_by("pk")
    )

    crops_root = os.path.join(OUT_DIR, "crops")
    os.makedirs(crops_root, exist_ok=True)

    packet_rows = []
    manifest_rows = []
    for packet in packets:
        pdf_bytes = default_store.open(packet.object_key).read()
        version = detect_version(pdf_bytes, template_pdf)
        packet_dir = os.path.join(crops_root, str(packet.pk))
        os.makedirs(packet_dir, exist_ok=True)
        student = packet.enrollment.student if packet.enrollment else None
        packet_rows.append(
            {
                "packet_id": packet.pk,
                "batch_id": packet.batch_id,
                "packet_index": packet.packet_index,
                "enrollment_id": packet.enrollment_id,
                "student_name": student.name if student else "",
                "student_id": student.sis_user_id if student else "",
                "version": version or "",
                "page_map": packet.page_map,
                "template_revision": revision.revision,
                "object_key": packet.object_key,
                "sha256": packet.sha256,
            }
        )
        for page_index, page_regions in sorted(regions_by_page.items()):
            pairs = render.extract_crops(
                pdf_bytes,
                page_index=page_index,
                regions=page_regions,
                rotation_degrees=float((revision.settings or {}).get("rotation_degrees", 0.0)),
                align_pdf=template_pdf,
                align_page=page_index,
                with_ink=True,
            )
            # extract_crops returns {kind, png, ink_png} dicts in the
            # order of the regions passed on that page; page_regions
            # preserves the revision's region order, so zip is aligned.
            for region, item in zip(page_regions, pairs, strict=True):
                qid = int(region["question_id"])
                filename = f"q{qid}.png"
                with open(os.path.join(packet_dir, filename), "wb") as fh:
                    fh.write(item["png"])
                if item.get("ink_png") and item["ink_png"] != item["png"]:
                    with open(os.path.join(packet_dir, f"q{qid}.ink.png"), "wb") as fh:
                        fh.write(item["ink_png"])
                question = questions.get(qid)
                manifest_rows.append(
                    {
                        "dataset_version": DATASET_VERSION,
                        "crop_id": f"pkt{packet.pk}-q{qid}",
                        "exam_id": "exam1-cornmark-test",
                        "question_id": str(qid),
                        "question_title": question.title if question else "",
                        "writer_id": student.sis_user_id if student else "",
                        "packet_ref": f"packet:{packet.pk}",
                        "page": str(int(region["page"]) + 1),
                        "region": json.dumps(
                            {
                                "template_revision": revision.revision,
                                "rect": region["rect"],
                            },
                            separators=(",", ":"),
                        ),
                        "answer_kind": "",
                        "modality": "handwriting",
                        "label_status": "pending",
                        "blank": "",
                        "verdict": "",
                        "notes": f"version={version or 'unknown'}",
                    }
                )

    with open(os.path.join(OUT_DIR, "packets.json"), "w") as fh:
        json.dump(packet_rows, fh, indent=2)

    manifest_path = os.path.join(OUT_DIR, "answer-crops-manifest.csv")
    fieldnames = [
        "dataset_version",
        "crop_id",
        "exam_id",
        "question_id",
        "question_title",
        "writer_id",
        "packet_ref",
        "page",
        "region",
        "answer_kind",
        "modality",
        "label_status",
        "blank",
        "verdict",
        "notes",
    ]
    with open(manifest_path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(manifest_rows)

    print(
        json.dumps(
            {
                "packets": len(packet_rows),
                "crops": len(manifest_rows),
                "revision": revision.revision,
                "out": OUT_DIR,
            }
        )
    )


if __name__ == "__main__":
    main()
