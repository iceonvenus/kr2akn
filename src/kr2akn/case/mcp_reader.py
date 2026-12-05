"""MOLEG OPEN LAW MCP JSON → :class:`CaseDocument`."""

from __future__ import annotations

import json
from typing import Any

from kr2akn.case.caseno import build_case_header
from kr2akn.case.refs import parse_refs
from kr2akn.case.sections import build_sections
from kr2akn.errors import ParseError
from kr2akn.lawgo.mcp import unwrap_mcp_payload
from kr2akn.model import CaseDocument, CaseMeta
from kr2akn.normalize import clean_text, parse_date


class McpCaseReader:
    """Parse OPEN LAW MCP ``get_precedent`` payloads or ``kr2akn.mcp-prec.v1`` bundles."""

    def parse(
        self,
        payload: bytes | str | dict[str, Any],
        *,
        fallback_id: str | None = None,
        source_url: str | None = None,
        raw_path: str | None = None,
        raw_sha256: str | None = None,
        fetched_at: str | None = None,
        strict_registry: bool = False,
    ) -> CaseDocument:
        if isinstance(payload, bytes):
            try:
                decoded = json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ParseError(f"MCP precedent JSON parse failed: {exc}") from exc
        elif isinstance(payload, str):
            try:
                decoded = json.loads(payload)
            except json.JSONDecodeError as exc:
                raise ParseError(f"MCP precedent JSON parse failed: {exc}") from exc
        else:
            decoded = payload

        data = unwrap_mcp_payload(decoded)
        if "precedent" in data and isinstance(data["precedent"], dict):
            fetched_at = fetched_at or data.get("fetched_at")
            prec = data["precedent"]
        else:
            prec = data

        case_id = clean_text(str(prec.get("prec_id") or "")) or fallback_id
        case_no = clean_text(prec.get("사건번호"))
        if not case_id:
            raise ParseError("prec_id not found in MCP precedent payload")
        if not case_no:
            raise ParseError("사건번호 not found in MCP precedent payload")

        issues = clean_text(prec.get("판시사항"))
        summary = clean_text(prec.get("판결요지"))
        full_text = clean_text(prec.get("판례내용"))
        ref_articles = clean_text(prec.get("참조조문"))
        ref_cases = clean_text(prec.get("참조판례"))

        meta = CaseMeta(
            case_id=case_id,
            case_no=case_no,
            case_name=clean_text(prec.get("사건명")),
            court=clean_text(prec.get("법원명")),
            decision_date=parse_date(clean_text(prec.get("선고일자"))),
            case_type=clean_text(prec.get("사건종류")),
            decision_type=clean_text(prec.get("판결유형")),
            source=clean_text(prec.get("데이터출처")),
            target="prec",
            source_url=source_url or clean_text(prec.get("출처")),
            raw_path=raw_path,
            raw_sha256=raw_sha256,
            fetched_at=fetched_at,
        )
        sections = build_sections(issues, summary, full_text)
        refs = parse_refs(ref_articles, ref_cases, None)
        case = CaseDocument(
            meta=meta,
            issues=issues,
            summary=summary,
            full_text=full_text,
            ref_articles=ref_articles,
            ref_cases=ref_cases,
            target_articles=None,
            sections=sections,
            refs=refs,
        )
        case.case_header = build_case_header(case, strict=strict_registry)
        return case
