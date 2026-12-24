"""Deterministic synthetic PDF generation for offline fixtures.

These builders emit minimal valid PDF 1.4 documents with correct xref
tables so fixtures are real multi-page PDFs without a generation
dependency (validation uses pypdf per ADR 0018). Output is byte-for-byte
deterministic for identical inputs.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class PdfPage:
    heading: str
    lines: tuple[str, ...] = ()


def _escape_pdf_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_pdf(pages: list[PdfPage], *, media_box: tuple[float, float] = (612.0, 792.0)) -> bytes:
    """Build a deterministic multi-page PDF.

    Each page renders its heading and lines in a standard Helvetica font.
    ``media_box`` is the (width, height) in points applied to every page.
    """
    objects: list[bytes] = []

    def add(obj: bytes) -> int:
        objects.append(obj)
        return len(objects)

    page_ids: list[int] = []
    content_ids: list[int] = []

    # Object order: catalog, pages tree, then per-page page+content pairs,
    # then the shared font. Kids are referenced before they exist, which is
    # fine because xref offsets are resolved after all objects are built.
    catalog_id = add(b"")
    pages_id = add(b"")
    font_id = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for _ in pages:
        content_ids.append(add(b""))
        page_ids.append(add(b""))

    kids = b" ".join(f"{pid} 0 R".encode() for pid in page_ids)
    objects[catalog_id - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id
    objects[pages_id - 1] = (
        b"<< /Type /Pages /Kids [" + kids + b"] /Count " + str(len(pages)).encode() + b" >>"
    )

    for i, page in enumerate(pages):
        lines = [f"BT /F1 18 Tf 72 720 Td ({_escape_pdf_text(page.heading)}) Tj ET"]
        y = 690
        for line in page.lines:
            lines.append(f"BT /F1 11 Tf 72 {y} Td ({_escape_pdf_text(line)}) Tj ET")
            y -= 18
        stream = "\n".join(lines).encode("latin-1")
        objects[content_ids[i] - 1] = (
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
        objects[page_ids[i] - 1] = (
            b"<< /Type /Page /Parent "
            + str(pages_id).encode()
            + b" 0 R /MediaBox [0 0 "
            + f"{media_box[0]:g} {media_box[1]:g}".encode()
            + b"] /Resources << /Font << /F1 "
            + str(font_id).encode()
            + b" 0 R >> >> /Contents "
            + str(content_ids[i]).encode()
            + b" 0 R >>"
        )

    return _assemble(objects, catalog_id)


def _assemble(objects: list[bytes], catalog_id: int) -> bytes:
    # Serialize numbered indirect objects with a correct xref table.
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n"
    ).encode()
    return bytes(out)


def count_pdf_pages(pdf_bytes: bytes) -> int:
    """Count page objects; used by fixture tests (no PDF lib required)."""
    return pdf_bytes.count(b"/Type /Page ")


def build_type3_pdf(pages: list[str], *, media_box: tuple[float, float] = (612.0, 792.0)) -> bytes:
    """Build a PDF whose text uses a Type3 font with digit glyph names.

    This reproduces — with entirely synthetic content — the structure of
    a real-world extraction-hostile document: the glyphs are named
    ``/0``, ``/1``, ``/2``, ... and the font carries NO ToUnicode
    mapping, so the text layer is unrecoverable by construction and
    extractors can only echo the meaningless glyph names. Every
    character of ``pages`` is drawn as a small filled rectangle, so the
    pages render visibly even though their "text" is noise.
    """
    # Assign each distinct character a sequential digit glyph name and a
    # character code starting at 33 (avoiding the ASCII control range;
    # the codes themselves carry no meaning).
    glyph_for: dict[str, int] = {}
    for page in pages:
        for char in page:
            if char not in glyph_for:
                glyph_for[char] = len(glyph_for)
    count = len(glyph_for)
    first_char = 33
    if count > 223:
        raise ValueError("type3 fixture supports at most 223 distinct characters")
    code_for = {char: first_char + index for char, index in glyph_for.items()}

    objects: list[bytes] = []

    def add(obj: bytes) -> int:
        objects.append(obj)
        return len(objects)

    catalog_id = add(b"")
    pages_id = add(b"")
    # One tiny charproc stream per glyph: a filled rectangle drawn in
    # glyph space, so the page visibly renders despite the broken text
    # layer.
    charproc_ids: list[int] = []
    for _ in range(count):
        stream = b"500 0 0 0 500 600 d1\n100 0 300 600 re\nf\n"
        charproc_ids.append(
            add(
                b"<< /Length "
                + str(len(stream)).encode()
                + b" >>\nstream\n"
                + stream
                + b"endstream"
            )
        )
    font_id = add(b"")
    content_ids: list[int] = []
    page_ids: list[int] = []
    for _ in pages:
        content_ids.append(add(b""))
        page_ids.append(add(b""))

    kids = b" ".join(f"{pid} 0 R".encode() for pid in page_ids)
    objects[catalog_id - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id
    objects[pages_id - 1] = (
        b"<< /Type /Pages /Kids [" + kids + b"] /Count " + str(len(pages)).encode() + b" >>"
    )

    ordered_chars = sorted(glyph_for, key=lambda c: glyph_for[c])
    charprocs = b" ".join(
        b"/"
        + str(glyph_for[c]).encode()
        + b" "
        + str(charproc_ids[glyph_for[c]]).encode()
        + b" 0 R"
        for c in ordered_chars
    )
    differences = (
        b"["
        + str(first_char).encode()
        + b" "
        + b" ".join(b"/" + str(glyph_for[c]).encode() for c in ordered_chars)
        + b"]"
    )
    widths = b" ".join(b"500" for _ in range(count))
    # Deliberately NO /ToUnicode key — that absence is the whole point
    # of the fixture.
    objects[font_id - 1] = (
        b"<< /Type /Font /Subtype /Type3 /FontBBox [0 0 500 600] "
        b"/FontMatrix [0.001 0 0 0.001 0 0] /CharProcs << "
        + charprocs
        + b" >> /Encoding << /Type /Encoding /Differences "
        + differences
        + b" >> /FirstChar "
        + str(first_char).encode()
        + b" /LastChar "
        + str(first_char + count - 1).encode()
        + b" /Widths ["
        + widths
        + b"] /Resources << >> >>"
    )

    for i, page in enumerate(pages):
        hexes = " ".join(f"{code_for[c]:02x}" for c in page)
        stream = f"BT /F1 18 Tf 72 720 Td <{hexes}> Tj ET".encode()
        objects[content_ids[i] - 1] = (
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
        objects[page_ids[i] - 1] = (
            b"<< /Type /Page /Parent "
            + str(pages_id).encode()
            + b" 0 R /MediaBox [0 0 "
            + f"{media_box[0]:g} {media_box[1]:g}".encode()
            + b"] /Resources << /Font << /F1 "
            + str(font_id).encode()
            + b" 0 R >> >> /Contents "
            + str(content_ids[i]).encode()
            + b" 0 R >>"
        )

    return _assemble(objects, catalog_id)
