"""Mark-region detection and measurement tests (ADR 0050).

Synthetic images only: a "template" page region with printed option
boxes plus a student scan with added marks, mirroring the real failure
modes — printed outlines must subtract out, marks must land inside
their sub-region, and text-sized glyphs/filled boxes must not be
detected as option regions.
"""

import base64
import io

from PIL import Image, ImageDraw

from apps.grouping import marks_core

W, H = 640, 400
BOX = 36


def _template() -> Image.Image:
    """Blank region: question text, two rows of four option boxes."""
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.rectangle([40, 20, 300, 34], fill=(0, 0, 0))  # question stem line
    for _row, y in enumerate((70, 190)):
        for col in range(4):
            x = 60 + col * 140
            d.rectangle([x, y, x + BOX, y + BOX], outline=(0, 0, 0), width=3)
            d.rectangle([x + BOX + 8, y + 8, x + BOX + 90, y + 24], fill=(0, 0, 0))
    return img


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _box_xy(col: int, row: int) -> tuple[int, int]:
    return 60 + col * 140, (70, 190)[row]


def _mark_x(img: Image.Image, col: int, row: int) -> Image.Image:
    """Draw a check-like X inside option box (col, row)."""
    out = img.copy()
    d = ImageDraw.Draw(out)
    x, y = _box_xy(col, row)
    d.line([x + 6, y + 6, x + BOX - 6, y + BOX - 6], fill=(0, 0, 0), width=5)
    d.line([x + BOX - 6, y + 6, x + 6, y + BOX - 6], fill=(0, 0, 0), width=5)
    return out


def test_detect_finds_boxes_in_reading_order() -> None:
    rects = marks_core.detect_option_regions(_template())
    assert len(rects) == 8
    # Row-major: first four share ~the same y, x increasing.
    ys = [r[1] for r in rects[:4]]
    assert max(ys) - min(ys) < 0.02
    xs = [r[0] for r in rects[:4]]
    assert xs == sorted(xs)
    # Second row starts below the first.
    assert rects[4][1] > rects[0][1] + 0.1
    # All rects normalized and box-sized.
    for x, y, w, h in rects:
        assert 0 <= x <= 1 and 0 <= y <= 1
        assert 0 < w < 0.2 and 0 < h < 0.2


def test_detect_ignores_text_glyphs_and_filled_boxes() -> None:
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    # Text-sized counter ~12 px — below the option-box size floor.
    d.ellipse([100, 100, 112, 112], outline=(0, 0, 0), width=2)
    # Solid filled square — not a hollow option marker.
    d.rectangle([200, 100, 250, 150], fill=(0, 0, 0))
    # A real 30 px hollow box for contrast.
    d.rectangle([400, 100, 430, 130], outline=(0, 0, 0), width=3)
    rects = marks_core.detect_option_regions(img)
    assert len(rects) == 1
    x, y, _w, _h = rects[0]
    assert abs(x - 400 / W) < 0.01 and abs(y - 100 / H) < 0.01


def test_detect_empty_region() -> None:
    assert marks_core.detect_option_regions(Image.new("RGB", (W, H), (255, 255, 255))) == []


def test_detect_thin_circle_outline_not_fragmented() -> None:
    """1px circle outlines step diagonally — corner-touch connectivity
    must keep them one component or radio bubbles go undetected."""
    img = Image.new("RGB", (200, 200), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.ellipse([60, 60, 84, 84], outline=(0, 0, 0), width=1)
    rects = marks_core.detect_option_regions(img)
    assert len(rects) == 1
    x, y, _w, _h = rects[0]
    assert abs(x - 0.3) < 0.02 and abs(y - 0.3) < 0.02


def test_measure_marks_single_selection() -> None:
    tpl = _template()
    stu = _mark_x(tpl, col=2, row=0)
    res = marks_core.measure_marks(
        student_png=_png(stu),
        ink_png=None,
        template_png=_png(tpl),
        rects=marks_core.detect_option_regions(tpl),
    )
    scores = [s["score"] for s in res["scores"]]
    assert len(scores) == 8
    marked = marks_core.marked_indices(scores)
    assert marked == [2]
    assert scores[2] > marks_core.MARK_SCORE_THRESHOLD
    assert max(scores[:2] + scores[3:]) < marks_core.MARK_SCORE_THRESHOLD


def test_measure_marks_blank_scan_scores_zero() -> None:
    tpl = _template()
    res = marks_core.measure_marks(
        student_png=_png(tpl.copy()),
        ink_png=None,
        template_png=_png(tpl),
        rects=marks_core.detect_option_regions(tpl),
    )
    assert all(s["score"] == 0.0 for s in res["scores"])


def test_measure_marks_ink_variant_used_when_present() -> None:
    """A red-tinted ink image marks the box even when dark coverage is weak."""
    tpl = _template()
    stu = tpl.copy()
    d = ImageDraw.Draw(stu)
    x, y = _box_xy(1, 1)
    # Faint gray mark — below the dark threshold alone.
    d.line([x + 6, y + 6, x + BOX - 6, y + BOX - 6], fill=(200, 200, 200), width=5)
    ink = Image.new("RGB", (W, H), (255, 255, 255))
    di = ImageDraw.Draw(ink)
    di.rectangle([x + 4, y + 4, x + BOX - 4, y + BOX - 4], fill=(230, 40, 40))
    res = marks_core.measure_marks(
        student_png=_png(stu),
        ink_png=_png(ink),
        template_png=_png(tpl),
        rects=marks_core.detect_option_regions(tpl),
    )
    scores = [s["score"] for s in res["scores"]]
    assert marks_core.marked_indices(scores) == [5]  # row 1, col 1
    assert res["scores"][5]["red"] > res["scores"][5]["excess"]


def test_run_request_detect_options_returns_aligned_label_crops() -> None:
    tpl = _template()
    result = marks_core.run_request(
        {"op": "detect_options", "image_b64": base64.b64encode(_png(tpl)).decode()}
    )
    regions = result["regions"]
    crops = result["label_crops"]
    assert len(regions) == 8
    assert len(crops) == len(regions)
    # Every detected box gets a decodable PNG strip to its right.
    for crop in crops:
        assert isinstance(crop, str) and crop
        img = Image.open(io.BytesIO(base64.b64decode(crop)))
        assert img.size[0] > 0 and img.size[1] > 0


def test_label_crop_width_covers_word_labels() -> None:
    """Regression: narrow strips clipped the last glyph of word labels
    (``untainted`` → ``untainte``)."""
    img = Image.new("RGB", (335, 63), (255, 255, 255))
    d = ImageDraw.Draw(img)
    # Two hollow option boxes side by side, matching the real layout.
    for x in (22, 171):
        d.rectangle([x, 24, x + 17, 41], outline=(0, 0, 0), width=2)
    # Word-label ink after the right-hand box out to x=300 — wider than
    # the old 26%-of-width strip allowed.
    d.rectangle([200, 28, 300, 36], fill=(0, 0, 0))
    regions = [
        [22 / 335, 24 / 63, 17 / 335, 17 / 63],
        [171 / 335, 24 / 63, 17 / 335, 17 / 63],
    ]
    crops = marks_core._label_crop_pngs(img, regions)
    assert crops[1] is not None
    crop = Image.open(io.BytesIO(base64.b64decode(crops[1]))).convert("L")
    ink = crop.point(lambda p: 255 - p)
    bbox = ink.getbbox()
    assert bbox is not None
    # Ink must end inside the strip, not against its right edge.
    assert bbox[2] <= crop.width - 3


def test_run_request_detect_and_measure_roundtrip() -> None:
    tpl = _template()
    stu = _mark_x(tpl, col=0, row=1)
    rects = marks_core.detect_option_regions(tpl)
    detect = marks_core.run_request(
        {"op": "detect", "image_b64": base64.b64encode(_png(tpl)).decode()}
    )
    assert detect["regions"] == rects
    measure = marks_core.run_request(
        {
            "op": "measure",
            "student_b64": base64.b64encode(_png(stu)).decode(),
            "template_b64": base64.b64encode(_png(tpl)).decode(),
            "rects": rects,
        }
    )
    assert marks_core.marked_indices([s["score"] for s in measure["scores"]]) == [4]


def test_run_request_rejects_bad_input() -> None:
    import pytest

    with pytest.raises(marks_core.MarksCoreError):
        marks_core.run_request({"op": "bogus"})
    with pytest.raises(marks_core.MarksCoreError):
        marks_core.run_request(
            {
                "op": "measure",
                "student_b64": "!!",
                "template_b64": "eA==",
                "rects": [[0, 0, 1, 1]],
            }
        )
    with pytest.raises(marks_core.MarksCoreError):
        marks_core.run_request(
            {
                "op": "measure",
                "student_b64": "eA==",
                "template_b64": "eA==",
                "rects": [[0, 0]],
            }
        )
