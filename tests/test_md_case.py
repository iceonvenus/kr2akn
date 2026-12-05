"""precedent-kr Markdown → AKN judgment: reader, batch, and eId guarantees."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from kr2akn.akn import AKN_NS
from kr2akn.akn2kr import decode_judgment
from kr2akn.case.caseno import build_document_identity
from kr2akn.case.emit import CaseEmitter
from kr2akn.case.frontmatter import parse_frontmatter_block, split_markdown
from kr2akn.case.md_batch import (
    BatchOptions,
    identity_suffixes,
    guard_output_dir,
    run_batch,
)
from kr2akn.case.md_reader import (
    MarkdownCaseReader,
    fallback_id_from_path,
    iter_case_files,
    normalize_case_no,
    normalize_court_name,
)
from kr2akn.case.registry import CourtRegistry
from kr2akn.cli import main
from kr2akn.errors import Kr2AknError, ParseError
from kr2akn.model import CaseDocument
from kr2akn.roundtrip import roundtrip_case
from kr2akn.validate.xsd import validate_xml

FIXTURES = Path(__file__).parent / "fixtures"
MARKDOWN = FIXTURES / "synthetic_case.md"
AKN = "{" + AKN_NS + "}"


def _case():
    return MarkdownCaseReader().parse_file(MARKDOWN, fallback_id="234331")


def _eids(xml_bytes: bytes) -> list[str]:
    return [m.decode() for m in re.findall(rb'\beId="([^"]+)"', xml_bytes)]


# --------------------------------------------------------------------------
# frontmatter
# --------------------------------------------------------------------------


def test_frontmatter_first_colon_wins_and_empty_list_is_blank():
    fields = parse_frontmatter_block(
        "판례일련번호: '145683'\n"
        "사건번호: 2000므1257(본소), 1264(반소)\n"
        "출처: https://www.law.go.kr/LSW/precInfoP.do?precSeq=145683\n"
        "첨부파일: []\n"
    )
    assert fields["판례일련번호"] == "145683"
    assert fields["사건번호"] == "2000므1257(본소), 1264(반소)"
    assert fields["출처"].startswith("https://www.law.go.kr/")
    assert fields["첨부파일"] == ""


def test_split_markdown_without_frontmatter_returns_body():
    fields, body = split_markdown("# 제목\n\n본문")
    assert fields == {}
    assert body == "# 제목\n\n본문"


def test_split_markdown_tolerates_bom_and_crlf():
    text = "\ufeff---\r\n판례일련번호: '1'\r\n---\r\n\r\n본문"
    fields, body = split_markdown(text)
    assert fields["판례일련번호"] == "1"
    assert body.strip() == "본문"


# --------------------------------------------------------------------------
# reader
# --------------------------------------------------------------------------


def test_reader_meta_mapping():
    case = _case()
    assert case.meta.case_id == "234331"
    assert case.meta.case_no == "2022다228704"
    assert case.meta.case_name == "손해배상(기)"
    assert case.meta.court == "대법원"
    assert case.meta.decision_date == "2023-03-09"
    assert case.meta.case_type == "민사"
    assert case.meta.decision_type == "판결"
    assert case.meta.target == "prec"
    assert case.meta.raw_sha256
    assert case.case_header["courtId"] == 0
    assert case.case_header["caseCodeRaw"] == "다"


def test_reader_section_fields():
    case = _case()
    assert case.issues and case.issues.startswith("[1] 범죄피해자")
    assert case.summary and case.summary.startswith("[1] 범죄피해자")
    assert case.ref_articles and "민법 제393조" in case.ref_articles
    assert case.ref_cases and "2017다228083" in case.ref_cases
    assert case.full_text and "상고이유를 판단한다." in case.full_text


def test_reader_builds_ordered_sections():
    case = _case()
    kinds = [section.kind for section in case.sections]
    headings = [section.heading for section in case.sections]
    assert kinds[:2] == ["arguments", "background"]
    assert headings[:2] == ["판시사항", "판결요지"]
    assert "introduction" in kinds
    assert "decision" in kinds
    assert "motivation" in kinds


def test_reader_paragraph_structure_keeps_one_p_per_source_line():
    case = _case()
    # 판결요지 has two hard-break lines -> two AKN paragraphs.
    summary = next(s for s in case.sections if s.heading == "판결요지")
    assert len([b for b in summary.text.split("\n\n") if b.strip()]) == 2


def test_reader_refs_article_and_case():
    case = _case()
    articles = [ref for ref in case.refs if ref.kind == "article"]
    cases = [ref for ref in case.refs if ref.kind == "case"]
    assert articles
    assert all(ref.href.startswith("urn:kr:law-name:") for ref in articles)
    assert [ref.case_no for ref in cases] == ["2017다228083"]


def test_reader_strips_bold_markers():
    text = MARKDOWN.read_text(encoding="utf-8").replace(
        "상고이유를 판단한다.",
        "**상고이유를** 판단한다.",
    )
    case = MarkdownCaseReader().parse_text(text)
    assert "**" not in (case.full_text or "")
    assert "상고이유를 판단한다." in (case.full_text or "")


def test_reader_requires_case_number():
    with pytest.raises(ParseError):
        MarkdownCaseReader().parse_text("---\n판례일련번호: '1'\n---\n\n## 판례내용\n본문")


def test_fallback_id_from_filename():
    assert fallback_id_from_path("대법원_1993-09-14_93므621_본소_638_반소_603333.md") == "603333"
    assert fallback_id_from_path("대법원_2023-03-09_2022다228704.md") is None


def test_normalize_court_name_variants():
    assert normalize_court_name("부산고등법원(창원)") == "부산고등법원"
    assert normalize_court_name("서울중앙지방법원") == "서울중앙지방법원"
    assert normalize_court_name("서울고법") == "서울고등법원"
    assert normalize_court_name("  ") is None


def test_normalize_court_name_expands_abbreviations_and_scope_suffixes():
    assert normalize_court_name("서울가법") == "서울가정법원"
    assert normalize_court_name("서울지법 동부지원") == "서울지방법원 동부지원"
    assert normalize_court_name("대전고법(청주)") == "대전고등법원"
    assert normalize_court_name("서울행정법원판결") == "서울행정법원"
    assert normalize_court_name("대구지법 안동지원 영주시법원") == "대구지방법원 안동지원"


def test_registry_resolves_historical_and_branch_courts():
    registry = CourtRegistry()
    # v1.1 adds historical courts/branch panels without renumbering v1 ids.
    assert registry.resolve("서울지방법원")["id"] == 108
    assert registry.resolve("서울민사지방법원")["id"] == 109
    assert registry.resolve("서울형사지법")["id"] == 110
    assert registry.resolve("부산고등법원창원재판부")["id"] == 111
    assert registry.resolve("광주고등법원전주부")["id"] == 112
    assert registry.resolve("고등군사법원")["id"] == 117
    assert registry.resolve("제3군사령부 보통군사법원")["id"] == 118
    # Existing courts keep their v1 ids.
    assert registry.resolve("서울가법")["id"] == 60
    assert registry.resolve("서울지법 남부지원")["id"] == 12
    assert registry.resolve("마산지방법원")["id"] == 48


def test_normalize_case_no_keeps_combined_numbers():
    assert normalize_case_no("93므621(본소),638(반소)") == "93므621(본소),638(반소)"
    assert normalize_case_no(None) is None


def test_iter_case_files_skips_the_corpus_readme(tmp_path):
    (tmp_path / "README.md").write_text("# 판례 저장소", encoding="utf-8")
    court = tmp_path / "민사" / "대법원"
    court.mkdir(parents=True)
    (court / "대법원_2024-01-01_2024다1.md").write_text("---\n---\n", encoding="utf-8")
    assert [p.name for p in iter_case_files(tmp_path)] == ["대법원_2024-01-01_2024다1.md"]


# --------------------------------------------------------------------------
# emission
# --------------------------------------------------------------------------


def test_emitted_document_is_xsd_valid():
    xml = CaseEmitter().emit(_case())
    assert validate_xml(xml) == []


def test_emitted_structure_matches_sections():
    case = _case()
    root = ET.fromstring(CaseEmitter().emit(case))
    judgment = root.find(f"{AKN}judgment")
    assert judgment is not None
    assert judgment.attrib["name"] == "대법원 2022다228704"
    body = judgment.find(f"{AKN}judgmentBody")
    tags = [child.tag.replace(AKN, "") for child in body]
    assert tags[0] == "arguments"
    assert tags[1] == "background"
    assert "introduction" in tags and "decision" in tags and "motivation" in tags
    headings = [
        (child.find(f"{AKN}heading").text if child.find(f"{AKN}heading") is not None else None)
        for child in body
    ]
    assert "판시사항" in headings and "판결요지" in headings


def test_reference_articles_become_passive_refs():
    root = ET.fromstring(CaseEmitter().emit(_case()))
    refs = root.findall(f"{AKN}judgment/{AKN}meta/{AKN}references/{AKN}passiveRef")
    jurisprudence = root.findall(f"{AKN}judgment/{AKN}meta/{AKN}references/{AKN}jurisprudence")
    assert refs
    assert jurisprudence
    assert all(ref.get("href") for ref in refs + jurisprudence)


def test_emitted_eids_are_unique():
    xml = CaseEmitter().emit(_case())
    eids = _eids(xml)
    assert eids
    assert len(eids) == len(set(eids))


def test_full_text_paragraphs_follow_source_lines():
    case = _case()
    root = ET.fromstring(CaseEmitter().emit(case))
    body = root.find(f"{AKN}judgment/{AKN}judgmentBody")
    introduction = [child for child in body if child.tag == f"{AKN}introduction"]
    motivation = [child for child in body if child.tag == f"{AKN}motivation"]
    decisions = [child for child in body if child.tag == f"{AKN}decision"]
    # Each 【marker】 opens its own section (원고 / 피고 / 주문 / 이유).
    assert len(introduction) == 2
    assert len(decisions) >= 1
    assert len(motivation) == 1
    intro_texts = [
        "".join(p.itertext())
        for section in introduction
        for p in section.findall(f"{AKN}p")
    ]
    assert any(text.startswith("원고 1 외 1인") for text in intro_texts)
    assert any(text.startswith("피고 1 외 1인") for text in intro_texts)
    motivation_texts = ["".join(p.itertext()) for p in motivation[0].findall(f"{AKN}p")]
    assert any(text.startswith("1. 사안의 개요") for text in motivation_texts)
    assert motivation_texts[-1].startswith("대법관")


def test_markdown_case_roundtrips_through_akn():
    case = _case()
    result = roundtrip_case(case, strict_model=True, preserve_source_text=True)
    assert result.equal, result.difference
    assert result.model_differences == ()


# --------------------------------------------------------------------------
# case identity
# --------------------------------------------------------------------------


def _case_with_suffix(suffix: str) -> CaseDocument:
    case = _case()
    case.meta.extra["identitySuffix"] = suffix
    return case


def test_identity_suffix_changes_frbr_uri_and_case_id():
    plain = CaseEmitter().emit(_case())
    qualified = CaseEmitter().emit(_case_with_suffix("s145683"))
    plain_uri = ET.fromstring(plain).find(f"{AKN}judgment/{AKN}meta/{AKN}identification/"
                                           f"{AKN}FRBRWork/{AKN}FRBRthis").attrib["value"]
    qual_uri = ET.fromstring(qualified).find(f"{AKN}judgment/{AKN}meta/{AKN}identification/"
                                             f"{AKN}FRBRWork/{AKN}FRBRthis").attrib["value"]
    assert plain_uri != qual_uri
    assert qual_uri.endswith("-s145683")
    header = ET.fromstring(qualified).find(
        f"{AKN}judgment/{AKN}meta/{AKN}proprietary/{{urn:kr:akn:ext:1}}caseHeader"
    )
    assert header.attrib["caseId"].endswith("-s145683")
    assert validate_xml(qualified) == []


def test_identity_suffix_survives_akn2kr():
    case = _case_with_suffix("s145683")
    decoded = decode_judgment(CaseEmitter().emit(case))
    assert decoded.meta.extra.get("identitySuffix") == "s145683"
    result = roundtrip_case(case, strict_model=True)
    assert result.equal


def test_build_document_identity_helpers():
    case = _case()
    base = case.case_header["caseId"]
    assert build_document_identity(case.case_header, case) == base
    case.meta.extra["identitySuffix"] = "x"
    assert build_document_identity(case.case_header, case) == f"{base}-x"


# --------------------------------------------------------------------------
# batch
# --------------------------------------------------------------------------


def _write_md(path: Path, **overrides) -> Path:
    """Write a small Markdown judgment with the given frontmatter values."""
    fields = {
        "판례일련번호": "1",
        "사건번호": "2023다1",
        "사건명": "테스트",
        "법원명": "대법원",
        "법원등급": "대법원",
        "사건종류": "민사",
        "출처": "https://example.test",
        "선고일자": "2023-01-01",
    }
    fields.update(overrides)
    front = "\n".join(f"{key}: {value}" for key, value in fields.items())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"---\n{front}\n---\n\n# {fields['사건명']}\n\n"
        "## 판시사항\n\n질문\n\n## 판결요지\n\n답변\n\n"
        "## 참조조문\n\n민법 제1조\n\n## 판례내용\n\n【이 유】\n  이유\n",
        encoding="utf-8",
    )
    return path


def test_identity_suffixes_only_for_duplicate_case_numbers(tmp_path):
    first = _write_md(tmp_path / "민사/대법원/대법원_1993-09-14_93므621.md", 판례일련번호="189959", 사건번호="93므621")
    second = _write_md(tmp_path / "민사/대법원/대법원_1993-09-14_93므621_2.md", 판례일련번호="603333", 사건번호="93므621")
    unique = _write_md(tmp_path / "민사/대법원/대법원_2023-01-01_2022다1.md", 판례일련번호="7", 사건번호="2022다1")
    suffixes = identity_suffixes([first, second, unique])
    assert suffixes[str(first)] == "s189959"
    assert suffixes[str(second)] == "s603333"
    assert str(unique) not in suffixes


def test_batch_resume_and_manifest(tmp_path):
    source = tmp_path / "src"
    _write_md(source / "민사/대법원/대법원_2023-01-01_2022다1.md", 판례일련번호="11", 사건번호="2022다1")
    _write_md(source / "민사/대법원/대법원_2023-01-01_2022다2.md", 판례일련번호="12", 사건번호="2022다2")
    out = tmp_path / "akn/prec_md"
    options = BatchOptions(source_dir=source, out_dir=out, validate=True)
    first = run_batch(options)
    assert (first.total, first.ok, first.failed) == (2, 2, 0)
    assert len(list(out.glob("*.akn.xml"))) == 2
    assert (out / "manifest.jsonl").exists()

    second = run_batch(options)
    assert second.skipped == 2
    assert second.ok == 0

    forced = run_batch(BatchOptions(source_dir=source, out_dir=out, force=True))
    assert forced.ok == 2
    # The manifest is append-only; replaying it still yields two cases.
    lines = [json.loads(line) for line in (out / "manifest.jsonl").read_text().splitlines() if line.strip()]
    assert {line["case_id"] for line in lines if line["status"] == "ok"} == {"11", "12"}


def test_batch_limit_and_filters(tmp_path):
    source = tmp_path / "src"
    _write_md(source / "민사/대법원/a.md", 판례일련번호="21", 사건번호="2022다21")
    _write_md(source / "형사/대법원/b.md", 판례일련번호="22", 사건번호="2022도22", 사건종류="형사")
    out = tmp_path / "out"
    result = run_batch(BatchOptions(source_dir=source, out_dir=out, case_type="민사"))
    assert result.ok == 1
    assert {p.name for p in out.glob("*.akn.xml")} == {"21.akn.xml"}

    out2 = tmp_path / "out2"
    result = run_batch(BatchOptions(source_dir=source, out_dir=out2, limit=1))
    assert result.total == 1


def test_batch_reports_parse_failures(tmp_path):
    source = tmp_path / "src"
    _write_md(source / "민사/대법원/good.md", 판례일련번호="31", 사건번호="2022다31")
    _write_md(source / "민사/대법원/bad.md", 판례일련번호="32", 사건번호="", 사건명="빈 사건번호")
    out = tmp_path / "out"
    result = run_batch(BatchOptions(source_dir=source, out_dir=out))
    assert result.ok == 1
    assert result.failed == 1
    assert result.error_kinds == {"missing_case_no": 1}


def test_batch_parallel_matches_serial(tmp_path):
    source = tmp_path / "src"
    for index in range(6):
        _write_md(
            source / f"민사/대법원/c{index}.md",
            판례일련번호=str(100 + index),
            사건번호=f"2023다{100 + index}",
        )
    serial_out = tmp_path / "serial"
    parallel_out = tmp_path / "parallel"
    serial = run_batch(BatchOptions(source_dir=source, out_dir=serial_out, workers=1, validate=True))
    parallel = run_batch(BatchOptions(source_dir=source, out_dir=parallel_out, workers=3, validate=True))
    assert serial.ok == parallel.ok == 6
    for path in sorted(serial_out.glob("*.akn.xml")):
        assert path.read_bytes() == (parallel_out / path.name).read_bytes()


def test_batch_duplicate_identity_gets_distinct_uris(tmp_path):
    source = tmp_path / "src"
    _write_md(source / "가사/대법원/a.md", 판례일련번호="41", 사건번호="93므621")
    _write_md(source / "가사/대법원/b.md", 판례일련번호="42", 사건번호="93므621")
    out = tmp_path / "out"
    result = run_batch(BatchOptions(source_dir=source, out_dir=out))
    assert result.ok == 2
    assert result.case_header_collisions == 0
    uris = set()
    for path in out.glob("*.akn.xml"):
        root = ET.fromstring(path.read_bytes())
        uris.add(root.find(f"{AKN}judgment/{AKN}meta/{AKN}identification/{AKN}FRBRWork/{AKN}FRBRthis").attrib["value"])
    assert len(uris) == 2


def test_batch_refuses_statute_directory(tmp_path):
    with pytest.raises(Kr2AknError):
        guard_output_dir(tmp_path / "akn")
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    (occupied / "000977.akn.xml").write_text("<akomaNtoso/>", encoding="utf-8")
    with pytest.raises(Kr2AknError):
        guard_output_dir(occupied)


def test_cli_emit_case_md_single_file(tmp_path):
    from kr2akn.akn import canonicalize

    out = tmp_path / "akn/prec_md"
    assert main([
        "emit-case-md",
        "--input", str(MARKDOWN),
        "--akn-out-dir", str(out),
        "--validate",
    ]) == 0
    first = CaseEmitter().emit(_case())
    second = (out / "234331.akn.xml").read_bytes()
    assert canonicalize(first) == canonicalize(second)


# --------------------------------------------------------------------------
# real corpus (opt-in)
# --------------------------------------------------------------------------

CORPUS_ENV = "PRECEDENT_KR_DIR"


def test_real_corpus_misna_supreme_court_sample(tmp_path):
    """10 민사/대법원 files from a local precedent-kr checkout, if present.

    Set ``PRECEDENT_KR_DIR`` to the checkout root to run this. The test
    converts ten files, validates each against the XSD, and checks the section
    structure and eId uniqueness expected from the batch exporter.
    """
    import os

    root = os.environ.get(CORPUS_ENV)
    if not root:
        pytest.skip(f"set {CORPUS_ENV} to a precedent-kr checkout")
    source = Path(root) / "민사" / "대법원"
    if not source.is_dir():
        pytest.skip(f"no 민사/대법원 under {root}")
    out = tmp_path / "akn/prec_md"
    result = run_batch(BatchOptions(
        source_dir=Path(root),
        out_dir=out,
        limit=10,
        case_type="민사",
        court_tier="대법원",
        validate=True,
    ))
    assert result.total == 10
    assert result.ok == 10, result.failures
    assert result.duplicate_eid == 0
    assert result.case_header_collisions == 0
    for path in out.glob("*.akn.xml"):
        xml = path.read_bytes()
        assert validate_xml(xml) == []
        eids = _eids(xml)
        assert len(eids) == len(set(eids))
        root_el = ET.fromstring(xml)
        body = root_el.find(f"{AKN}judgment/{AKN}judgmentBody")
        assert body is not None and len(body) > 0

