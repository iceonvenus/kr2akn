"""Small, deterministic AKN XML builder helpers.

The builder intentionally exposes only what the statute emitter needs. It uses
the OASIS AKN 3.0 namespace (the XSD target namespace) and a private ``kr``
extension namespace for provenance that has no AKN equivalent.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Iterable, Optional

from kr2akn.citations.inline import AmendmentContext, tokenize
from kr2akn.citations.resolve import LawIndex
from kr2akn.model import Unit

AKN_NS = "http://docs.oasis-open.org/legaldocml/ns/akn/3.0"
KR_NS = "urn:kr:akn:ext:1"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"

ET.register_namespace("", AKN_NS)
ET.register_namespace("kr", KR_NS)
ET.register_namespace("xsi", XSI_NS)

_MARKER_RE = re.compile(r"^[\[<]\s*([^\s\]>]+)")


def q(name: str) -> str:
    return f"{{{AKN_NS}}}{name}"


def kr(name: str) -> str:
    return f"{{{KR_NS}}}{name}"


def el(
    parent: Optional[ET.Element],
    tag: str,
    text: Optional[str] = None,
    **attrs: str,
) -> ET.Element:
    element = ET.Element(q(tag), {key: value for key, value in attrs.items() if value is not None})
    if text is not None:
        element.text = text
    if parent is not None:
        parent.append(element)
    return element


def kr_el(
    parent: Optional[ET.Element],
    tag: str,
    text: Optional[str] = None,
    **attrs: str,
) -> ET.Element:
    element = ET.Element(kr(tag), {key: value for key, value in attrs.items() if value is not None})
    if text is not None:
        element.text = text
    if parent is not None:
        parent.append(element)
    return element


def kr_attrs(**attrs: Optional[str]) -> dict[str, str]:
    """Build foreign-namespace attributes for AKN content elements.

    AKN's ``core`` attribute group allows attributes from other namespaces, so
    Korean-only provenance can travel on the element it describes instead of a
    separate side table. ``None`` values are omitted.
    """
    return {
        f"{{{KR_NS}}}{name}": value
        for name, value in attrs.items()
        if value is not None
    }


def text_blocks(text: Optional[str]) -> list[str]:
    """Split raw text into deterministic paragraph blocks."""
    if not text:
        return []
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []
    blocks = [block.strip() for block in re.split(r"\n\s*\n", normalized)]
    return [block for block in blocks if block]


def add_text_blocks(parent: ET.Element, text: Optional[str], eid_prefix: str) -> list[ET.Element]:
    paragraphs: list[ET.Element] = []
    for index, block in enumerate(text_blocks(text), start=1):
        paragraph = el(parent, "p", eId=f"{eid_prefix}__p_{index}")
        paragraph.text = block
        paragraphs.append(paragraph)
    return paragraphs


def add_rich_text(
    parent: ET.Element,
    text: str,
    eid: str,
    index: LawIndex,
    context: Optional[Unit] = None,
    *,
    scope: str = "main",
    amendment: Optional[AmendmentContext] = None,
) -> ET.Element:
    """Add a ``p`` with inline ``ref`` children for Korean citations."""
    paragraph = el(parent, "p", eId=eid)
    last: Optional[ET.Element] = None
    for segment in tokenize(
        text, index, context, scope=scope, amendment=amendment
    ):
        if segment.kind == "text":
            if last is None:
                paragraph.text = (paragraph.text or "") + segment.text
            else:
                last.tail = (last.tail or "") + segment.text
        else:
            attrs = {"href": segment.href}
            if segment.ref_type == "amendment":
                attrs.update(kr_attrs(refType="amendment"))
            ref = el(paragraph, "ref", **attrs)
            ref.text = segment.text
            last = ref
    return paragraph


def add_rich_text_blocks(
    parent: ET.Element,
    text: Optional[str],
    eid_prefix: str,
    index: LawIndex,
    context: Optional[Unit] = None,
    *,
    scope: str = "main",
    amendment: Optional[AmendmentContext] = None,
) -> list[ET.Element]:
    paragraphs: list[ET.Element] = []
    for block_index, block in enumerate(text_blocks(text), start=1):
        paragraphs.append(
            add_rich_text(
                parent,
                block,
                f"{eid_prefix}__p_{block_index}",
                index,
                context,
                scope=scope,
                amendment=amendment,
            )
        )
    return paragraphs


def marker_for(note: str) -> Optional[str]:
    match = _MARKER_RE.match(note.strip())
    return match.group(1) if match else None


def add_authorial_notes(parent: ET.Element, notes: Iterable[str], eid_prefix: str) -> None:
    notes = [note for note in notes if note and note.strip()]
    if not notes:
        return
    block = el(parent, "block", name="개정주석", eId=f"{eid_prefix}__notes")
    for index, note in enumerate(notes, start=1):
        marker = marker_for(note)
        attrs = {"eId": f"{eid_prefix}__an_{index}"}
        if marker:
            attrs["marker"] = marker
        authorial = el(block, "authorialNote", **attrs)
        paragraph = el(authorial, "p")
        paragraph.text = note.strip()


def _indent(element: ET.Element, level: int = 0, space: str = "  ") -> None:
    """Indent element-only content without touching mixed content.

    ``ET.indent`` rewrites whitespace-only tails, which corrupts the text of
    paragraphs that contain inline ``ref`` elements. Those tails are real
    content (for example the space between two citations), so mixed-content
    elements are left inline.
    """
    children = list(element)
    if not children:
        return
    mixed = element.text is not None or any(child.tail is not None for child in children)
    if mixed:
        for child in children:
            _indent(child, level + 1, space)
        return
    if element.text is None or not element.text.strip():
        element.text = "\n" + space * (level + 1)
    for index, child in enumerate(children):
        _indent(child, level + 1, space)
        if child.tail is None or not child.tail.strip():
            if index + 1 < len(children):
                child.tail = "\n" + space * (level + 1)
            else:
                child.tail = "\n" + space * level


def serialize(root: ET.Element, *, pretty: bool = True) -> bytes:
    if pretty:
        _indent(root)
    body = ET.tostring(root, encoding="utf-8", xml_declaration=False)
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + body + b"\n"


def canonicalize(xml_bytes: bytes) -> bytes:
    text = xml_bytes.decode("utf-8")
    canonical = ET.canonicalize(text, strip_text=True, rewrite_prefixes=True)
    return canonical.encode("utf-8")
