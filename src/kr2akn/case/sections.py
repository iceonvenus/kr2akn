"""Split Korean judgment text into AKN judgmentBody sections."""

from __future__ import annotations

import re
from typing import Optional

from kr2akn.model import CaseSection

_MARKER_RE = re.compile(r"(?:^|\n)\s*[【\[]\s*([^】\]]+?)\s*[】\]]\s*")
_KOREAN_RE = re.compile(r"[가-힣]")

_KIND_BY_HEADING = {
    "주문": "decision",
    "이유": "motivation",
    "판시사항": "arguments",
    "판결요지": "background",
    "결정요지": "background",
    "법리": "motivation",
    "결론": "decision",
    "상고이유": "arguments",
    "항소이유": "arguments",
    "청구취지": "arguments",
    "원고": "introduction",
    "피고": "introduction",
    "상고인": "introduction",
    "피상고인": "introduction",
    "원심판결": "introduction",
    "청구인": "introduction",
    "피청구인": "introduction",
    "신청인": "introduction",
    "피신청인": "introduction",
}


def normalize_full_text(text: Optional[str]) -> str:
    if not text:
        return ""
    value = text.replace("<br/>", "\n").replace("<br>", "\n").replace("</br>", "\n")
    value = value.replace("\u3000", " ").replace("&nbsp;", " ")
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    return value.strip()


def _heading_key(heading: str) -> str:
    return re.sub(r"[\s,ㆍ·]", "", heading)


def _kind_for(heading: str) -> str:
    key = _heading_key(heading)
    if key in _KIND_BY_HEADING:
        return _KIND_BY_HEADING[key]
    for marker, kind in _KIND_BY_HEADING.items():
        if key.startswith(marker):
            return kind
    return "background"


def split_full_text(text: Optional[str]) -> list[CaseSection]:
    value = normalize_full_text(text)
    if not value:
        return []

    matches = [match for match in _MARKER_RE.finditer(value) if _KOREAN_RE.search(match.group(1))]
    if not matches:
        return [CaseSection(kind="motivation", heading=None, text=value)]

    sections: list[CaseSection] = []
    first = matches[0]
    lead = value[: first.start()].strip()
    if lead:
        sections.append(CaseSection(kind="introduction", heading=None, text=lead))

    for index, match in enumerate(matches):
        heading = match.group(1).strip()
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(value)
        body = value[start:end].strip()
        if not body:
            continue
        sections.append(CaseSection(kind=_kind_for(heading), heading=heading, text=body))
    return sections


def build_sections(
    issues: Optional[str],
    summary: Optional[str],
    full_text: Optional[str],
) -> list[CaseSection]:
    sections: list[CaseSection] = []
    if issues:
        sections.append(CaseSection(kind="arguments", heading="판시사항", text=issues.strip()))
    if summary:
        sections.append(CaseSection(kind="background", heading="판결요지", text=summary.strip()))
    sections.extend(split_full_text(full_text))
    if not sections and full_text:
        sections.append(CaseSection(kind="motivation", heading=None, text=normalize_full_text(full_text)))
    return sections
