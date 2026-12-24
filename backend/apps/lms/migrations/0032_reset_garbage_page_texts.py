"""Reset stored page-text extractions that contain undecodable garbage.

Before the extraction-quality gate, embedded text that was glyph-name
echo (Type3 fonts without a ToUnicode mapping) or control-character
soup was extracted without error, persisted, and served as the page's
text transcript. The pipeline now discards such text and re-extracts
through the OCR fallback path — but rows already marked ``complete``
are never re-extracted (the task skips them and the lazy endpoint only
dispatches non-complete rows), so the garbage would be served
indefinitely without this migration.

The migration scans only rows in ``complete`` status — the sole state
whose ``page_texts`` is served — inspects every stored page entry
regardless of its ``source`` (thin garbage could also persist inside
``"none"`` entries), and resets any row carrying garbage to ``none``
status with ``page_texts`` cleared and the dispatch timestamp reset.
``none`` is the never-extracted state: the next learner or staff read
lazy-dispatches a fresh extraction through the quality-gated pipeline,
and re-extraction is whole-file — so a row with even one garbage page
is reset wholesale (clean pages are re-extracted, not lost). Migrations
cannot safely publish Celery tasks, so the lazy dispatch path is the
re-extraction mechanism by design.

The judge below is a POINT-IN-TIME COPY of
``apps.lms.text_quality.is_garbage_text`` as shipped with this
migration. Migrations must be immutable and self-contained — do not
"improve" it to track later heuristic changes; future extraction-
quality improvements need their own migration if stored rows must be
rejudged. Irreversible by nature (the discarded text was garbage), so
the reverse is a no-op.
"""

import re
import unicodedata

from django.db import migrations

_GLYPH_RUN_RE = re.compile(r"(?<![\w/])/[0-9]+(?:/[0-9]+)*")
_GLYPH_TOKEN_RE = re.compile(r"/[0-9]+")
_LEGITIMATE_CC = frozenset(" \t\n\r\x0b\x0c")

# Point-in-time copies of the text_quality thresholds as shipped.
_GLYPH_ECHO_MIN_RATIO = 0.7
_GLYPH_ECHO_MIN_TOKENS = 12
_CONTROL_SOUP_MIN_RATIO = 0.2
_CONTROL_SOUP_MIN_CHARS = 8
_MIN_EVIDENCE_CHARS = 20

_BATCH = 500


def _is_garbage_text(text: str) -> bool:
    nonspace = [c for c in text if not c.isspace()]
    if len(nonspace) < _MIN_EVIDENCE_CHARS:
        return False
    covered = sum(len(m.group()) for m in _GLYPH_RUN_RE.finditer(text))
    if covered / len(nonspace) >= _GLYPH_ECHO_MIN_RATIO:
        if len(_GLYPH_TOKEN_RE.findall(text)) >= _GLYPH_ECHO_MIN_TOKENS:
            return True
    garbage = 0
    for c in nonspace:
        if c in _LEGITIMATE_CC:
            continue
        if unicodedata.category(c) in ("Cc", "Cs") or c == "\ufffd":
            garbage += 1
    return garbage >= _CONTROL_SOUP_MIN_CHARS and garbage / len(nonspace) >= _CONTROL_SOUP_MIN_RATIO


def reset_garbage_page_texts(apps, schema_editor):
    SubmissionFile = apps.get_model("lms", "SubmissionFile")
    pending: list[int] = []

    def flush() -> None:
        if pending:
            SubmissionFile.objects.filter(pk__in=pending).update(
                page_text_status="none",
                page_texts=[],
                page_text_dispatched_at=None,
            )
            pending.clear()

    rows = (
        SubmissionFile.objects.filter(page_text_status="complete")
        .only("pk", "page_texts")
        .iterator(chunk_size=_BATCH)
    )
    for row in rows:
        entries = row.page_texts
        if not isinstance(entries, list):
            continue
        hit = False
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            text = entry.get("text")
            if isinstance(text, str) and _is_garbage_text(text):
                hit = True
                break
        if hit:
            pending.append(row.pk)
            if len(pending) >= _BATCH:
                flush()
    flush()


class Migration(migrations.Migration):
    dependencies = [
        ("lms", "0031_assignment_grading_setup_edit_policy"),
    ]

    operations = [
        migrations.RunPython(reset_garbage_page_texts, migrations.RunPython.noop),
    ]
