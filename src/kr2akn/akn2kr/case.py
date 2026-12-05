"""Decode an OASIS AKN ``judgment`` back into a :class:`CaseDocument`.

The judgment emitter writes the Korean case number, court, decision date, and
packed 64-bit header into ``kr:`` provenance, so the decoder can rebuild the
intermediate model without the original precedent XML.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any, Optional

from kr2akn.akn import KR_NS
from kr2akn.case.caseno import build_case_header
from kr2akn.case.refs import parse_article_refs, parse_case_refs
from kr2akn.model import CaseDocument, CaseMeta, CaseRef, CaseSection
from kr2akn.normalize import clean_text

_ALLOWED_SECTION_TAGS = {
    "introduction",
    "court",
    "background",
    "arguments",
    "remedies",
    "motivation",
    "decision",
}

_INT_HEADER = {
    "courtId",
    "tier",
    "year",
    "caseCode",
    "category",
    "serialNo",
    "sentenceCount",
    "sentenceCountTotal",
    "sentenceBlockCount",
    "referenceCount",
    "referenceCountTotal",
}
_BOOL_HEADER = {
    "sentenceOverflow",
    "referenceOverflow",
    "courtRegistryFrozen",
    "codeRegistryFrozen",
    "registryFrozen",
    "unknownCourt",
    "unknownCode",
}
_HEADING_KEY_RE = re.compile(r"[\s,ㆍ·]")


def _local(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def _child(element: Optional[ET.Element], name: str) -> Optional[ET.Element]:
    if element is None:
        return None
    for child in element:
        if _local(child.tag) == name:
            return child
    return None


def _children(element: Optional[ET.Element], name: str) -> list[ET.Element]:
    if element is None:
        return []
    return [child for child in element if _local(child.tag) == name]


def _descendants(element: Optional[ET.Element], name: str) -> list[ET.Element]:
    if element is None:
        return []
    return [node for node in element.iter() if _local(node.tag) == name]


def _text(element: Optional[ET.Element]) -> str:
    if element is None:
        return ""
    return clean_text("".join(element.itertext())) or ""


def _content_text(element: Optional[ET.Element]) -> str:
    """Text for judgment prose: trim only, preserve deliberate spacing.

    ``CaseReader`` normalizes full-text whitespace with
    ``normalize_full_text`` (which keeps runs of spaces), so collapsing them
    here would make a decoded judgment differ from the original.
    """
    if element is None:
        return ""
    return "".join(element.itertext()).strip()


def _raw_text(element: Optional[ET.Element]) -> Optional[str]:
    """Return element text without trimming or whitespace normalization."""
    if element is None:
        return None
    return "".join(element.itertext())


def _child_text(element: Optional[ET.Element], name: str) -> str:
    return _text(_child(element, name))


def _kr_attr(element: ET.Element, name: str) -> Optional[str]:
    return element.get(f"{{{KR_NS}}}{name}")


def _frbr_date(frbr: Optional[ET.Element], name: str) -> Optional[str]:
    for date in _children(frbr, "FRBRdate"):
        if date.get("name") == name:
            return date.get("date")
    return None


def _frbr_value(frbr: Optional[ET.Element], name: str) -> Optional[str]:
    child = _child(frbr, name)
    return child.get("value") if child is not None else None


def _keyword(meta: Optional[ET.Element], dictionary: str) -> Optional[str]:
    for keyword in _descendants(meta, "keyword"):
        if keyword.get("dictionary") == dictionary:
            return keyword.get("value")
    return None


def _decode_meta(judgment: ET.Element) -> CaseMeta:
    meta = _child(judgment, "meta")
    identification = _child(meta, "identification")
    proprietary = _child(meta, "proprietary")
    case_meta = _child(proprietary, "caseMeta")
    has_meta = case_meta is not None
    attrs = case_meta.attrib if case_meta is not None else {}

    work = _child(identification, "FRBRWork")
    aliases = {
        alias.get("name"): alias.get("value")
        for alias in _children(work, "FRBRalias")
        if alias.get("name")
    }
    author = _child(work, "FRBRauthor")

    extra = {
        extra.get("name"): _text(extra)
        for extra in _children(proprietary, "extra")
        if extra.get("name")
    }

    # ``kr:caseMeta`` is authoritative when present: an omitted attribute means
    # the source field was empty. Falling back to FRBR here would resurrect
    # emitter placeholders such as the 1970-01-01 decision date.
    return CaseMeta(
        case_id=attrs.get("caseId") or _frbr_value(work, "FRBRnumber") or "unknown",
        case_no=(
            attrs.get("caseNo")
            if has_meta
            else aliases.get("caseNo") or _frbr_value(work, "FRBRnumber") or ""
        ) or "",
        case_name=(
            attrs.get("caseName")
            if has_meta
            else aliases.get("caseName") or _frbr_value(work, "FRBRname")
        ),
        court=(
            attrs.get("court")
            if has_meta
            else (author.get("showAs") if author is not None else None)
        ),
        decision_date=(
            attrs.get("decisionDate")
            if has_meta
            else _frbr_date(work, "decision")
        ),
        case_type=(
            attrs.get("caseType")
            if has_meta
            else _keyword(meta, "kr:case-type")
        ),
        decision_type=(
            attrs.get("decisionType")
            if has_meta
            else _keyword(meta, "kr:decision-type") or _frbr_value(work, "FRBRsubtype")
        ),
        source=attrs.get("source"),
        target=attrs.get("target") or "prec",
        source_url=attrs.get("sourceUrl"),
        raw_path=attrs.get("rawPath"),
        raw_sha256=attrs.get("rawSha256"),
        fetched_at=attrs.get("fetchedAt"),
        extra=extra,
    )


def _decode_identity_suffix(header: dict[str, Any]) -> Optional[str]:
    """Recover ``identitySuffix`` from a qualified ``caseId`` (``4241-s145683``)."""
    value = header.get("caseId")
    if not isinstance(value, str) or "-" not in value:
        return None
    _base, _sep, suffix = value.partition("-")
    return suffix or None


def _decode_header(judgment: ET.Element) -> dict[str, Any]:
    meta = _child(judgment, "meta")
    proprietary = _child(meta, "proprietary")
    header = _child(proprietary, "caseHeader")
    if header is None:
        return {}
    decoded: dict[str, Any] = {}
    for key, value in header.attrib.items():
        name = _local(key)
        if name in _INT_HEADER:
            try:
                decoded[name] = int(value)
            except ValueError:
                decoded[name] = value
        elif name in _BOOL_HEADER:
            decoded[name] = value.strip().lower() == "true"
        else:
            decoded[name] = value
    return decoded


def _decode_refs(meta: Optional[ET.Element]) -> list[CaseRef]:
    references = _child(meta, "references")
    refs: list[CaseRef] = []
    for element in list(references) if references is not None else []:
        name = _local(element.tag)
        if name not in {"passiveRef", "jurisprudence"}:
            continue
        kind = "article" if name == "passiveRef" else "case"
        raw = element.get("showAs") or ""
        href = element.get("href") or ""
        ref = CaseRef(kind=kind, raw=raw, href=href)

        if kind == "case":
            ref.case_no = _kr_attr(element, "caseNo")
            ref.court = _kr_attr(element, "court")
            ref.decision_date = _kr_attr(element, "decisionDate")
            ref.decision_kind = _kr_attr(element, "decisionKind")
            if not ref.case_no:
                parsed = parse_case_refs(raw)
                if parsed:
                    ref.case_no = parsed[0].case_no
                    ref.court = ref.court or parsed[0].court
                    ref.decision_date = ref.decision_date or parsed[0].decision_date
                    ref.decision_kind = ref.decision_kind or parsed[0].decision_kind
        else:
            ref.law_name = _kr_attr(element, "lawName")
            ref.article_chain = _kr_attr(element, "articleChain")
            if not ref.article_chain:
                parsed = parse_article_refs(raw)
                if parsed:
                    ref.law_name = ref.law_name or parsed[0].law_name
                    ref.article_chain = ref.article_chain or parsed[0].article_chain
        refs.append(ref)
    return refs


def _decode_sections(judgment: ET.Element) -> list[CaseSection]:
    body = _child(judgment, "judgmentBody")
    sections: list[CaseSection] = []
    for element in list(body) if body is not None else []:
        name = _local(element.tag)
        if name not in _ALLOWED_SECTION_TAGS:
            continue
        if _kr_attr(element, "synthetic") == "true":
            continue
        paragraphs = [
            _content_text(paragraph)
            for paragraph in _children(element, "p")
            if _content_text(paragraph)
        ]
        sections.append(CaseSection(
            kind=name,
            heading=_content_text(_child(element, "heading")) or None,
            text="\n\n".join(paragraphs),
        ))
    return sections


def _heading_key(heading: Optional[str]) -> str:
    return _HEADING_KEY_RE.sub("", heading or "")


def _split_known_sections(
    sections: list[CaseSection],
) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Best-effort recovery of issues/summary/full_text from emitted sections."""
    issues: Optional[str] = None
    summary: Optional[str] = None
    remaining: list[CaseSection] = []
    for section in sections:
        key = _heading_key(section.heading)
        if issues is None and key == "판시사항":
            issues = section.text or None
        elif summary is None and key in {"판결요지", "결정요지"}:
            summary = section.text or None
        else:
            remaining.append(section)

    if not remaining:
        return issues, summary, None
    if len(remaining) == 1 and not remaining[0].heading:
        return issues, summary, remaining[0].text or None
    parts: list[str] = []
    for section in remaining:
        if section.heading:
            parts.append(f"【{section.heading}】\n{section.text}")
        elif section.text:
            parts.append(section.text)
    return issues, summary, "\n\n".join(parts) or None


def decode_judgment(xml_bytes: bytes) -> CaseDocument:
    """Decode an AKN ``judgment`` document into :class:`CaseDocument`."""
    root = ET.fromstring(xml_bytes)
    judgment = _child(root, "judgment")
    if judgment is None:
        judgment = root
    meta = _child(judgment, "meta")

    sections = _decode_sections(judgment)
    refs = _decode_refs(meta)
    issues, summary, full_text = _split_known_sections(sections)
    article_refs = [ref.raw for ref in refs if ref.kind == "article" and ref.raw]
    case_refs = [ref.raw for ref in refs if ref.kind == "case" and ref.raw]

    case = CaseDocument(
        meta=_decode_meta(judgment),
        issues=issues,
        summary=summary,
        full_text=full_text,
        ref_articles=" / ".join(article_refs) or None,
        ref_cases=" / ".join(case_refs) or None,
        target_articles=None,
        sections=sections,
        refs=refs,
    )
    header = _decode_header(judgment)
    suffix = _decode_identity_suffix(header)
    if suffix:
        # A qualified ``caseId`` carries a duplicate-identity disambiguator; it
        # must survive re-emission so the FRBR URI is reproduced verbatim.
        _base, _sep, suffix_value = str(header.get("caseId") or "").partition("-")
        header["caseId"] = _base
        case.meta.extra.setdefault("identitySuffix", suffix_value)
    case.case_header = header or build_case_header(case)

    proprietary = _child(meta, "proprietary")
    source_text = _child(proprietary, "sourceText")
    if source_text is not None:
        for attribute, tag in (
            ("issues", "issues"),
            ("summary", "summary"),
            ("full_text", "fullText"),
            ("ref_articles", "refArticles"),
            ("ref_cases", "refCases"),
            ("target_articles", "targetArticles"),
        ):
            node = _child(source_text, tag)
            if node is not None:
                setattr(case, attribute, _raw_text(node))
    return case
