import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from kr2akn.akn2kr import decode_act
from kr2akn.case.caseno import build_case_header, sentence_count, split_sentences
from kr2akn.case.emit import CaseEmitter
from kr2akn.case.index import CaseIndex
from kr2akn.case.refs import parse_case_refs
from kr2akn.case.registry import (
    CaseCodeRegistry,
    code_data,
    validate_registry_data,
)
from kr2akn.errors import ParseError
from kr2akn.model import (
    Annex,
    CaseDocument,
    CaseMeta,
    CaseRef,
    LawMeta,
    RawLaw,
    Unit,
)
from kr2akn.roundtrip import roundtrip_law
from kr2akn.statute.emit import StatuteEmitter
from kr2akn.statute.reader import StatuteReader
from kr2akn.statute.table import parse_table
from kr2akn.validate.xsd import validate_xml

AKN = "{http://docs.oasis-open.org/legaldocml/ns/akn/3.0}"
FIXTURES = Path(__file__).parent / "fixtures"


def test_registry_data_is_consistent():
    assert validate_registry_data() == []


def test_court_registry_v11_extends_the_frozen_v1():
    reg_dir = Path(__file__).resolve().parents[1] / "src/kr2akn/registries"
    v1 = json.loads((reg_dir / "courts.v1.json").read_text(encoding="utf-8"))
    v11 = json.loads((reg_dir / "courts.v1.1.json").read_text(encoding="utf-8"))
    assert v1["frozen"] is True
    assert v11["frozen"] is False
    # v1.1 is additive: every v1 id keeps its name and tier.
    v1_ids = {c["id"]: (c["name"], c["tier"]) for c in v1["courts"]}
    v11_ids = {c["id"]: (c["name"], c["tier"]) for c in v11["courts"]}
    assert v1_ids.items() <= v11_ids.items()


def test_case_code_registry_covers_the_published_list():
    # The frozen v1 file must stay intact; `code_data()` may prefer v1.1.
    frozen = json.loads(
        (Path(__file__).resolve().parents[1] / "src/kr2akn/registries/case_codes.v1.json")
        .read_text(encoding="utf-8")
    )
    assert frozen["frozen"] is True
    assert frozen["source"]["row_count"] == 324
    assert len(frozen["codes"]) >= 300

    registry = CaseCodeRegistry()
    # Dense ordinals follow the published list order.
    assert registry.resolve("가단")["id"] == 0
    assert registry.resolve("가소")["id"] == 1
    assert registry.resolve("가합")["id"] == 2
    assert registry.resolve("간회단")["id"] == 3
    assert registry.resolve("카합")["code"] == "카합"
    assert registry.resolve("카허")["code"] == "카허"
    assert registry.resolve("헌마")["code"] == "헌마"
    # v1.1 additions measured in precedent-kr (tribunal / old civil codes).
    assert registry.resolve("지")["code"] == "지"
    assert registry.resolve("민")["code"] == "민"
    assert registry.resolve("중해심")["code"] == "중해심"
    assert registry.resolve("없는코드") is None
    with pytest.raises(ParseError):
        registry.resolve("없는코드", strict=True)


def test_unknown_court_can_be_strict_or_fallback():
    case = CaseDocument(
        meta=CaseMeta(
            case_id="1",
            case_no="2025다1",
            court="없는법원",
            case_type="민사",
            target="prec",
        )
    )
    fallback = build_case_header(case)
    assert fallback["courtId"] == 127
    assert fallback["unknownCourt"] is True

    with pytest.raises(ParseError):
        build_case_header(case, strict=True)


def test_sentence_splitter_ignores_dates_and_list_markers():
    text = (
        "대법원 2023. 5. 18. 선고 2023다45678 판결에 따른다.\n"
        "1. 첫째 문장이다.\n"
        "2. 둘째 문장이다."
    )
    assert split_sentences(text) == [
        "대법원 2023. 5. 18. 선고 2023다45678 판결에 따른다.",
        "첫째 문장이다.",
        "둘째 문장이다.",
    ]
    assert sentence_count(text) == 3


def test_sentence_splitter_keeps_quoted_and_abbreviated_text_together():
    text = (
        "그는 \"이 법은 시행된다. 다만 예외가 있다.\"라고 말했다. "
        "다음 문장이다. "
        "약어 No. 1과 pp. 3-4는 문장이 아니다. "
        "말줄임표……도 문장을 끊지 않는다."
    )
    assert split_sentences(text) == [
        "그는 \"이 법은 시행된다. 다만 예외가 있다.\"라고 말했다.",
        "다음 문장이다.",
        "약어 No. 1과 pp. 3-4는 문장이 아니다.",
        "말줄임표……도 문장을 끊지 않는다.",
    ]


def test_sentence_splitter_keeps_curly_quotes_together():
    text = (
        "약관은 “공제가입자는 손해를 배상한다. 다만 한도가 있다.”라고 "
        "정한다. 다음 문장이다."
    )
    assert split_sentences(text) == [
        "약관은 “공제가입자는 손해를 배상한다. 다만 한도가 있다.”라고 정한다.",
        "다음 문장이다.",
    ]


def test_case_header_reports_overflow_provenance():
    case = CaseDocument(
        meta=CaseMeta(
            case_id="1",
            case_no="2025다1",
            court="대법원",
            case_type="민사",
            target="prec",
        ),
        sections=[],
        refs=[],
        case_header={},
    )
    header = build_case_header(case)
    assert header["sentenceCountTotal"] == 0
    assert header["sentenceOverflow"] is False
    assert header["sentenceBlockCount"] == 1
    assert header["referenceCountTotal"] == 0
    assert header["referenceOverflow"] is False


def test_multi_case_reference_expands_shared_serial_prefix():
    refs = parse_case_refs(
        "대법원 1965. 8. 31. 선고 65다1311, 1312 판결, "
        "대법원 2002. 10. 11. 선고 2002다40098, 40104 판결"
    )
    assert [ref.case_no for ref in refs] == [
        "65다1311",
        "65다1312",
        "2002다40098",
        "2002다40104",
    ]
    assert refs[0].court == "대법원"
    assert refs[0].decision_date == "1965-08-31"


def test_case_reference_resolves_to_emitted_frbr_work_uri():
    target = CaseDocument(
        meta=CaseMeta(
            case_id="2",
            case_no="2024다2",
            court="대법원",
            case_type="민사",
            target="prec",
        ),
        case_header={"caseNo": "2024다2", "caseId43": "456"},
    )
    source = CaseDocument(
        meta=CaseMeta(
            case_id="1",
            case_no="2025다1",
            court="대법원",
            case_type="민사",
            target="prec",
        ),
        refs=[
            CaseRef(
                kind="case",
                raw="대법원 2024다2 판결",
                href="urn:kr:case:2024%EB%8B%A42",
                case_no="2024다2",
            )
        ],
        case_header={"caseNo": "2025다1", "caseId43": "123"},
    )
    index = CaseIndex.from_cases([source, target])
    xml = CaseEmitter(index).emit(source)
    assert validate_xml(xml) == []
    ref = ET.fromstring(xml).find(
        f"{AKN}judgment/{AKN}meta/{AKN}references/{AKN}jurisprudence"
    )
    assert ref is not None
    assert ref.attrib["href"] == "/akn/kr/judgment/456"


def test_table_handles_display_width_and_partial_header():
    text = (FIXTURES / "merged_annex_table.txt").read_text(encoding="utf-8")
    table = parse_table([line for line in text.splitlines() if line.strip()])
    assert table is not None
    rows = table["rows"]
    header = rows[0]["cells"]
    assert [(cell["text"], cell["rowspan"], cell["colspan"]) for cell in header] == [
        ("위반행위", 2, 1),
        ("근거 법조문", 2, 1),
        ("과태료", 1, 3),
    ]
    assert [cell["text"] for cell in rows[1]["cells"]] == [
        "1차 위반",
        "2차 위반",
        "3차 이상 위반",
    ]
    assert rows[2]["cells"][0]["text"].startswith("가. 법 제34조")


def test_table_recovers_real_multi_row_rowspan():
    # Excerpt of the public 위험물안전관리법 시행령 [별표 1] table: the
    # 유별/성질 cells span ten data rows, and the nested header uses colspan.
    text = (FIXTURES / "merged_annex_table_2.txt").read_text(encoding="utf-8")
    table = parse_table([line for line in text.splitlines() if line.strip()])
    assert table is not None
    rows = table["rows"]
    assert rows[0]["cells"][0]["colspan"] == 5
    assert [(cell["text"], cell["rowspan"], cell["colspan"]) for cell in rows[2]["cells"]] == [
        ("위험물", 1, 4),
        ("지정수량", 2, 1),
    ]
    assert [(cell["text"], cell["rowspan"], cell["colspan"]) for cell in rows[3]["cells"]] == [
        ("유별", 1, 1),
        ("성질", 1, 1),
        ("품명", 1, 2),
    ]
    assert rows[4]["cells"][0]["text"] == "제1류"
    assert rows[4]["cells"][0]["rowspan"] == 10
    assert rows[4]["cells"][1]["text"] == "산화성고체"
    assert rows[4]["cells"][1]["rowspan"] == 10
    assert rows[13]["cells"][0]["text"].startswith("10. 그 밖에")


def test_table_recovers_full_width_rowspan():
    lines = [
        "┏━━━┳━━━┳━━━┓",
        "┃ A ┃ B ┃ C ┃",
        "┣━━━╋━━━╋━━━┫",
        "┃ MERGED      ┃",
        "┃             ┃",
        "┗━━━┻━━━┻━━━┛",
    ]
    table = parse_table(lines)
    assert table is not None
    rows = table["rows"]
    assert len(rows) == 2
    assert rows[1]["cells"][0]["rowspan"] == 2
    assert rows[1]["cells"][0]["colspan"] == 3


def test_table_reconstructs_rowspan_and_colspan():
    lines = [
        "┏━━━┯━━━┯━━━┓",
        "┃ A │ B │ C ┃",
        "┠───┴───┼───┨",
        "┃ D     │ E ┃",
        "┠       ┼───┨",
        "┃       │ F ┃",
        "┗━━━━━━━┷━━━┛",
    ]
    table = parse_table(lines)
    assert table is not None
    rows = table["rows"]
    assert rows[1]["cells"][0]["colspan"] == 2
    assert rows[1]["cells"][0]["rowspan"] == 2
    assert [cell["text"] for cell in rows[2]["cells"]] == ["F"]


def test_annex_emit_keeps_merge_attributes_and_validates():
    text = "\n".join([
        "┏━━━┯━━━┯━━━┓",
        "┃ A │ B │ C ┃",
        "┠───┴───┼───┨",
        "┃ D     │ E ┃",
        "┗━━━━━━━┷━━━┛",
    ])
    law = RawLaw(
        meta=LawMeta(
            law_id="999999",
            law_name="합성법",
            law_type="법률",
            promulgation_date="2026-01-01",
            effective_date="2026-01-01",
        ),
        units=[
            Unit(
                level="ARTICLE",
                path="art_1",
                num="제1조",
                heading="목적",
                text="목적 조문.",
            )
        ],
        annexes=[Annex(label="별표 1", text=text, number=1, title="병합표")],
    )
    xml = StatuteEmitter().emit(law)
    assert validate_xml(xml) == []
    root = ET.fromstring(xml)
    cells = root.findall(f".//{AKN}attachments//{AKN}td")
    assert any(cell.attrib.get("colspan") == "2" for cell in cells)


def test_temporal_data_and_period_are_emitted():
    law = RawLaw(
        meta=LawMeta(
            law_id="999999",
            law_name="합성법",
            law_type="법률",
            promulgation_date="2025-12-01",
            effective_date="2026-01-01",
        ),
        units=[
            Unit(
                level="ARTICLE",
                path="art_1",
                num="제1조",
                heading="목적",
                text="목적 조문.",
                effective_date="2026-07-01",
            )
        ],
    )
    xml = StatuteEmitter().emit(law)
    assert validate_xml(xml) == []
    root = ET.fromstring(xml)
    groups = root.findall(f".//{AKN}meta/{AKN}temporalData/{AKN}temporalGroup")
    assert len(groups) == 3  # promulgation, law effective, unit effective
    body = root.find(f".//{AKN}body")
    assert body is not None
    assert body.attrib["period"] == "#period_20260101"
    article = root.find(f".//{AKN}article")
    assert article is not None
    assert article.attrib["period"] == "#period_20260701"


def test_temporal_interval_end_dates_are_emitted_and_decoded():
    law = RawLaw(
        meta=LawMeta(
            law_id="999999",
            law_name="합성법",
            law_type="법률",
            promulgation_date="2025-12-01",
            effective_date="2026-01-01",
            effective_end_date="2026-12-31",
        ),
        units=[
            Unit(
                level="ARTICLE",
                path="art_1",
                num="제1조",
                heading="목적",
                text="목적 조문.",
                effective_date="2026-07-01",
                effective_end_date="2027-06-30",
            )
        ],
    )
    xml = StatuteEmitter().emit(law)
    assert validate_xml(xml) == []
    root = ET.fromstring(xml)

    intervals = {
        group.attrib["eId"]: group.find(f"{AKN}timeInterval")
        for group in root.findall(
            f".//{AKN}meta/{AKN}temporalData/{AKN}temporalGroup"
        )
    }
    assert intervals["period_20260101_20261231"].attrib["end"] == (
        "#event_20261231"
    )
    assert intervals["period_20260701_20270630"].attrib["end"] == (
        "#event_20270630"
    )
    repeal_events = {
        event.attrib["date"]
        for event in root.findall(f".//{AKN}lifecycle/{AKN}eventRef")
        if event.attrib.get("type") == "repeal"
    }
    assert repeal_events == {"2026-12-31", "2027-06-30"}

    article = root.find(f".//{AKN}article")
    assert article is not None
    assert article.attrib["period"] == "#period_20260701_20270630"

    decoded = decode_act(xml)
    assert decoded.meta.effective_end_date == "2026-12-31"
    assert decoded.units[0].effective_end_date == "2027-06-30"
    result = roundtrip_law(law, strict_model=True)
    assert result.equal
    assert result.model_differences == ()


def test_reader_parses_raw_end_date_fields():
    xml = """
    <법령>
      <기본정보>
        <법령ID>999999</법령ID>
        <법령명_한글>합성법</법령명_한글>
        <공포일자>20260101</공포일자>
        <시행일자>20260101</시행일자>
        <시행종료일자>20261231</시행종료일자>
      </기본정보>
      <조문>
        <조문단위>
          <조문번호>1</조문번호>
          <조문여부>조문</조문여부>
          <조문내용>제1조(목적) 목적 조문.</조문내용>
          <조문시행일자>20260101</조문시행일자>
          <조문시행종료일자>20270630</조문시행종료일자>
        </조문단위>
      </조문>
    </법령>
    """.encode("utf-8")
    law = StatuteReader(keep_raw=False).parse(xml, fallback_law_id="999999")
    assert law.meta.effective_end_date == "2026-12-31"
    assert law.units[0].effective_end_date == "2027-06-30"
