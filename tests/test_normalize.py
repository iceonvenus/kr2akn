from kr2akn.normalize import (
    ascii_label,
    extract_article_title,
    extract_heading_lines,
    parse_article_label,
    parse_date,
    split_revision_notes,
    strip_leading_marker,
)


def test_parse_date():
    assert parse_date("20260101") == "2026-01-01"
    assert parse_date("2026.1.1") == "2026-01-01"
    assert parse_date("") is None


def test_heading_lines():
    assert extract_heading_lines("제1편 총칙") == [("편", 1, 0, "제1편", "총칙")]
    assert extract_heading_lines("제2장 인\n제1절 능력") == [
        ("장", 2, 0, "제2장", "인"),
        ("절", 1, 0, "제1절", "능력"),
    ]
    assert extract_heading_lines("제9절의2 여행계약") == [
        ("절", 9, 2, "제9절의2", "여행계약")
    ]
    assert extract_heading_lines("제1항 협의상 파양") == [
        ("항", 1, 0, "제1항", "협의상 파양")
    ]


def test_article_label_and_title():
    assert parse_article_label("제4조의2") == (4, 2)
    assert extract_article_title("제4조의2(특례) 본문") == "특례"
    assert strip_leading_marker("① 첫째", "PARAGRAPH", "1") == "첫째"
    assert strip_leading_marker("2. 둘째", "POINT", "2") == "둘째"
    assert strip_leading_marker("가. 셋째", "INDENT", "가") == "셋째"


def test_revision_notes():
    body, notes = split_revision_notes("본문 <개정 2009.2.6>")
    assert body == "본문"
    assert notes == ["<개정 2009.2.6>"]


def test_ascii_label():
    assert ascii_label("가") == "ga"
    assert ascii_label("나") == "na"
    assert ascii_label("1") == "1"
