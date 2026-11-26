"""Backfill ink-enhanced answer crops for runs processed before they were stored.

``_evaluate_answer`` has stored the student-ink enhanced crop variant
(``?ink=enhance`` on the crop endpoint) only since the toggle shipped;
earlier runs have plain crops alone, so the enhanced view silently falls
back to plain bytes. This command re-runs just the crop-extraction step
for those recognitions — packet PDF + pinned template revision + stored
region — and writes the ``.ink.png`` object when enhancement succeeds.
It never touches recognition outcomes, groups, or scores.

Idempotent: recognitions whose derived ink key already exists are
skipped, so it is safe to re-run. Dry-run by default; pass ``--commit``
to write. Each extraction is a bounded render-sandbox call, so large
backlogs take a while — ``--limit`` caps the work per invocation.
"""

from typing import Any

from django.core.management.base import BaseCommand

from apps.exams.models import TemplateRevision
from apps.exams.render import extract_crops
from apps.grouping import services
from apps.grouping.models import AnswerRecognition
from apps.storage import default_store


class Command(BaseCommand):
    help = "Store ink-enhanced variants for answer crops that lack one."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Actually write the enhanced crops; without this the command is a dry run.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=0,
            help="Stop after this many extractions (0 = no limit).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        commit = bool(options["commit"])
        limit = int(options["limit"])
        qs = (
            AnswerRecognition.objects.filter(crop_object_key__gt="", packet__isnull=False)
            .select_related("run", "packet")
            .order_by("id")
        )
        stats = {"candidates": 0, "stored": 0, "no_variant": 0, "skipped": 0, "failed": 0}
        seen: set[str] = set()
        for rec in qs.iterator(chunk_size=100):
            key = rec.crop_object_key
            if key in seen:
                continue
            seen.add(key)
            if default_store.exists(services.answer_ink_crop_key(key)):
                stats["skipped"] += 1
                continue
            stats["candidates"] += 1
            if limit and stats["candidates"] > limit:
                stats["candidates"] -= 1
                break
            try:
                ink_png = self._extract_ink(rec)
            except Exception:
                stats["failed"] += 1
                self.stderr.write(f"recognition {rec.pk}: extraction failed")
                continue
            if not ink_png:
                stats["no_variant"] += 1
                continue
            stats["stored"] += 1
            if commit:
                default_store.put(services.answer_ink_crop_key(key), ink_png)
            if stats["candidates"] % 25 == 0:
                self.stdout.write(f"progress: {stats}")
        mode = "committed" if commit else "dry-run (pass --commit to write)"
        self.stdout.write(self.style.SUCCESS(f"answer ink backfill {mode}: {stats}"))

    def _extract_ink(self, rec: AnswerRecognition) -> bytes | None:
        """Re-run crop extraction for one recognition; return ink_png or None."""
        packet = rec.packet
        region = rec.region if isinstance(rec.region, dict) and rec.region else None
        pins = rec.run.pins or {}
        if region is None and isinstance(pins.get("region"), dict):
            region = pins["region"]
        page = rec.page
        if page is None and region is not None:
            try:
                page = int(region.get("page", -1))
            except (TypeError, ValueError):
                page = -1
        revision = TemplateRevision.objects.filter(
            pk=int(pins.get("template_revision_id") or -1)
        ).first()
        if packet is None or region is None or page is None or page < 0 or revision is None:
            return None
        pdf_bytes = default_store.open(packet.object_key).read()
        template_pdf = default_store.open(revision.object_key).read()
        rotation = float((revision.settings or {}).get("rotation_degrees", 0.0))
        pairs = extract_crops(
            pdf_bytes,
            page_index=int(page),
            regions=[region],
            rotation_degrees=rotation,
            align_pdf=template_pdf,
            align_page=int(page),
            with_ink=True,
        )
        if not pairs:
            return None
        ink_png = pairs[0].get("ink_png")
        return ink_png if isinstance(ink_png, bytes) and ink_png else None
