"""Resolve Korean article chains to AKN eIds and external URNs."""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

from kr2akn.model import RawLaw, Unit
from kr2akn.normalize import parse_circled, parse_int

if TYPE_CHECKING:
    from kr2akn.case.index import CaseIndex

_ARTICLE_RE = re.compile(r"제\s*(\d+)\s*조(?:\s*의\s*(\d+))?")
_POINT_RE = re.compile(r"(\d+)(?:\s*의\s*(\d+))?")
_MOK_RE = re.compile(r"([가-하])(?:\s*의\s*(\d+))?")


@dataclass(frozen=True)
class Chain:
    jo: int
    branch: int = 0
    hang: Optional[int] = None
    ho: Optional[int] = None
    mok: Optional[str] = None

    @classmethod
    def parse(cls, text: Optional[str]) -> Optional["Chain"]:
        if not text:
            return None
        match = re.match(
            r"제\s*(\d+)\s*조"
            r"(?:\s*의\s*(\d+))?"
            r"(?:\s*제\s*(\d+)\s*항)?"
            r"(?:\s*제\s*(\d+)\s*호)?"
            r"(?:\s*([가-하])\s*목)?",
            text,
        )
        if not match:
            return None
        return cls(
            jo=int(match.group(1)),
            branch=int(match.group(2) or 0),
            hang=int(match.group(3)) if match.group(3) else None,
            ho=int(match.group(4)) if match.group(4) else None,
            mok=match.group(5),
        )


def normalize_law_name(name: str) -> str:
    return re.sub(r"[\sㆍ·「」『』]", "", name or "")


class LawIndex:
    def __init__(self, law: RawLaw, case_index: "CaseIndex | None" = None) -> None:
        self.law = law
        self.case_index = case_index
        self.current_law_name = law.meta.law_name
        self.current_law_uri = f"/akn/kr/act/{law.meta.law_id}"
        self.articles: dict[tuple[int, int], Unit] = {}
        self.paragraphs: dict[tuple[int, int, int], Unit] = {}
        self.points: dict[tuple[int, int, Optional[int], int, int], Unit] = {}
        self.indents: dict[tuple[int, int, Optional[int], int, str, int], Unit] = {}
        for unit in law.units:
            self._walk(unit)

    def _walk(
        self,
        unit: Unit,
        article_key: Optional[tuple[int, int]] = None,
        para_key: Optional[int] = None,
        point_key: Optional[tuple[int, int]] = None,
    ) -> None:
        if unit.level == "ARTICLE":
            article_key = _article_key(unit.num)
            para_key = None
            point_key = None
            if article_key is not None:
                self.articles[article_key] = unit
        elif unit.level == "PARAGRAPH" and article_key is not None:
            para_key = _int_label(unit.num)
            point_key = None
            if para_key is not None:
                self.paragraphs[(article_key[0], article_key[1], para_key)] = unit
        elif unit.level == "POINT" and article_key is not None:
            point_key = _point_key(unit.num)
            if point_key is not None:
                self.points[
                    (article_key[0], article_key[1], para_key, point_key[0], point_key[1])
                ] = unit
        elif unit.level == "INDENT" and article_key is not None and point_key is not None:
            mok_key = _mok_key(unit.num)
            if mok_key is not None:
                self.indents[
                    (
                        article_key[0],
                        article_key[1],
                        para_key,
                        point_key[0],
                        mok_key[0],
                        mok_key[1],
                    )
                ] = unit

        for child in unit.children:
            self._walk(child, article_key, para_key, point_key)

    def resolve_chain(self, chain: Optional[Chain]) -> Optional[str]:
        if chain is None:
            return None
        article = self.articles.get((chain.jo, chain.branch))
        if article is None:
            return None
        if chain.hang is None and chain.ho is None:
            return article.path

        if chain.hang is not None:
            paragraph = self.paragraphs.get((chain.jo, chain.branch, chain.hang))
            if chain.ho is None:
                return paragraph.path if paragraph else article.path
            point = self.points.get((chain.jo, chain.branch, chain.hang, chain.ho, 0))
            if point is None:
                return paragraph.path if paragraph else article.path
            if chain.mok is None:
                return point.path
            indent = self.indents.get(
                (chain.jo, chain.branch, chain.hang, chain.ho, chain.mok, 0)
            )
            return indent.path if indent else point.path

        # No 항, but a 호: points directly under the article.
        point = self.points.get((chain.jo, chain.branch, None, chain.ho, 0))
        if point is None:
            return article.path
        if chain.mok is None:
            return point.path
        indent = self.indents.get((chain.jo, chain.branch, None, chain.ho, chain.mok, 0))
        return indent.path if indent else point.path

    def resolve_reference(
        self,
        *,
        chain: Optional[Chain],
        law_name: Optional[str],
        context: Optional[Unit],
        raw: str,
    ) -> tuple[str, str]:
        if law_name is not None:
            if normalize_law_name(law_name) == normalize_law_name(self.current_law_name):
                if chain is None:
                    return self.current_law_uri, "internal"
                eid = self.resolve_chain(chain)
                if eid:
                    return f"#{eid}", "internal"
                return self._unresolved(raw), "unresolved"
            quoted = urllib.parse.quote(law_name, safe="")
            return f"urn:kr:law-name:{quoted}", "external"

        eid = self.resolve_chain(chain)
        if eid:
            return f"#{eid}", "internal"
        return self._unresolved(raw), "unresolved"

    @staticmethod
    def _unresolved(raw: str) -> str:
        return f"urn:kr:unresolved:{urllib.parse.quote(raw, safe='')}"

    def case_urn(self, case_no: str) -> str:
        if self.case_index is not None:
            resolved = self.case_index.work_uri(case_no)
            if resolved:
                return resolved
        return f"urn:kr:case:{urllib.parse.quote(case_no, safe='')}"


def _article_key(num: Optional[str]) -> Optional[tuple[int, int]]:
    if not num:
        return None
    match = _ARTICLE_RE.match(num)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2) or 0)


def _int_label(num: Optional[str]) -> Optional[int]:
    if not num:
        return None
    return parse_circled(num) or parse_int(num)


def _point_key(num: Optional[str]) -> Optional[tuple[int, int]]:
    if not num:
        return None
    match = _POINT_RE.match(num)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2) or 0)


def _mok_key(num: Optional[str]) -> Optional[tuple[str, int]]:
    if not num:
        return None
    match = _MOK_RE.match(num)
    if not match:
        return None
    return match.group(1), int(match.group(2) or 0)
