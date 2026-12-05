from pathlib import Path

import xml.etree.ElementTree as ET

from kr2akn.statute.reader import StatuteReader
from kr2akn.statute.schema_report import build_schema_report

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic_law.xml"


def _parse():
    data = FIXTURE.read_bytes()
    reader = StatuteReader(keep_raw=True)
    law = reader.parse(data, fallback_law_id="999999", raw_sha256="test")
    root = ET.fromstring(data)
    return law, root


def test_meta():
    law, _ = _parse()
    assert law.meta.law_id == "999999"
    assert law.meta.law_name == "합성법"
    assert law.meta.law_type == "법률"
    assert law.meta.promulgation_date == "2026-01-01"
    assert law.meta.effective_date == "2026-01-01"
    assert [d["name"] for d in law.meta.departments] == ["법무심의관실", "주택임대차기획팀"]


def test_hierarchy():
    law, _ = _parse()
    assert [u.level for u in law.units] == ["PART"]
    part = law.units[0]
    assert [u.level for u in part.children] == ["CHAPTER"]
    chapter = part.children[0]
    assert part.path == "part_1"
    assert chapter.path == "part_1__chp_1"
    assert [u.level for u in chapter.children] == ["ARTICLE", "ARTICLE", "ARTICLE", "ARTICLE"]
    assert chapter.children[0].path == "part_1__chp_1__art_1"
    assert chapter.children[0].heading == "목적"


def test_paragraph_point_indent():
    law, _ = _parse()
    article2 = law.units[0].children[0].children[1]
    assert article2.path.endswith("art_2")
    assert len(article2.children) == 2
    para2 = article2.children[1]
    assert para2.level == "PARAGRAPH"
    assert para2.num == "②"
    assert para2.text.startswith('"판례"')
    assert len(para2.children) == 2
    point1 = para2.children[0]
    assert point1.level == "POINT"
    assert point1.num == "1."
    assert [c.level for c in point1.children] == ["INDENT", "INDENT"]
    assert point1.children[0].num == "가."


def test_empty_hang_promotes_direct_points():
    law, _ = _parse()
    article3 = law.units[0].children[0].children[2]
    assert article3.path.endswith("art_3")
    assert [c.level for c in article3.children] == ["POINT", "POINT"]
    assert article3.children[0].num == "1."


def test_article_branch_and_notes():
    law, _ = _parse()
    article4 = law.units[0].children[0].children[3]
    assert article4.path.endswith("art_4-2")
    assert article4.num == "제4조의2"
    assert article4.notes == ["[신설 2020.1.1]"]


def test_bylaws_and_annexes():
    law, _ = _parse()
    assert len(law.bylaws) == 1
    assert "시행일" in law.bylaws[0].text
    assert len(law.bylaws[0].articles) == 2
    assert law.bylaws[0].articles[0].num == "제1조"
    assert law.bylaws[0].articles[1].heading == "경과조치"
    assert len(law.annexes) == 2
    assert law.annexes[0].label == "별표 1"
    assert law.annexes[0].title == "적용 범위"
    assert law.annexes[1].label == "별표"
    assert law.annexes[1].number is None
    assert law.annexes[1].title == "신체장해등급표"


def test_schema_report():
    law, root = _parse()
    report = build_schema_report(root, law, raw_sha256="test", raw_bytes=123)
    assert report["unit_counts"]["ARTICLE"] == 4
    assert report["unit_counts"]["PARAGRAPH"] == 2
    assert report["unit_counts"]["POINT"] == 4
    assert report["unit_counts"]["INDENT"] == 2
    assert report["raw_tag_counts"]["조문단위"] == 6
    assert report["raw_counts"]["articles"] == 4
    assert report["raw_counts"]["headings"] == 2
    assert report["raw_counts"]["annexes"] == 2
    assert report["consistency"] == {
        "articles": True,
        "headings": True,
        "paragraphs": True,
        "points": True,
        "indents": True,
        "bylaws": True,
        "annexes": True,
    }
    assert report["warnings"] == []


def test_branch_heading_and_point_branch():
    from kr2akn.normalize import extract_heading_lines
    from kr2akn.statute.reader import StatuteReader

    assert extract_heading_lines("제9절의2 여행계약")[0][2] == 2
    law, _ = _parse()
    article2 = law.units[0].children[0].children[1]
    point = article2.children[1].children[0]
    assert point.path.endswith("point_1")
    assert point.num == "1."
