"""Extract student-ink-masked answer crops for the Phase 11 benchmark.

Variant of ``extract_crops.py``: instead of the plain scan crop it writes
the ``mask_png`` variant produced by ``render.extract_crops(with_mask=True)``
— scan pixels on the student-ink mask over white, i.e. printed template
content (box borders, labels, printed digits) removed before OCR. Where
the ink mask is unavailable (low alignment confidence, implausible
coverage) the plain crop is written so the eval measures the same
fallback production would use.

Runs INSIDE the Compose ``web`` container (private file store + Django
settings). Usage:

    docker compose cp scripts/answer-grouping/extract_masked_crops.py \
        web:/tmp/extract_masked_crops.py
    docker compose cp /tmp/packet-ids.txt web:/tmp/packet-ids.txt
    docker compose exec -T web \
        python /tmp/extract_masked_crops.py /tmp/masked-out /tmp/packet-ids.txt
    docker compose cp web:/tmp/masked-out/. \
        benchmarks/answer-grouping/out/masked/

Output layout mirrors ``out/crops/``: ``crops/<packet_id>/q<question_id>.png``
so ``eval_recognizers.py --crops-root <dir-containing-crops/>`` resolves
the manifest ``crop_path`` values unchanged.
"""

import json
import os
import sys

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
sys.path.insert(0, "/app/backend")

import django

django.setup()

from apps.exams import render  # noqa: E402
from apps.exams.models import ExamPacket, TemplateRevision  # noqa: E402
from apps.storage import default_store  # noqa: E402

ASSIGNMENT_ID = 6  # "Exam 1" on course "CornMark Test"
OUT_DIR = sys.argv[1] if len(sys.argv) > 1 else "/tmp/masked-out"
PACKETS_FILE = sys.argv[2] if len(sys.argv) > 2 else "/tmp/packet-ids.txt"


def main() -> None:
    with open(PACKETS_FILE) as fh:
        packet_ids = [int(line.strip()) for line in fh if line.strip()]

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

    packets = ExamPacket.objects.filter(pk__in=packet_ids).order_by("pk")
    found = {p.pk for p in packets}
    missing = sorted(set(packet_ids) - found)
    if missing:
        print(json.dumps({"warning": "packets not found", "ids": missing}))

    crops_root = os.path.join(OUT_DIR, "crops")
    masked_count = 0
    fallback_count = 0
    for packet in packets:
        pdf_bytes = default_store.open(packet.object_key).read()
        packet_dir = os.path.join(crops_root, str(packet.pk))
        os.makedirs(packet_dir, exist_ok=True)
        for page_index, page_regions in sorted(regions_by_page.items()):
            pairs = render.extract_crops(
                pdf_bytes,
                page_index=page_index,
                regions=page_regions,
                rotation_degrees=float((revision.settings or {}).get("rotation_degrees", 0.0)),
                align_pdf=template_pdf,
                align_page=page_index,
                with_mask=True,
            )
            for region, item in zip(page_regions, pairs, strict=True):
                qid = int(region["question_id"])
                png = item.get("mask_png") or item["png"]
                if item.get("mask_png"):
                    masked_count += 1
                else:
                    fallback_count += 1
                with open(os.path.join(packet_dir, f"q{qid}.png"), "wb") as fh:
                    fh.write(png)

    print(
        json.dumps(
            {
                "packets": len(packets),
                "masked_crops": masked_count,
                "plain_fallback_crops": fallback_count,
                "revision": revision.revision,
                "out": OUT_DIR,
            }
        )
    )


if __name__ == "__main__":
    main()
