"""Unit tests for extraction-quality garbage detection.

Garbage samples are synthesized here in the style of the observed
real-world failure (Type3 fonts whose glyph names are ``/0``, ``/1``
with no ToUnicode mapping) — no real document content is reproduced.
"""

from apps.lms.text_quality import (
    CONTROL_SOUP_MIN_CHARS,
    GLYPH_ECHO_MIN_TOKENS,
    is_garbage_text,
)


def _glyph_echo(words: int = 60) -> str:
    """Synthesized glyph-name echo in the style of the real failure."""
    out: list[str] = []
    for counter in range(words):
        length = 2 + counter % 5
        token = "".join(f"/{(counter + n) % 40}" for n in range(length))
        out.append(token)
    return " ".join(out)


class TestGlyphEchoDetection:
    def test_pure_echo_is_garbage(self) -> None:
        assert is_garbage_text(_glyph_echo())

    def test_echo_with_newlines_and_indentation_is_garbage(self) -> None:
        # Real extraction interleaves the echo with whitespace layout.
        text = _glyph_echo().replace(" ", "\n   ", 15)
        assert is_garbage_text(text)

    def test_echo_with_scattered_real_words_is_still_garbage(self) -> None:
        # The real documents mix in a little real text (a Type0-font
        # heading, page furniture); the echo still dominates.
        echo = _glyph_echo().split()
        echo.insert(10, "PROCEEDINGS")
        echo.insert(30, "2024")
        assert is_garbage_text(" ".join(echo))

    def test_short_echo_is_not_garbage(self) -> None:
        # Below the token/length evidence floor nothing is condemned.
        assert not is_garbage_text("/0/1 /2 /3")
        assert not is_garbage_text("")


class TestControlSoupDetection:
    def test_control_character_soup_is_garbage(self) -> None:
        text = "".join(chr(i % 8 + 1) for i in range(200))
        assert is_garbage_text(text)

    def test_replacement_char_soup_is_garbage(self) -> None:
        assert is_garbage_text("\ufffd" * 50 + " " + "\ufffd" * 50)

    def test_mixed_control_and_letters_at_extreme_density(self) -> None:
        text = ("ab\x01\x02\x03" * 30)[:200]
        # 60% garbage characters — extreme by any measure.
        assert is_garbage_text(text)

    def test_sparse_control_characters_are_not_garbage(self) -> None:
        # A stray control character in otherwise real text must never
        # condemn it.
        text = "The quick brown fox jumps over the lazy dog. " * 4 + "\x01"
        assert not is_garbage_text(text)

    def test_few_control_chars_below_absolute_floor(self) -> None:
        text = "\x01\x02\x03 " + "x" * 150
        assert not is_garbage_text(text)


class TestLegitimateTextPasses:
    def test_english_prose(self) -> None:
        text = (
            "The quick brown fox jumps over the lazy dog. Pack my box with "
            "five dozen liquor jugs. How vexingly quick daft zebras jump! "
        ) * 3
        assert not is_garbage_text(text)

    def test_cjk_text(self) -> None:
        assert not is_garbage_text("。" * 10)
        assert not is_garbage_text("，。" * 8)  # noqa: RUF001
        assert not is_garbage_text("이것은 테스트 문서입니다. " * 10)

    def test_non_latin_scripts(self) -> None:
        assert not is_garbage_text("यह एक परीक्षण दस्तावेज़ है। " * 6)
        assert not is_garbage_text("هذا نص تجريبي باللغة العربية. " * 8)

    def test_math_heavy_text_with_fractions(self) -> None:
        # Fractions and division are digit-first; they must not read as
        # glyph-name echo.
        text = (
            "Compute 1/2 + 3/4 = 5/4, then 7/8 - 1/3 = 13/24. For all x/y "
            "ratios where 2/3 <= a/b <= 4/5, the series 1/1 + 1/2 + 1/4 "
            "converges to 2. "
        ) * 3
        assert not is_garbage_text(text)

    def test_dates_and_slash_separated_numbers(self) -> None:
        text = "Due dates: 12/31/2024, 1/15/2025, 2/28/2025. Grades: 45/50, 38/40. " * 4
        assert not is_garbage_text(text)

    def test_code_fragments(self) -> None:
        text = (
            "def average(values):\n"
            "    return sum(values) / len(values) / scaling / factor\n"
            "path = root / 'out' / 'results.csv'\n"
            "print(f'{x/y:.2f}')\n"
        ) * 4
        assert not is_garbage_text(text)

    def test_unix_paths(self) -> None:
        text = "/usr/bin/env /etc/passwd /var/log/syslog /home/user/file.txt " * 6
        assert not is_garbage_text(text)

    def test_ocr_text_with_imperfect_spacing(self) -> None:
        text = (
            "Th3 qu1ck  br0wn fx  jumos ov3r the lzay d0g.\n"
            "0cr 0ften pr0duces 1mp3rfect spaclng and 0ccasional  m1stakes! "
        ) * 3
        assert not is_garbage_text(text)

    def test_text_with_soft_hyphens_and_zwj(self) -> None:
        # Cf characters occur legitimately and must not count as garbage.
        text = "hy­phen­ation ex­am­ple with re­al words " * 5 + "‍"
        assert not is_garbage_text(text)

    def test_page_with_form_feed_separators(self) -> None:
        text = "First line of real extracted prose here.\x0cSecond line follows. " * 2
        assert not is_garbage_text(text)

    def test_barely_legible_short_text_passes(self) -> None:
        # Thin extractions are a separate honest case handled by the
        # pipeline, never garbage.
        assert not is_garbage_text("ok")


class TestThresholdsAreSane:
    def test_glyph_token_floor_is_evasive_of_incidental_matches(self) -> None:
        assert GLYPH_ECHO_MIN_TOKENS >= 10

    def test_control_floor_is_absolute_not_just_relative(self) -> None:
        assert CONTROL_SOUP_MIN_CHARS >= 8
