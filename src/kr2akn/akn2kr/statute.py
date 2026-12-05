"""Decode an OASIS AKN ``act`` back into the Korean intermediate model.

``kr2akn`` emits enough structure and ``kr:`` provenance to reconstruct the
document without the original eflaw XML. This module is the inverse of
:class:`kr2akn.statute.emit.StatuteEmitter`; feeding its result back to the
emitter produces the same AKN (see :mod:`kr2akn.roundtrip`).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Optional

from kr2akn.akn import AKN_NS, KR_NS
from kr2akn.akn2kr.table import render_table
from kr2akn.model import Annex, Bylaw, LawMeta, RawLaw, Unit
from kr2akn.normalize import clean_text

_UNIT_LEVELS = {
    "part": "PART",
    "chapter": "CHAPTER",
    "section": "SECTION",
    "subsection": "SUBSECTION",
    "hcontainer": "HCONTAINER",
    "article": "ARTICLE",
    "paragraph": "PARAGRAPH",
    "point": "POINT",
    "indent": "INDENT",
}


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


def _raw_text(element: Optional[ET.Element]) -> Optional[str]:
    """Return element text without whitespace normalization."""
    if element is None:
        return None
    return "".join(element.itertext())


def _child_text(element: Optional[ET.Element], name: str) -> str:
    return _text(_child(element, name))


def _kr_attr(element: ET.Element, name: str) -> Optional[str]:
    return element.get(f"{{{KR_NS}}}{name}")


def _int(value: Optional[str]) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _bool(value: Optional[str]) -> Optional[bool]:
    if value == "true":
        return True
    if value == "false":
        return False
    return None


# --------------------------------------------------------------------- meta
def _frbr_date(frbr: Optional[ET.Element], name: str) -> Optional[str]:
    for date in _children(frbr, "FRBRdate"):
        if date.get("name") == name:
            return date.get("date")
    return None


def _frbr_value(frbr: Optional[ET.Element], name: str) -> Optional[str]:
    child = _child(frbr, name)
    return child.get("value") if child is not None else None


def _decode_meta(act: ET.Element) -> LawMeta:
    meta = _child(act, "meta")
    identification = _child(meta, "identification")
    proprietary = _child(meta, "proprietary")
    law_meta = _child(proprietary, "lawMeta")
    has_meta = law_meta is not None
    attrs = law_meta.attrib if law_meta is not None else {}

    work = _child(identification, "FRBRWork")
    expression = _child(identification, "FRBRExpression")
    aliases = {
        alias.get("name"): alias.get("value")
        for alias in _children(work, "FRBRalias")
        if alias.get("name")
    }
    author = _child(work, "FRBRauthor")
    language = _child(expression, "FRBRlanguage")

    departments: list[dict[str, str]] = []
    for department in _children(_child(proprietary, "departments"), "department"):
        departments.append({
            "key": department.get("key") or "",
            "name": department.get("name") or "",
            "ministry": department.get("ministry") or "",
            "ministry_code": department.get("ministryCode") or "",
            "contact": department.get("contact") or "",
        })

    extra = {
        extra.get("name"): _text(extra)
        for extra in _children(proprietary, "extra")
        if extra.get("name")
    }

    return LawMeta(
        law_id=attrs.get("lawId") or _frbr_value(work, "FRBRnumber") or "unknown",
        law_key=attrs.get("lawKey"),
        law_name=(
            attrs.get("lawName")
            or _frbr_value(work, "FRBRname")
            or act.get("name")
            or ""
        ),
        law_name_hanja=attrs.get("lawNameHanja") or aliases.get("hanjaTitle"),
        law_name_english=aliases.get("englishTitle"),
        short_name=aliases.get("shortTitle"),
        law_type=(
            attrs.get("lawType")
            if has_meta
            else _frbr_value(work, "FRBRsubtype")
        ),
        law_type_code=attrs.get("lawTypeCode"),
        ministry=(
            attrs.get("ministry")
            if has_meta
            else (author.get("showAs") if author is not None else None)
        ),
        ministry_code=attrs.get("ministryCode"),
        promulgation_date=(
            attrs.get("promulgationDate")
            if has_meta
            else _frbr_date(work, "promulgation")
        ),
        promulgation_no=attrs.get("promulgationNo"),
        effective_date=(
            attrs.get("effectiveDate")
            if has_meta
            else _frbr_date(expression, "effective")
        ),
        effective_end_date=attrs.get("effectiveEndDate"),
        revision_type=attrs.get("revisionType"),
        language=(
            attrs.get("language")
            if has_meta
            else (language.get("language") if language is not None else None)
        ),
        source_url=attrs.get("sourceUrl"),
        raw_path=attrs.get("rawPath"),
        raw_sha256=attrs.get("rawSha256"),
        fetched_at=attrs.get("fetchedAt"),
        departments=departments,
        contact_department_raw=_text(_child(proprietary, "contactDepartment")) or None,
        extra=extra,
    )


def _period_dates(act: ET.Element) -> dict[str, tuple[str, Optional[str]]]:
    meta = _child(act, "meta")
    events = {
        event.get("eId"): event.get("date")
        for event in _descendants(meta, "eventRef")
        if event.get("eId") and event.get("date")
    }
    periods: dict[str, tuple[str, Optional[str]]] = {}
    for group in _descendants(meta, "temporalGroup"):
        interval = _child(group, "timeInterval")
        if interval is None:
            continue
        start = interval.get("start")
        end = interval.get("end")
        if not group.get("eId") or not start:
            continue
        start_date = events.get(start.split("#", 1)[-1])
        end_date = events.get(end.split("#", 1)[-1]) if end else None
        if start_date:
            periods[group.get("eId")] = (start_date, end_date)
    return periods


# -------------------------------------------------------------------- units
def _blocks(container: Optional[ET.Element]) -> tuple[Optional[str], list[str]]:
    if container is None:
        return None, []
    texts: list[str] = []
    notes: list[str] = []
    for child in container:
        name = _local(child.tag)
        if name == "p":
            value = _text(child)
            if value:
                texts.append(value)
        elif name == "block":
            for note in _children(child, "authorialNote"):
                for paragraph in _children(note, "p"):
                    value = _text(paragraph)
                    if value:
                        notes.append(value)
        elif name == "authorialNote":
            for paragraph in _children(child, "p"):
                value = _text(paragraph)
                if value:
                    notes.append(value)
    return ("\n\n".join(texts) or None), notes


def _decode_units(
    parent: ET.Element,
    periods: dict[str, tuple[str, Optional[str]]],
) -> list[Unit]:
    units: list[Unit] = []
    for child in parent:
        if _local(child.tag) in _UNIT_LEVELS:
            units.append(_decode_unit(child, periods))
    return units


def _decode_unit(
    element: ET.Element,
    periods: dict[str, tuple[str, Optional[str]]],
) -> Unit:
    level = _UNIT_LEVELS[_local(element.tag)]
    path = element.get("eId") or ""
    children = _decode_units(element, periods)
    container = _child(element, "intro") if children else _child(element, "content")
    text, notes = _blocks(container)

    period = element.get("period")
    effective = None
    effective_end = None
    if period:
        bounds = periods.get(period.split("#", 1)[-1])
        if bounds is not None:
            effective, effective_end = bounds
    if effective is None:
        effective = _kr_attr(element, "effectiveDate")
    if effective_end is None:
        effective_end = _kr_attr(element, "effectiveEndDate")

    return Unit(
        level=level,
        path=path,
        num=_child_text(element, "num") or None,
        heading=_child_text(element, "heading") or None,
        text=text,
        children=children,
        source_key=_kr_attr(element, "sourceKey"),
        effective_date=effective,
        effective_end_date=effective_end,
        revision_type=_kr_attr(element, "revisionType"),
        changed=_bool(_kr_attr(element, "changed")),
        moved_from=_kr_attr(element, "movedFrom"),
        moved_to=_kr_attr(element, "movedTo"),
        notes=notes,
    )


# ------------------------------------------------------------------- bylaws
def _is_bylaw(element: ET.Element) -> bool:
    eid = element.get("eId") or ""
    if eid.startswith("hcontainer_buchik_"):
        return True
    return (
        element.get("name") == "부칙"
        and _child(element, "num") is None
        and _child_text(element, "heading") == "부칙"
    )


def _render_bylaw_text(preamble: Optional[str], articles: list[Unit]) -> str:
    blocks: list[str] = []
    if preamble:
        blocks.append(preamble)
    for article in articles:
        label = article.num or ""
        if article.heading:
            label = f"{label}({article.heading})"
        body = article.text or ""
        blocks.append(f"{label} {body}".strip())
    return "\n\n".join(block for block in blocks if block)


def _decode_bylaw(
    element: ET.Element,
    periods: dict[str, tuple[str, Optional[str]]],
    source_text: Optional[str] = None,
    source_preamble: Optional[str] = None,
) -> Bylaw:
    preamble, _notes = _blocks(_child(element, "intro"))
    if source_preamble is not None:
        preamble = source_preamble
    # Bylaw articles do not inherit the law's effective date in the source
    # model, so do not invent one here.
    articles = _decode_units(element, periods)
    content_text, _notes = _blocks(_child(element, "content"))
    if source_text is not None:
        text = source_text
    elif articles:
        text = _render_bylaw_text(preamble, articles)
    else:
        text = content_text or ""
    return Bylaw(
        text=text,
        key=_kr_attr(element, "key"),
        promulgation_date=_kr_attr(element, "promulgationDate"),
        promulgation_no=_kr_attr(element, "promulgationNo"),
        preamble=preamble,
        articles=articles,
    )


# ------------------------------------------------------------------ annexes
def _annex_lines(main_body: Optional[ET.Element]) -> list[str]:
    lines: list[str] = []
    if main_body is None:
        return lines
    for child in main_body:
        name = _local(child.tag)
        if name == "p":
            value = (_raw_text(child) or "").strip()
            if value:
                lines.extend(line.strip() for line in value.split("\n") if line.strip())
        elif name == "table":
            lines.extend(render_table(child))
    return lines


def _decode_annexes(
    act: ET.Element,
    annex_texts: Optional[dict[str, str]] = None,
) -> list[Annex]:
    annex_texts = annex_texts or {}
    attachments = _child(act, "attachments")
    annexes: list[Annex] = []
    for index, attachment in enumerate(_children(attachments, "attachment"), start=1):
        doc = _child(attachment, "doc")
        if doc is None:
            continue
        meta = _child(doc, "meta")
        proprietary = _child(meta, "proprietary")
        annex_meta = _child(proprietary, "annexMeta")
        attrs = annex_meta.attrib if annex_meta is not None else {}
        main_body = _child(doc, "mainBody")

        links = {
            link.get("name"): _text(link)
            for link in _children(_child(proprietary, "fileLinks"), "link")
            if link.get("name")
        }
        names = {
            name.get("name"): _text(name)
            for name in _children(_child(proprietary, "fileNames"), "fileName")
            if name.get("name")
        }

        label = attrs.get("label") or doc.get("name") or f"별표 {index}"
        text = annex_texts.get(str(index))
        if text is None:
            text = "\n".join(_annex_lines(main_body))
        annexes.append(Annex(
            label=label,
            text=text,
            number=_int(attrs.get("number")),
            branch=_int(attrs.get("branch")),
            title=attrs.get("title") or _child_text(main_body, "heading") or None,
            kind=attrs.get("kind"),
            key=attrs.get("key"),
            effective_date=attrs.get("effectiveDate"),
            title_raw=attrs.get("titleRaw"),
            file_links=links,
            file_names=names,
        ))
    return annexes


# ---------------------------------------------------------------- components
def _decode_components(act: ET.Element) -> tuple[Optional[str], Optional[str]]:
    components = _child(act, "components")
    amendment_text: Optional[str] = None
    amendment_reason: Optional[str] = None
    for component in _children(components, "component"):
        doc = _child(component, "doc")
        if doc is None:
            continue
        name = doc.get("name") or _child_text(component, "heading")
        main_body = _child(doc, "mainBody")
        paragraphs = [
            _text(paragraph)
            for paragraph in _children(main_body, "p")
            if _text(paragraph)
        ]
        text = "\n\n".join(paragraphs) or None
        if name == "개정문":
            amendment_text = text
        elif name == "제개정이유":
            amendment_reason = text
    return amendment_text, amendment_reason


# --------------------------------------------------------------------- entry
def decode_act(xml_bytes: bytes) -> RawLaw:
    """Decode an AKN ``act`` document into :class:`RawLaw`."""
    root = ET.fromstring(xml_bytes)
    act = _child(root, "act")
    if act is None:
        act = root
    meta = _decode_meta(act)
    periods = _period_dates(act)
    meta_element = _child(act, "meta")
    proprietary = _child(meta_element, "proprietary")
    source_texts = _child(proprietary, "sourceTexts")
    bylaw_texts = {
        element.get("eId"): _raw_text(element)
        for element in _children(source_texts, "bylawText")
        if element.get("eId")
    }
    bylaw_preambles = {
        element.get("eId"): _raw_text(element)
        for element in _children(source_texts, "bylawPreamble")
        if element.get("eId")
    }
    annex_texts = {
        element.get("index"): _raw_text(element)
        for element in _children(source_texts, "annexText")
        if element.get("index")
    }
    amendment_text = _raw_text(_child(source_texts, "amendmentText"))
    amendment_reason = _raw_text(_child(source_texts, "amendmentReason"))
    body = _child(act, "body")
    units: list[Unit] = []
    bylaws: list[Bylaw] = []
    for child in list(body) if body is not None else []:
        name = _local(child.tag)
        if name == "hcontainer" and _is_bylaw(child):
            eid = child.get("eId") or ""
            bylaws.append(_decode_bylaw(
                child,
                periods,
                bylaw_texts.get(eid),
                bylaw_preambles.get(eid),
            ))
        elif name in _UNIT_LEVELS:
            units.append(_decode_unit(child, periods))
    if amendment_text is None or amendment_reason is None:
        component_text, component_reason = _decode_components(act)
        if amendment_text is None:
            amendment_text = component_text
        if amendment_reason is None:
            amendment_reason = component_reason
    return RawLaw(
        meta=meta,
        units=units,
        bylaws=bylaws,
        annexes=_decode_annexes(act, annex_texts),
        amendment_text=amendment_text,
        amendment_reason=amendment_reason,
    )
