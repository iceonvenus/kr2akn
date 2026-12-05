"""Raw Korean precedent/Constitutional Court XML → CaseDocument."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Optional

from kr2akn.case.caseno import build_case_header
from kr2akn.case.refs import parse_refs
from kr2akn.case.sections import build_sections
from kr2akn.errors import ParseError
from kr2akn.model import CaseDocument, CaseMeta
from kr2akn.normalize import clean_text, parse_date


def strip_ns(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def _text(element: Optional[ET.Element]) -> str:
    if element is None:
        return ""
    return clean_text("".join(element.itertext())) or ""


def _find_text(root: ET.Element, tag: str) -> str:
    direct = root.find(tag)
    if direct is not None:
        return _text(direct)
    for node in root.iter():
        if strip_ns(node.tag) == tag:
            return _text(node)
    return ""


class CaseReader:
    def parse(
        self,
        xml_bytes: bytes,
        *,
        target: str = "prec",
        fallback_id: str | None = None,
        source_url: str | None = None,
        raw_path: str | None = None,
        raw_sha256: str | None = None,
        fetched_at: str | None = None,
        strict_registry: bool = False,
    ) -> CaseDocument:
        try:
            root = ET.fromstring(xml_bytes)
        except ET.ParseError as exc:
            raise ParseError(f"raw case XML parse failed: {exc}") from exc

        root_tag = strip_ns(root.tag)
        if root_tag == "PrecService":
            target = "prec"
        elif root_tag == "DetcService":
            target = "detc"
        elif root_tag not in {"PrecService", "DetcService"}:
            raise ParseError(
                f"unexpected case root: {root_tag}",
                "Expected PrecService or DetcService.",
            )

        if target == "prec":
            case_id = _find_text(root, "판례정보일련번호") or fallback_id
            case_no = _find_text(root, "사건번호")
            case_name = _find_text(root, "사건명")
            court = _find_text(root, "법원명") or None
            decision_date = parse_date(_find_text(root, "선고일자"))
            case_type = _find_text(root, "사건종류명") or None
            decision_type = _find_text(root, "판결유형") or None
            source = _find_text(root, "데이터출처명") or None
            issues = _find_text(root, "판시사항") or None
            summary = _find_text(root, "판결요지") or None
            full_text = _find_text(root, "판례내용") or None
            ref_articles = _find_text(root, "참조조문") or None
            ref_cases = _find_text(root, "참조판례") or None
            target_articles = None
        else:
            case_id = _find_text(root, "헌재결정례일련번호") or fallback_id
            case_no = _find_text(root, "사건번호")
            case_name = _find_text(root, "사건명")
            court = "헌법재판소"
            decision_date = parse_date(_find_text(root, "종국일자"))
            case_type = _find_text(root, "사건종류명") or None
            decision_type = "결정"
            source = None
            issues = _find_text(root, "판시사항") or None
            summary = _find_text(root, "결정요지") or None
            full_text = _find_text(root, "전문") or None
            ref_articles = _find_text(root, "참조조문") or None
            ref_cases = _find_text(root, "참조판례") or None
            target_articles = _find_text(root, "심판대상조문") or None

        if not case_id:
            raise ParseError("case ID not found", "Pass --case-id or use a complete detail response.")
        if not case_no:
            raise ParseError("사건번호 not found", "The detail response is missing the case number.")

        meta = CaseMeta(
            case_id=case_id,
            case_no=case_no,
            case_name=case_name or None,
            court=court,
            decision_date=decision_date,
            case_type=case_type,
            decision_type=decision_type,
            source=source,
            target=target,
            source_url=source_url,
            raw_path=raw_path,
            raw_sha256=raw_sha256,
            fetched_at=fetched_at,
        )
        sections = build_sections(issues, summary, full_text)
        refs = parse_refs(ref_articles, ref_cases, target_articles)
        case = CaseDocument(
            meta=meta,
            issues=issues,
            summary=summary,
            full_text=full_text,
            ref_articles=ref_articles,
            ref_cases=ref_cases,
            target_articles=target_articles,
            sections=sections,
            refs=refs,
        )
        case.case_header = build_case_header(case, strict=strict_registry)
        return case
