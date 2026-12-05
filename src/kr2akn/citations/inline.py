"""Inline citation tokenizer."""

from __future__ import annotations

import urllib.parse
from dataclasses import dataclass
from typing import Optional

from kr2akn.citations.patterns import (
    BARE_RE,
    CASE_RE,
    LAW_QUOTED_RE,
    SAME_BYLAW_RE,
    SAME_LAW_RE,
)
from kr2akn.citations.resolve import Chain, LawIndex


@dataclass(frozen=True)
class Segment:
    kind: str  # "text" | "ref"
    text: str
    href: Optional[str] = None
    ref_type: Optional[str] = None


@dataclass(frozen=True)
class AmendmentContext:
    """Identity of the amendment document a 부칙/개정문 belongs to.

    Article numbers inside a 부칙 or 개정문 do not reliably point at the
    consolidated main law. They are emitted as amendment-scoped references so a
    consumer can distinguish them from main-law ``#eId`` citations. A
    ``이 부칙 제N조`` reference is resolved to the bylaw's own article path when
    that article exists.
    """

    law_id: str
    promulgation_no: Optional[str] = None
    bylaw_eid: Optional[str] = None
    bylaw_articles: Optional[dict[tuple[int, int], str]] = None

    def uri(self, raw: str) -> str:
        base = f"urn:kr:amendment:{urllib.parse.quote(self.law_id, safe='')}"
        if self.promulgation_no:
            base += f":{urllib.parse.quote(self.promulgation_no, safe='')}"
        if self.bylaw_eid:
            base += f":{urllib.parse.quote(self.bylaw_eid, safe='')}"
        return f"{base}:{urllib.parse.quote(raw, safe='')}"

    def bylaw_article(self, chain: Optional[Chain]) -> Optional[str]:
        if chain is None or self.bylaw_articles is None:
            return None
        # The bylaw article is the nearest available ancestor even when the
        # citation continues with 항/호/목.
        return self.bylaw_articles.get((chain.jo, chain.branch))


@dataclass(frozen=True)
class _Candidate:
    start: int
    end: int
    priority: int
    kind: str
    text: str
    law_name: Optional[str] = None
    chain: Optional[str] = None
    case_no: Optional[str] = None


def _candidates(text: str) -> list[_Candidate]:
    out: list[_Candidate] = []

    for match in LAW_QUOTED_RE.finditer(text):
        out.append(_Candidate(
            start=match.start(),
            end=match.end(),
            priority=4,
            kind="law",
            text=match.group(0),
            law_name=match.group("law"),
            chain=match.group("chain"),
        ))

    for match in SAME_BYLAW_RE.finditer(text):
        out.append(_Candidate(
            start=match.start(),
            end=match.end(),
            priority=5,
            kind="same_bylaw",
            text=match.group(0),
            chain=match.group("chain"),
        ))

    for match in SAME_LAW_RE.finditer(text):
        out.append(_Candidate(
            start=match.start(),
            end=match.end(),
            priority=3,
            kind="same_law",
            text=match.group(0),
            chain=match.group("chain"),
        ))

    for match in CASE_RE.finditer(text):
        out.append(_Candidate(
            start=match.start(),
            end=match.end(),
            priority=2,
            kind="case",
            text=match.group(0),
            case_no=match.group("case_no"),
        ))

    for match in BARE_RE.finditer(text):
        out.append(_Candidate(
            start=match.start(),
            end=match.end(),
            priority=1,
            kind="bare",
            text=match.group(0),
            chain=match.group("chain"),
        ))

    return out


def _select(candidates: list[_Candidate]) -> list[_Candidate]:
    # Prefer earlier starts; at the same start prefer higher priority and then
    # the longer match. Skip any candidate that overlaps a selected one.
    ordered = sorted(candidates, key=lambda c: (c.start, -c.priority, -(c.end - c.start)))
    selected: list[_Candidate] = []
    last_end = -1
    for candidate in ordered:
        if candidate.start < last_end:
            continue
        selected.append(candidate)
        last_end = candidate.end
    return selected


def tokenize(
    text: str,
    index: LawIndex,
    context=None,
    *,
    scope: str = "main",
    amendment: Optional[AmendmentContext] = None,
) -> list[Segment]:
    """Split text into plain text and reference segments.

    ``scope`` is ``"main"`` for the consolidated law body, ``"bylaw"`` for a
    부칙, and ``"amendment"`` for 개정문/제개정이유. In the latter two scopes a
    bare article chain is emitted as an amendment reference instead of being
    resolved against the main-law index.
    """
    if not text:
        return []
    selected = _select(_candidates(text))
    if not selected:
        return [Segment("text", text)]

    segments: list[Segment] = []
    cursor = 0
    for candidate in selected:
        if candidate.start > cursor:
            segments.append(Segment("text", text[cursor:candidate.start]))

        if candidate.kind == "same_bylaw":
            chain = Chain.parse(candidate.chain) if candidate.chain else None
            path = amendment.bylaw_article(chain) if amendment else None
            if path:
                href = f"#{path}"
            elif amendment is not None and amendment.bylaw_eid:
                href = f"#{amendment.bylaw_eid}"
            elif amendment is not None:
                href = amendment.uri(candidate.text)
            else:
                href = index._unresolved(candidate.text)
            segments.append(
                Segment("ref", candidate.text, href=href, ref_type="amendment")
            )
        elif candidate.kind == "bare" and scope != "main":
            href = (
                amendment.uri(candidate.text)
                if amendment is not None
                else index._unresolved(candidate.text)
            )
            segments.append(
                Segment("ref", candidate.text, href=href, ref_type="amendment")
            )
        elif candidate.kind in {"law", "same_law", "bare"}:
            chain = Chain.parse(candidate.chain) if candidate.chain else None
            law_name = candidate.law_name
            if candidate.kind == "same_law":
                law_name = index.current_law_name
            href, ref_type = index.resolve_reference(
                chain=chain,
                law_name=law_name,
                context=context,
                raw=candidate.text,
            )
            segments.append(Segment("ref", candidate.text, href=href, ref_type=ref_type))
        elif candidate.kind == "case":
            segments.append(Segment(
                "ref",
                candidate.text,
                href=index.case_urn(candidate.case_no or candidate.text),
                ref_type="case",
            ))
        cursor = candidate.end

    if cursor < len(text):
        segments.append(Segment("text", text[cursor:]))
    return [segment for segment in segments if segment.text]
