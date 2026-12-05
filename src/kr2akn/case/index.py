"""Resolve Korean case numbers to emitted judgment FRBR Work URIs.

The index is built at runtime from the caller's data directory (or from a batch
of parsed cases). It is never committed and contains no raw source data.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from kr2akn.akn import KR_NS

_CASE_NO_SPACE_RE = re.compile(r"[\sㆍ·]")
_CASE_NO_ONLY_RE = re.compile(r"\d{2,4}[가-힣]{1,4}\d+")


def normalize_case_no(value: str | None) -> str:
    return _CASE_NO_SPACE_RE.sub("", value or "")


@dataclass(frozen=True)
class CaseIndexEntry:
    case_no: str
    case_id43: str
    target: str | None = None
    case_id: str | None = None

    @property
    def work_uri(self) -> str:
        return f"/akn/kr/judgment/{self.case_id43}"

    @property
    def expression_uri(self) -> str:
        # The expression date is not needed for reference resolution; the Work
        # URI is the stable cross-document identity.
        return self.work_uri


class CaseIndex:
    """Case-number -> judgment Work URI index."""

    def __init__(self) -> None:
        self._entries: dict[str, CaseIndexEntry] = {}

    def add(
        self,
        case_no: str,
        case_id43: str | int,
        *,
        target: str | None = None,
        case_id: str | None = None,
    ) -> None:
        key = normalize_case_no(case_no)
        if not key or not str(case_id43):
            return
        self._entries[key] = CaseIndexEntry(
            case_no=case_no,
            case_id43=str(case_id43),
            target=target,
            case_id=case_id,
        )

    def add_case(self, case) -> None:
        header = getattr(case, "case_header", {}) or {}
        case_no = header.get("caseNo") or getattr(case.meta, "case_no", None)
        case_id43 = header.get("caseId") or header.get("caseId43")
        if case_no and case_id43:
            self.add(
                case_no,
                case_id43,
                target=getattr(case.meta, "target", None),
                case_id=getattr(case.meta, "case_id", None),
            )

    def resolve(self, case_no: str | None) -> CaseIndexEntry | None:
        key = normalize_case_no(case_no)
        if not key:
            return None
        entry = self._entries.get(key)
        if entry is not None:
            return entry
        # Tolerate a trailing decision kind ("2023다45678 판결") in a caller.
        match = _CASE_NO_ONLY_RE.search(key)
        return self._entries.get(match.group(0)) if match else None

    def work_uri(self, case_no: str | None) -> str | None:
        entry = self.resolve(case_no)
        return entry.work_uri if entry else None

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, case_no: object) -> bool:
        return isinstance(case_no, str) and self.resolve(case_no) is not None

    @classmethod
    def from_cases(cls, cases: Iterable) -> "CaseIndex":
        index = cls()
        for case in cases:
            index.add_case(case)
        return index

    @classmethod
    def from_akn_dir(cls, akn_dir: str | Path) -> "CaseIndex":
        """Scan emitted judgment files under ``akn/prec`` and ``akn/detc``."""
        index = cls()
        root = Path(akn_dir)
        if not root.exists():
            return index
        for path in sorted(root.glob("prec/*.akn.xml")) + sorted(root.glob("detc/*.akn.xml")):
            try:
                tree = ET.fromstring(path.read_bytes())
            except ET.ParseError:
                continue
            index.add_from_xml(tree, target=path.parent.name, case_id=path.stem.replace(".akn", ""))
        return index

    def add_from_xml(
        self,
        root: ET.Element,
        *,
        target: str | None = None,
        case_id: str | None = None,
    ) -> None:
        for element in root.iter():
            if element.tag != f"{{{KR_NS}}}caseHeader":
                continue
            case_no = element.attrib.get("caseNo")
            case_id43 = element.attrib.get("caseId") or element.attrib.get("caseId43")
            if case_no and case_id43:
                self.add(case_no, case_id43, target=target, case_id=case_id)
            return


def resolve_case_href(
    href: str,
    case_no: Optional[str],
    case_index: Optional[CaseIndex],
) -> str:
    """Return a FRBR Work URI when the case is indexed, else the input href.

    An already-resolved ``/akn/...`` URI is returned unchanged so decoding and
    re-emitting an AKN judgment is stable even if the runtime index changes.
    """
    if href.startswith("/akn/"):
        return href
    if case_index is not None and case_no:
        resolved = case_index.work_uri(case_no)
        if resolved:
            return resolved
    return href
