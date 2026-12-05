from pathlib import Path

import json

from kr2akn.akn import canonicalize
from kr2akn.akn2kr import decode_act, decode_judgment
from kr2akn.case.emit import CaseEmitter
from kr2akn.case.reader import CaseReader
from kr2akn.cli import main
from kr2akn.model import Annex, Bylaw, CaseDocument, CaseMeta, LawMeta, RawLaw, Unit
from kr2akn.roundtrip import roundtrip_case, roundtrip_law
from kr2akn.statute.emit import StatuteEmitter
from kr2akn.statute.reader import StatuteReader
from kr2akn.statute.table import parse_annex_blocks
from kr2akn.validate.xsd import validate_xml

FIXTURES = Path(__file__).parent / "fixtures"
AKN = "{http://docs.oasis-open.org/legaldocml/ns/akn/3.0}"


def _law():
    return StatuteReader(keep_raw=False).parse(
        (FIXTURES / "synthetic_law.xml").read_bytes(),
        fallback_law_id="999999",
        raw_sha256="test",
    )


def _case():
    return CaseReader().parse(
        (FIXTURES / "synthetic_case.xml").read_bytes(),
        target="prec",
        fallback_id="999999",
        raw_sha256="test",
    )


def test_statute_roundtrip_is_canonical():
    law = _law()
    result = roundtrip_law(law)
    assert result.equal, result.difference
    first = StatuteEmitter().emit(law)
    assert validate_xml(first) == []
    second = StatuteEmitter().emit(decode_act(first))
    assert validate_xml(second) == []


def test_case_roundtrip_is_canonical():
    case = _case()
    result = roundtrip_case(case)
    assert result.equal, result.difference
    first = CaseEmitter().emit(case)
    assert validate_xml(first) == []
    second = CaseEmitter().emit(decode_judgment(first))
    assert validate_xml(second) == []


def test_akn2kr_act_reconstructs_model():
    law = _law()
    decoded = decode_act(StatuteEmitter().emit(law))

    assert decoded.meta.law_id == law.meta.law_id
    assert decoded.meta.law_name == law.meta.law_name
    assert decoded.meta.promulgation_date == law.meta.promulgation_date
    assert decoded.meta.effective_date == law.meta.effective_date
    assert decoded.meta.departments == law.meta.departments
    assert decoded.meta.contact_department_raw == law.meta.contact_department_raw

    original = {unit.path: unit for unit in law.iter_units()}
    rebuilt = {unit.path: unit for unit in decoded.iter_units()}
    assert set(rebuilt) == set(original)
    for path, unit in original.items():
        assert rebuilt[path].num == unit.num
        assert rebuilt[path].heading == unit.heading
        assert rebuilt[path].text == unit.text
        assert rebuilt[path].notes == unit.notes
        assert rebuilt[path].revision_type == unit.revision_type
        assert rebuilt[path].effective_date == unit.effective_date

    assert len(decoded.bylaws) == len(law.bylaws)
    assert decoded.bylaws[0].key == law.bylaws[0].key
    assert decoded.bylaws[0].preamble == law.bylaws[0].preamble
    assert [a.num for a in decoded.bylaws[0].articles] == [
        a.num for a in law.bylaws[0].articles
    ]
    assert len(decoded.annexes) == len(law.annexes)
    assert decoded.annexes[0].label == law.annexes[0].label


def test_akn2kr_judgment_reconstructs_model():
    case = _case()
    decoded = decode_judgment(CaseEmitter().emit(case))

    assert decoded.meta.case_id == case.meta.case_id
    assert decoded.meta.case_no == case.meta.case_no
    assert decoded.meta.court == case.meta.court
    assert decoded.meta.decision_date == case.meta.decision_date
    assert decoded.case_header == case.case_header
    assert [section.kind for section in decoded.sections] == [
        section.kind for section in case.sections
    ]
    assert [section.heading for section in decoded.sections] == [
        section.heading for section in case.sections
    ]
    assert [ref.case_no for ref in decoded.refs if ref.kind == "case"] == [
        ref.case_no for ref in case.refs if ref.kind == "case"
    ]
    assert [ref.raw for ref in decoded.refs] == [ref.raw for ref in case.refs]


def test_akn2kr_cli_writes_model_json(tmp_path):
    xml_path = tmp_path / "synthetic.akn.xml"
    out_path = tmp_path / "synthetic.json"
    xml_path.write_bytes(StatuteEmitter().emit(_law()))

    assert main(["akn2kr", "--input", str(xml_path), "--output", str(out_path)]) == 0
    text = out_path.read_text(encoding="utf-8")
    assert '"schema_version": "kr2akn.raw-law.v1"' in text
    assert '"law_id": "999999"' in text


def test_strict_model_roundtrip_with_source_text():
    law = _law()
    result = roundtrip_law(law, strict_model=True, preserve_source_text=True)
    assert result.equal
    assert result.model_differences == ()

    case = _case()
    result = roundtrip_case(case, strict_model=True, preserve_source_text=True)
    assert result.equal
    assert result.model_differences == ()


def test_strict_model_reports_missing_source_text():
    law = RawLaw(
        meta=LawMeta(
            law_id="999999",
            law_name="합성법",
            promulgation_date="2026-01-01",
            effective_date="2026-01-01",
        ),
        bylaws=[
            Bylaw(
                text="제1조 (시행일) 이 법은 시행한다.",
                articles=[
                    Unit(
                        level="ARTICLE",
                        path="hcontainer_buchik_1__art_1",
                        num="제1조",
                        heading="시행일",
                        text="이 법은 시행한다.",
                    )
                ],
            )
        ],
    )
    result = roundtrip_law(law, strict_model=True)
    assert result.equal
    assert any("bylaws" in difference for difference in result.model_differences)


def test_preserve_source_text_restores_bylaw_and_case_text():
    law = _law()
    decoded = decode_act(StatuteEmitter().emit(law, preserve_source_text=True))
    assert [bylaw.text for bylaw in decoded.bylaws] == [
        bylaw.text for bylaw in law.bylaws
    ]
    assert [bylaw.preamble for bylaw in decoded.bylaws] == [
        bylaw.preamble for bylaw in law.bylaws
    ]

    case = _case()
    decoded_case = decode_judgment(CaseEmitter().emit(case, preserve_source_text=True))
    assert decoded_case.full_text == case.full_text
    assert decoded_case.issues == case.issues
    assert decoded_case.summary == case.summary


def test_empty_case_fallback_section_is_not_decoded():
    case = CaseDocument(
        meta=CaseMeta(case_id="1", case_no="2025다1", court="대법원", target="prec"),
        sections=[],
        full_text=None,
    )
    case.case_header = {"caseNo": "2025다1", "caseId43": "1"}
    xml = CaseEmitter().emit(case)
    assert validate_xml(xml) == []
    decoded = decode_judgment(xml)
    assert decoded.sections == []


def test_model_json_roundtrip_preserves_emission(tmp_path):
    law = _law()
    decoded = decode_act(StatuteEmitter().emit(law))
    model_path = tmp_path / "law.json"
    model_path.write_text(
        json.dumps(decoded.to_dict(), ensure_ascii=False),
        encoding="utf-8",
    )

    assert main([
        "emit",
        "--model", str(model_path),
        "--data-dir", str(tmp_path / "data"),
        "--validate",
    ]) == 0

    first = StatuteEmitter().emit(law)
    second = (tmp_path / "data" / "akn" / "999999.akn.xml").read_bytes()
    assert canonicalize(first) == canonicalize(second)


def test_model_json_roundtrip_preserves_judgment(tmp_path):
    case = _case()
    decoded = decode_judgment(CaseEmitter().emit(case))
    model_path = tmp_path / "case.json"
    model_path.write_text(
        json.dumps(decoded.to_dict(), ensure_ascii=False),
        encoding="utf-8",
    )

    assert main([
        "emit-case",
        "--model", str(model_path),
        "--data-dir", str(tmp_path / "data"),
        "--validate",
    ]) == 0

    first = CaseEmitter().emit(case)
    second = (tmp_path / "data" / "akn" / "prec" / "999999.akn.xml").read_bytes()
    assert canonicalize(first) == canonicalize(second)


def test_merged_table_survives_roundtrip():
    text = "\n".join([
        "┏━━━┯━━━┯━━━┓",
        "┃ A │ B │ C ┃",
        "┠───┴───┼───┨",
        "┃ D     │ E ┃",
        "┠       ┼───┨",
        "┃       │ F ┃",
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
    assert roundtrip_law(law).equal

    decoded = decode_act(StatuteEmitter().emit(law))
    blocks = parse_annex_blocks(decoded.annexes[0].text)
    table = next(block for block in blocks if block["type"] == "table")
    assert table["rows"][1]["cells"][0]["colspan"] == 2
    assert table["rows"][1]["cells"][0]["rowspan"] == 2
    assert [cell["text"] for cell in table["rows"][2]["cells"]] == ["F"]


def test_akn2kr_act_without_provenance_uses_frbr():
    law = _law()
    xml = StatuteEmitter().emit(law)
    import xml.etree.ElementTree as ET

    root = ET.fromstring(xml)
    act = root.find(f"{AKN}act")
    assert act is not None
    meta = act.find(f"{AKN}meta")
    assert meta is not None
    proprietary = meta.find(f"{AKN}proprietary")
    assert proprietary is not None
    meta.remove(proprietary)
    stripped = ET.tostring(root, encoding="utf-8")

    decoded = decode_act(stripped)
    assert decoded.meta.law_id == law.meta.law_id
    assert decoded.meta.law_name == law.meta.law_name
    assert decoded.meta.law_type == law.meta.law_type
    assert decoded.meta.promulgation_date == law.meta.promulgation_date
    assert decoded.meta.effective_date == law.meta.effective_date
    assert [unit.path for unit in decoded.iter_units()] == [
        unit.path for unit in law.iter_units()
    ]


def test_akn2kr_judgment_without_provenance_uses_frbr():
    case = _case()
    xml = CaseEmitter().emit(case)
    # Strip the kr: provenance to emulate a third-party AKN judgment.
    import xml.etree.ElementTree as ET

    root = ET.fromstring(xml)
    judgment = root.find(f"{AKN}judgment")
    assert judgment is not None
    meta = judgment.find(f"{AKN}meta")
    assert meta is not None
    proprietary = meta.find(f"{AKN}proprietary")
    assert proprietary is not None
    meta.remove(proprietary)
    stripped = ET.tostring(root, encoding="utf-8")

    decoded = decode_judgment(stripped)
    assert decoded.meta.case_no == case.meta.case_no
    assert decoded.meta.court == case.meta.court
    assert decoded.meta.decision_date == case.meta.decision_date


def test_roundtrip_reports_difference_for_tampered_akn():
    case = _case()
    emitter = CaseEmitter()
    first = emitter.emit(case)
    tampered = first.replace("합성 사건".encode(), "다른 사건".encode())
    assert tampered != first

    from kr2akn.roundtrip import _compare

    result = _compare("judgment", "999999", first, tampered)
    assert result.equal is False
    assert result.difference
