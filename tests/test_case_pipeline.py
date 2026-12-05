from pathlib import Path

import xml.etree.ElementTree as ET

import pytest

from kr2akn.case.caseno import pack_header, parse_case_no, unpack_header
from kr2akn.case.emit import CaseEmitter
from kr2akn.case.reader import CaseReader
from kr2akn.errors import ParseError
from kr2akn.model import CaseDocument, CaseMeta
from kr2akn.validate.xsd import validate_xml

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic_case.xml"
AKN = "{http://docs.oasis-open.org/legaldocml/ns/akn/3.0}"


def _case():
    return CaseReader().parse(
        FIXTURE.read_bytes(),
        target="prec",
        fallback_id="999999",
        raw_sha256="test",
    )


def test_case_number_parse():
    number = parse_case_no("2025다12345")
    assert (number.year, number.code, number.serial) == (2025, "다", 12345)
    number = parse_case_no("2022헌마1312")
    assert (number.year, number.code, number.serial) == (2022, "헌마", 1312)
    number = parse_case_no("68다123")
    assert (number.year, number.code, number.serial) == (1968, "다", 123)


def test_case_number_takes_the_first_of_joined_cases():
    """precedent-kr lists merged cases in one string; never concatenate them."""
    joined = {
        "80스10, 11, 12, 13, 14, 15, 16, 17": (1980, "스", 10),
        "75므17,18": (1975, "므", 17),
        "93므621(본소),638(반소)": (1993, "므", 621),
        "2011고합165-1(분리)": (2011, "고합", 165),
        "4285민상169 내지 177": (1952, "민상", 169),
        "92후1165, 1172(병합), 1189(병합)": (1992, "후", 1165),
        "중해심제2008-26호": (2008, "중해심", 26),
    }
    for raw, expected in joined.items():
        number = parse_case_no(raw)
        assert (number.year, number.code, number.serial) == expected
        # The full source string is preserved for FRBR/caseNo.
        assert number.raw == raw


def test_case_number_year_falls_back_only_when_requested():
    """`4248민상1340` is a reporter citation, not a Dangi-year case number."""
    with pytest.raises(ParseError):
        parse_case_no("4248민상1340")
    number = parse_case_no("4248민상1340", fallback_year=1969)
    assert (number.year, number.code, number.serial) == (1969, "민상", 1340)
    assert number.year_fallback is True


def test_header_roundtrip():
    header = pack_header(court_id=0, year=2025, code_id=4, serial=12345, sentence_count=10, reference_count=3)
    unpacked = unpack_header(header)
    assert unpacked["court_id"] == 0
    assert unpacked["year"] == 2025
    assert unpacked["serial_no"] == 12345
    assert unpacked["sentence_count"] == 10
    assert unpacked["reference_count"] == 3
    assert unpacked["case_id"] == header >> 26


def test_header_matches_v3_layout():
    """Pin the exact 64-bit v3 bit layout.

    Regression guard: an earlier 43-bit draft layout used 20 bits for serial at
    [40:21], overflowing real serials above 1,048,575.
    """
    header = pack_header(court_id=90, year=2023, serial=599_999, sentence_count=25, reference_count=4)
    assert header == 0x0927BFB530064010
    assert ((header >> 40) & 0xFFFFFF) == 599_999  # serial 24b
    assert ((header >> 33) & 0x7F) == 90  # court 7b
    assert ((header >> 26) & 0x7F) == 2023 - 1947  # year 7b
    assert ((header >> 14) & 0xFFF) == 25  # N 12b
    assert ((header >> 2) & 0xFFF) == 4  # M 12b
    assert (header & 0x3) == 0  # reserved 2b


def test_header_accepts_serials_above_20_bits():
    """Real corpus contains serial 5,490,134 (2023가단5490134)."""
    number = parse_case_no("2023가단5490134")
    assert number.serial == 5_490_134
    header = pack_header(court_id=1, year=2023, serial=number.serial)
    assert unpack_header(header)["serial_no"] == 5_490_134


def test_case_reader_sections_and_refs():
    case = _case()
    assert case.meta.case_no == "2025다12345"
    assert case.meta.court == "대법원"
    assert case.meta.decision_date == "2025-08-13"
    kinds = [section.kind for section in case.sections]
    assert "arguments" in kinds
    assert "background" in kinds
    assert "introduction" in kinds
    assert "decision" in kinds
    assert "motivation" in kinds
    assert len(case.refs) == 4  # 3 article refs + 1 case ref
    assert case.case_header["courtId"] == 0
    assert case.case_header["caseCodeRaw"] == "다"
    assert case.case_header["serialNo"] == 12345


def test_case_emit_validates():
    case = _case()
    xml = CaseEmitter().emit(case)
    assert validate_xml(xml) == []
    root = ET.fromstring(xml)
    judgment = root.find(f"{AKN}judgment")
    assert judgment is not None
    assert judgment.attrib["name"] == "대법원 2025다12345"
    body = judgment.find(f"{AKN}judgmentBody")
    assert body is not None
    assert len(body.findall(f"{AKN}decision")) == 1
    assert len(body.findall(f"{AKN}motivation")) == 1
    refs = judgment.findall(f"{AKN}meta/{AKN}references/*")
    assert len(refs) == 4


def test_empty_case_body_still_valid():
    case = CaseDocument(
        meta=CaseMeta(
            case_id="1",
            case_no="2025다1",
            court="대법원",
            decision_date="2025-01-01",
            case_type="민사",
            target="prec",
        ),
        sections=[],
        case_header={"caseId43": 1},
    )
    xml = CaseEmitter().emit(case)
    assert validate_xml(xml) == []


def test_article_ref_list_markers_are_not_law_names():
    """`가.`/`나.` are list markers; they leaked into lawName before v1.1."""
    from kr2akn.case.refs import parse_article_refs

    refs = parse_article_refs(
        "가.\n \n 형법 제347조 / 나. \n 제347조, \n 어음법 제43조"
    )
    assert [(r.law_name, r.article_chain) for r in refs] == [
        ("형법", "제347조"),
        ("형법", "제347조"),  # 나. inherits 형법 across the `/` group
        ("어음법", "제43조"),
    ]


def test_article_ref_relative_law_inherits_and_decree_suffix():
    from kr2akn.case.refs import parse_article_refs

    refs = parse_article_refs(
        "민법 제750조, 같은 법 제751조, 같은법시행령 제3조, 동법 제2조"
    )
    assert [(r.law_name, r.article_chain) for r in refs] == [
        ("민법", "제750조"),
        ("민법", "제751조"),
        ("민법 시행령", "제3조"),
        ("민법", "제2조"),
    ]


def test_article_ref_drops_annotation_scraps():
    from kr2akn.case.refs import parse_article_refs

    refs = parse_article_refs("민법 제1조, 실효), 제2항")
    assert [(r.law_name, r.article_chain) for r in refs] == [
        ("민법", "제1조"),
        ("민법", "제1조 제2항"),  # bare 항 continues the previous article
    ]


def test_article_ref_strips_amendment_note_from_law():
    from kr2akn.case.refs import parse_article_refs

    refs = parse_article_refs(
        "구 회사정리법(2005. 3. 31. 법률 제7428호 채무자 회생 및 파산에 관한 법률 부칙) 제3조"
    )
    assert [(r.law_name, r.article_chain) for r in refs] == [("회사정리법", "제3조")]
