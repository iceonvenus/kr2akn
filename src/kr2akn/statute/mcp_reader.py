"""MOLEG OPEN LAW MCP JSON → :class:`RawLaw` intermediate model."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Optional

from kr2akn.errors import ParseError
from kr2akn.lawgo.mcp import unwrap_mcp_payload
from kr2akn.model import Annex, LawMeta, RawLaw, Unit
from kr2akn.normalize import (
    ascii_label,
    clean_text,
    extract_article_title,
    parse_article_label,
    parse_circled,
    parse_date,
    parse_int,
    split_revision_notes,
    strip_article_lead,
    strip_leading_marker,
)

_ANNEX_TITLE_RE = re.compile(r"^별표(?:\s*(\d+)(?:\s*의\s*(\d+))?)?\s*$")


def _preserve_annex_text(text: str | None) -> str:
    if not text:
        return ""
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ").strip("\n")


def _fallback_id_from_name(law_name: str) -> str:
    digest = hashlib.sha256(law_name.encode("utf-8")).hexdigest()[:8]
    return f"mcp-{digest}"


class McpStatuteReader:
    """Parse OPEN LAW MCP statute bundles or single ``get_article`` payloads."""

    def __init__(self, *, keep_raw: bool = True) -> None:
        self._preamble_seq = 0
        self._used_paths: set[str] = set()
        self.keep_raw = keep_raw

    def _claim_path(self, parent: Optional[str], segment: str) -> str:
        path = f"{parent}__{segment}" if parent else segment
        if path not in self._used_paths:
            self._used_paths.add(path)
            return path
        duplicate = 2
        while (f"{parent}__{segment}b{duplicate}" if parent else f"{segment}b{duplicate}") in self._used_paths:
            duplicate += 1
        path = f"{parent}__{segment}b{duplicate}" if parent else f"{segment}b{duplicate}"
        self._used_paths.add(path)
        return path

    def parse(
        self,
        payload: bytes | str | dict[str, Any],
        *,
        fallback_law_id: str | None = None,
        source_url: str | None = None,
        raw_path: str | None = None,
        raw_sha256: str | None = None,
        fetched_at: str | None = None,
    ) -> RawLaw:
        self._preamble_seq = 0
        self._used_paths = set()

        if isinstance(payload, bytes):
            try:
                decoded = json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ParseError(f"MCP statute JSON parse failed: {exc}") from exc
        elif isinstance(payload, str):
            try:
                decoded = json.loads(payload)
            except json.JSONDecodeError as exc:
                raise ParseError(f"MCP statute JSON parse failed: {exc}") from exc
        else:
            decoded = payload

        data = unwrap_mcp_payload(decoded)

        if "articles" in data or "info" in data:
            info = data.get("info") if isinstance(data.get("info"), dict) else {}
            structure = data.get("structure") if isinstance(data.get("structure"), dict) else {}
            articles_raw = [a for a in (data.get("articles") or []) if isinstance(a, dict)]
            annexes_raw = [a for a in (data.get("annexes") or []) if isinstance(a, dict)]
            fetched_at = fetched_at or data.get("fetched_at")
        elif "조문" in data or "법령명" in data:
            info = {}
            structure = {}
            articles_raw = [data] if ("조문" in data or "본문" in data) else []
            annexes_raw = [a for a in (data.get("별표") or []) if isinstance(a, dict)]
        else:
            raise ParseError(
                "unrecognized MCP statute payload",
                "Expected a kr2akn.mcp-law.v1 bundle or get_article JSON.",
            )

        meta, amendment_reason = self._parse_meta(
            info,
            structure,
            articles_raw,
            fallback_law_id=fallback_law_id,
            source_url=source_url,
            raw_path=raw_path,
            raw_sha256=raw_sha256,
            fetched_at=fetched_at,
        )
        units = [self._parse_article(item) for item in articles_raw]
        annexes = [self._parse_annex(item) for item in annexes_raw]
        return RawLaw(
            meta=meta,
            units=units,
            bylaws=[],
            annexes=annexes,
            amendment_text=None,
            amendment_reason=amendment_reason,
        )

    def _parse_meta(
        self,
        info: dict[str, Any],
        structure: dict[str, Any],
        articles_raw: list[dict[str, Any]],
        *,
        fallback_law_id: str | None,
        source_url: str | None,
        raw_path: str | None,
        raw_sha256: str | None,
        fetched_at: str | None,
    ) -> tuple[LawMeta, Optional[str]]:
        first_art = articles_raw[0] if articles_raw else {}
        current = info.get("현행_시행본") if isinstance(info.get("현행_시행본"), dict) else {}

        law_name = (
            clean_text(info.get("법령명"))
            or clean_text(structure.get("법령명"))
            or clean_text(first_art.get("법령명"))
        )
        if not law_name:
            raise ParseError("법령명 not found in MCP statute payload")

        law_id = (
            clean_text(info.get("법령ID"))
            or clean_text(fallback_law_id)
            or _fallback_id_from_name(law_name)
        )

        departments: list[dict[str, str]] = []
        ministry = clean_text(info.get("소관부처"))
        for dept in info.get("담당부서") or []:
            if not isinstance(dept, dict):
                continue
            name = clean_text(dept.get("부서명"))
            if not name:
                continue
            departments.append(
                {
                    "key": "",
                    "name": name,
                    "ministry": ministry or "",
                    "ministry_code": "",
                    "contact": clean_text(dept.get("연락처")) or "",
                }
            )

        promulgation_date = parse_date(clean_text(current.get("공포일자")))
        effective_date = parse_date(
            clean_text(current.get("시행일자"))
            or clean_text(first_art.get("법령_시행일자"))
            or clean_text(first_art.get("시행일자"))
        )
        promulgation_no = clean_text(current.get("공포번호"))
        revision_type = clean_text(current.get("제개정구분"))
        mst = clean_text(current.get("mst"))

        reason_obj = info.get("제개정이유") if isinstance(info.get("제개정이유"), dict) else {}
        amendment_reason = clean_text(reason_obj.get("내용"))

        extra: dict[str, str] = {}
        if mst:
            extra["mcpMst"] = mst
        if structure.get("구조"):
            extra["mcpStructure"] = json.dumps(structure["구조"], ensure_ascii=False)

        resolved_source_url = (
            source_url
            or clean_text(info.get("출처"))
            or clean_text(first_art.get("출처"))
        )

        meta = LawMeta(
            law_id=law_id,
            law_key=mst,
            law_name=law_name,
            short_name=clean_text(info.get("약칭")),
            law_type=clean_text(info.get("법종구분")),
            ministry=ministry,
            promulgation_date=promulgation_date,
            promulgation_no=promulgation_no,
            effective_date=effective_date,
            revision_type=revision_type,
            language="한글",
            source_url=resolved_source_url,
            raw_path=raw_path,
            raw_sha256=raw_sha256,
            fetched_at=fetched_at,
            departments=departments,
            contact_department_raw=clean_text(info.get("전화번호")),
            extra=extra,
        )
        return meta, amendment_reason

    def _parse_article(self, item: dict[str, Any]) -> Unit:
        raw_no = clean_text(str(item.get("조문번호") or "")) or ""
        raw_branch = clean_text(str(item.get("가지번호") or "")) or ""
        body = clean_text(item.get("본문")) or ""
        jo_label = clean_text(item.get("조문")) or ""

        parsed = None
        if raw_no:
            parsed = parse_article_label(f"제{raw_no}조" + (f"의{raw_branch}" if raw_branch else ""))
        if parsed is None:
            parsed = parse_article_label(jo_label) or parse_article_label(body)

        if parsed is None:
            article_no, branch = 0, 0
        else:
            article_no, branch = parsed

        heading = clean_text(item.get("제목")) or extract_article_title(body)
        text = strip_article_lead(body)
        text, notes = split_revision_notes(text)
        ref_note = clean_text(item.get("참고자료"))
        if ref_note:
            notes = notes + [line.strip() for line in ref_note.splitlines() if line.strip()]

        if article_no == 0:
            num_text = "전문"
            self._preamble_seq += 1
            segment = f"art_0b{self._preamble_seq}"
        else:
            num_text = f"제{article_no}조" if branch == 0 else f"제{article_no}조의{branch}"
            segment = f"art_{article_no}" if branch == 0 else f"art_{article_no}-{branch}"

        article_path = self._claim_path(None, segment)
        article = Unit(
            level="ARTICLE",
            path=article_path,
            num=num_text,
            heading=heading or None,
            text=text or None,
            effective_date=parse_date(clean_text(item.get("시행일자"))),
            notes=notes,
            raw=self._raw_map(item) if self.keep_raw else {},
        )

        hangs = [h for h in (item.get("항") or []) if isinstance(h, dict)]
        for idx, hang in enumerate(hangs, start=1):
            article.children.extend(self._parse_hang(hang, article_path, idx))

        return article

    def _parse_hang(self, item: dict[str, Any], parent_path: str, index: int) -> list[Unit]:
        raw_no = clean_text(item.get("항번호")) or ""
        body = clean_text(item.get("내용")) or ""
        hos = [h for h in (item.get("호") or []) if isinstance(h, dict)]
        moks = [m for m in (item.get("목") or []) if isinstance(m, dict)]

        if not raw_no and not body and (hos or moks):
            promoted: list[Unit] = []
            for ho_idx, ho in enumerate(hos, start=1):
                promoted.append(self._parse_point(ho, parent_path, ho_idx))
            for mok_idx, mok in enumerate(moks, start=1):
                promoted.append(self._parse_indent(mok, parent_path, mok_idx))
            return promoted

        label = self._paragraph_label(raw_no, body, index)
        num_text = raw_no or label
        text = strip_leading_marker(body, "PARAGRAPH", label)
        text, notes = split_revision_notes(text)
        unit = Unit(
            level="PARAGRAPH",
            path=self._claim_path(parent_path, f"para_{label}"),
            num=num_text,
            text=text or None,
            notes=notes,
            raw=self._raw_map(item) if self.keep_raw else {},
        )
        for ho_idx, ho in enumerate(hos, start=1):
            unit.children.append(self._parse_point(ho, unit.path, ho_idx))
        for mok_idx, mok in enumerate(moks, start=1):
            unit.children.append(self._parse_indent(mok, unit.path, mok_idx))
        return [unit]

    def _parse_point(self, item: dict[str, Any], parent_path: str, index: int) -> Unit:
        raw_no = clean_text(item.get("호번호")) or ""
        body = clean_text(item.get("내용")) or ""
        label = self._point_label(raw_no, body, index)
        num_text = raw_no or label
        text = strip_leading_marker(body, "POINT", label)
        text, notes = split_revision_notes(text)
        unit = Unit(
            level="POINT",
            path=self._claim_path(parent_path, f"point_{label}"),
            num=num_text,
            text=text or None,
            notes=notes,
            raw=self._raw_map(item) if self.keep_raw else {},
        )
        for mok_idx, mok in enumerate(item.get("목") or [], start=1):
            if isinstance(mok, dict):
                unit.children.append(self._parse_indent(mok, unit.path, mok_idx))
        return unit

    def _parse_indent(self, item: dict[str, Any], parent_path: str, index: int) -> Unit:
        raw_no = clean_text(item.get("목번호")) or ""
        body = clean_text(item.get("내용")) or ""
        label = self._indent_label(raw_no, body, index)
        num_text = raw_no or label
        text = strip_leading_marker(body, "INDENT", label)
        text, notes = split_revision_notes(text)
        return Unit(
            level="INDENT",
            path=self._claim_path(parent_path, f"indent_{ascii_label(label)}"),
            num=num_text,
            text=text or None,
            notes=notes,
            raw=self._raw_map(item) if self.keep_raw else {},
        )

    def _parse_annex(self, item: dict[str, Any]) -> Annex:
        raw_label = clean_text(item.get("별표")) or "별표"
        match = _ANNEX_TITLE_RE.match(raw_label)
        number = int(match.group(1)) if match and match.group(1) else None
        branch = int(match.group(2)) if match and match.group(2) else None
        label = f"별표 {number}" if number is not None else raw_label
        if branch:
            label = f"{label}의{branch}"
        links = {}
        if item.get("원문PDF"):
            links["form_pdf"] = str(item["원문PDF"])
        if item.get("별표주소"):
            links["form"] = str(item["별표주소"])
        return Annex(
            label=label,
            text=_preserve_annex_text(item.get("본문")),
            number=number,
            branch=branch,
            title=clean_text(item.get("제목")),
            kind=clean_text(item.get("구분")) or "별표",
            file_links=links,
            raw=self._raw_map(item) if self.keep_raw else {},
        )

    @staticmethod
    def _raw_map(item: dict[str, Any]) -> dict[str, str]:
        return {
            k: str(v)
            for k, v in item.items()
            if isinstance(v, (str, int, float, bool)) and str(v).strip()
        }

    @staticmethod
    def _paragraph_label(raw_no: str, body: str, index: int) -> str:
        circled = parse_circled(raw_no) or parse_circled(body)
        if circled is not None:
            return str(circled)
        number = parse_int(raw_no)
        if number is not None:
            return str(number)
        return str(index)

    @staticmethod
    def _point_label(raw_no: str, body: str, index: int) -> str:
        for candidate in (raw_no, body[:8] if body else ""):
            match = re.match(r"^\s*(\d+)(?:\s*의\s*(\d+))?", candidate or "")
            if match:
                return f"{match.group(1)}-{match.group(2)}" if match.group(2) else match.group(1)
        return str(index)

    @staticmethod
    def _indent_label(raw_no: str, body: str, index: int) -> str:
        for candidate in (raw_no, body[:8] if body else ""):
            if not candidate:
                continue
            match = re.match(r"^\s*([가-하])(?:\s*의\s*(\d+))?", candidate)
            if match:
                return f"{match.group(1)}-{match.group(2)}" if match.group(2) else match.group(1)
            match = re.match(r"^\s*(\d+)", candidate)
            if match:
                return match.group(1)
        return str(index)
