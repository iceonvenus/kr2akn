"""precedent-kr Markdown → :class:`CaseDocument`.

precedent-kr stores one judgment per Markdown file::

    ---
    판례일련번호: '234331'
    사건번호: 2022다228704
    사건명: 손해배상(기)
    법원명: 대법원
    법원등급: 대법원
    사건종류: 민사
    출처: https://www.law.go.kr/LSW/precInfoP.do?precSeq=234331
    첨부파일: []
    선고일자: 2023-03-09
    ---

    # 손해배상(기)

    ## 판시사항
    ...
    ## 판결요지
    ...
    ## 참조조문
    ...
    ## 참조판례
    ...
    ## 판례내용
    ...

The two ``##`` section names that the 법제처 XML reader calls ``issues`` and
``summary`` (``판시사항`` / ``판결요지``) and the three body sections
(``참조조문`` / ``참조판례`` / ``판례내용``) map 1:1 onto ``CaseReader``
fields, so the existing ``build_sections`` / ``parse_refs`` /
``build_case_header`` pipeline is reused unchanged.

Two Markdown-specific normalizations are applied before the text reaches the
existing helpers:

* **Line structure.** The XML source puts ``<br/>`` between paragraphs; the
  Markdown body uses a hard line break (one ``\\n``) for the same position.
  ``build_sections`` only splits paragraphs on blank lines, so runs of single
  newlines are turned into blank-line blocks. Both forms therefore produce the
  same section/paragraph structure.
* **Inline emphasis.** ``**bold**`` and ``*italic*`` markers are removed; the
  inline text is preserved verbatim otherwise (``refs.py`` consumes the
  reference sections as-is).
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Optional

from kr2akn.case.caseno import build_case_header
from kr2akn.case.frontmatter import first, split_markdown
from kr2akn.case.refs import parse_refs
from kr2akn.case.sections import build_sections
from kr2akn.errors import ParseError
from kr2akn.model import CaseDocument, CaseMeta
from kr2akn.normalize import clean_text, parse_date

# Frontmatter keys used by precedent-kr.
KEY_ID = "판례일련번호"
KEY_CASE_NO = "사건번호"
KEY_CASE_NAME = "사건명"
KEY_COURT = "법원명"
KEY_COURT_TIER = "법원등급"
KEY_CASE_TYPE = "사건종류"
KEY_SOURCE = "출처"
KEY_DECIDED = "선고일자"
KEY_ATTACHMENTS = "첨부파일"

# ``##`` section name -> CaseDocument field.
SECTION_ISSUES = "판시사항"
SECTION_SUMMARY = "판결요지"
SECTION_REF_ARTICLES = "참조조문"
SECTION_REF_CASES = "참조판례"
SECTION_FULL_TEXT = "판례내용"

_SECTION_FIELDS = {
    SECTION_ISSUES: "issues",
    SECTION_SUMMARY: "summary",
    SECTION_REF_ARTICLES: "ref_articles",
    SECTION_REF_CASES: "ref_cases",
    SECTION_FULL_TEXT: "full_text",
}

# Heading wrappers: ``# title`` and ``## section`` (``###`` sub-headings are
# part of the section body and stay as text).
_H2_RE = re.compile(r"^##(?!#)[ \t]+(.+?)[ \t#]*$")
_H1_RE = re.compile(r"^#(?!#)[ \t]+(.+?)[ \t#]*$")

_BOLD_RE = re.compile(r"\*\*(.+?)\*\*", re.S)

# 구 주택법 제2조 제1호(현행 제2조 제1호 참조) and similar editorial notes are
# kept as text; only trailing whitespace is trimmed.

_DECISION_CODES = {
    "판결": "판결",
    "결정": "결정",
    "명령": "명령",
    "심결": "심결",
}


def _strip_emphasis(text: str) -> str:
    """Remove paired ``**bold**`` markers.

    Single ``*`` is left untouched: it is not used as emphasis in the corpus,
    and a stray asterisk must never swallow surrounding prose.
    """
    return _BOLD_RE.sub(r"\1", text)


def _prose_blocks(text: str) -> str:
    """Turn Markdown hard line breaks into blank-line blocks.

    A blank line is a paragraph break. A single newline is a hard line break;
    in the 법제처 XML the same position is a ``<br/>`` and ``build_sections``
    splits paragraphs only on blank lines, so a line is promoted to its own
    paragraph here. This keeps one source paragraph as one ``<p>`` in AKN
    regardless of whether the source was XML or Markdown.
    """
    if not text:
        return ""
    value = text.replace("\u3000", " ").replace("&nbsp;", " ")
    value = _strip_emphasis(value)
    value = re.sub(r"[ \t]+\n", "\n", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    # One source line == one paragraph (it was a <br/> in the 법제처 XML).
    blocks = [line.strip() for line in value.strip().split("\n") if line.strip()]
    return "\n\n".join(blocks)


def _split_body(body: str) -> tuple[Optional[str], dict[str, str]]:
    """Return the ``# title`` and a section-name -> raw text mapping.

    Only ``##`` headings change sections. Anything before the first ``##``
    (the title and stray prose) is ignored, as the canonical file has none.
    A repeated section name is concatenated rather than dropped.
    """
    title: Optional[str] = None
    sections: dict[str, list[str]] = {}
    current: Optional[str] = None
    buffer: list[str] = []
    for line in body.split("\n"):
        h2 = _H2_RE.match(line)
        if h2:
            if current is not None:
                sections.setdefault(current, []).append("\n".join(buffer))
            current = h2.group(1).strip()
            buffer = []
            continue
        if current is None:
            h1 = _H1_RE.match(line)
            if h1 and title is None:
                title = h1.group(1).strip()
            continue
        buffer.append(line)
    if current is not None:
        sections.setdefault(current, []).append("\n".join(buffer))
    joined = {
        name: "\n\n".join(part.strip() for part in parts if part.strip()).strip()
        for name, parts in sections.items()
    }
    return title, joined


def normalize_court_name(court: Optional[str]) -> Optional[str]:
    """Canonicalize ``부산고등법원(창원)`` and branch-court spellings.

    The frozen court registry knows ``부산고등법원`` and ``창원지방법원`` but
    not the high-court branch form, so the parenthetical branch is dropped
    for high courts. ``수원지방법원 성남지원`` is already a registry alias.

    Abbreviations are expanded *before* the branch check so that
    ``대전고법(청주)`` is recognised as a high-court branch instead of being
    left unresolved. ``시·군법원`` suffixes are out of scope for the registry
    and are stripped (``대구지법 안동지원 영주시법원`` -> ``대구지방법원 안동지원``)
    while the original label stays in ``meta.court``.
    """
    value = first(court)
    if not value:
        return None
    value = value.replace("(본원)", "").strip()
    value = re.sub(r"\s+", " ", value)
    for short, full in (("고법", "고등법원"), ("지법", "지방법원"), ("가법", "가정법원")):
        value = value.replace(short, full)
    branch = re.match(r"^([가-힣]+(?:고등|지방)법원)\s*[(（]([^)）]+)[)）]$", value)
    if branch:
        parent, child = branch.group(1), branch.group(2).strip()
        if parent.endswith("고등법원"):
            return parent
        if child.endswith(("지원", "지법")):
            return f"{parent} {child}"
        return f"{parent} {child}지원"
    value = re.sub(r"판결$", "", value).strip()
    value = re.sub(r"\s+[가-힣]+(?:시|군)법원$", "", value)
    return value


def normalize_case_no(case_no: Optional[str]) -> Optional[str]:
    """Keep the full Korean case number, collapsing whitespace only.

    A file may record several case numbers (``본소``/``반소``, 병합). The
    header packs the first one; the full display string is preserved so the
    AKN ``FRBRnumber``/``caseName`` stay faithful to the source.
    """
    value = first(case_no)
    if not value:
        return None
    return re.sub(r"\s+", " ", value)


def _decision_type(case_no: Optional[str], case_name: Optional[str]) -> Optional[str]:
    """Infer 판결/결정 from the case number or name.

    The precedent-kr corpus is overwhelmingly 판결; the decisive codes are
    rare. Search the case number first (``...결정`` never appears there), then
    the name, and default to 판결 when neither carries a marker — this matches
    the 법제처 XML path, which reads an explicit decisionKind field.
    """
    for source in (case_no, case_name):
        if not source:
            continue
        for code in _DECISION_CODES:
            if code in source:
                return _DECISION_CODES[code]
    return "판결"


class MarkdownCaseReader:
    """Parse one precedent-kr Markdown file into a :class:`CaseDocument`."""

    def parse_text(
        self,
        text: str,
        *,
        fallback_id: str | None = None,
        raw_path: str | None = None,
        raw_sha256: str | None = None,
        strict_registry: bool = False,
    ) -> CaseDocument:
        fields, body = split_markdown(text)

        case_id = first(fields.get(KEY_ID)) or fallback_id
        case_no = normalize_case_no(fields.get(KEY_CASE_NO))
        if not case_id:
            raise ParseError(
                "case ID not found",
                f"The frontmatter has no {KEY_ID!r}; the file name may supply it.",
            )
        if not case_no:
            raise ParseError(
                f"사건번호 not found (case {case_id})",
                "The frontmatter is missing the case number.",
            )

        title, sections = _split_body(body)
        case_name = first(fields.get(KEY_CASE_NAME)) or title
        court = normalize_court_name(first(fields.get(KEY_COURT)))
        decision_date = parse_date(first(fields.get(KEY_DECIDED)))
        case_type = first(fields.get(KEY_CASE_TYPE))
        source = first(fields.get(KEY_SOURCE))

        values: dict[str, Optional[str]] = {field: None for field in _SECTION_FIELDS.values()}
        for name, field in _SECTION_FIELDS.items():
            raw = sections.get(name)
            if raw:
                values[field] = clean_text(_prose_blocks(raw)) or None

        meta = CaseMeta(
            case_id=case_id,
            case_no=case_no,
            case_name=case_name,
            court=court,
            decision_date=decision_date,
            case_type=case_type,
            decision_type=_decision_type(case_no, case_name),
            source=source,
            target="prec",
            source_url=source,
            raw_path=raw_path,
            raw_sha256=raw_sha256,
        )
        issues = values["issues"]
        summary = values["summary"]
        full_text = values["full_text"]
        ref_articles = values["ref_articles"]
        ref_cases = values["ref_cases"]

        case = CaseDocument(
            meta=meta,
            issues=issues,
            summary=summary,
            full_text=full_text,
            ref_articles=ref_articles,
            ref_cases=ref_cases,
            target_articles=None,
            sections=build_sections(issues, summary, full_text),
            refs=parse_refs(ref_articles, ref_cases),
        )
        case.case_header = build_case_header(case, strict=strict_registry)
        return case

    def parse_file(
        self,
        path: str | Path,
        *,
        fallback_id: str | None = None,
        strict_registry: bool = False,
    ) -> CaseDocument:
        path = Path(path)
        data = path.read_bytes()
        text = data.decode("utf-8-sig", errors="replace")
        return self.parse_text(
            text,
            fallback_id=fallback_id,
            raw_path=str(path),
            raw_sha256=hashlib.sha256(data).hexdigest(),
            strict_registry=strict_registry,
        )


def fallback_id_from_path(path: str | Path) -> Optional[str]:
    """Recover ``판례일련번호`` from a ``..._<id>.md`` filename when absent.

    The suffix is only a fallback for a duplicate composite key; prefer the
    frontmatter value whenever it exists.
    """
    stem = Path(path).stem
    match = re.search(r"_(\d{4,})$", stem)
    return match.group(1) if match else None


def iter_case_files(root: str | Path):
    """Yield every ``.md`` judgment under ``root`` in a deterministic order.

    ``root`` is the precedent-kr checkout; directories beginning with a dot
    (``.git``) and files without ``.md`` are skipped.
    """
    root = Path(root)
    files = [
        path
        for path in root.rglob("*.md")
        if not any(part.startswith(".") for part in path.relative_to(root).parts)
        # The checkout's own README is documentation, not a judgment; it has
        # no frontmatter and must not be reported as a conversion failure.
        and path.name.lower() != "readme.md"
    ]
    yield from sorted(files)
