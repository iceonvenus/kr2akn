"""Typed intermediate model for raw Korean statute XML.

This is intentionally independent of AKN. The reader produces this model, the
schema reporter inspects it, and a later emitter maps it to AKN.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any, Optional

SCHEMA_VERSION = "kr2akn.raw-law.v1"


def _known_fields(cls: type) -> set[str]:
    return {item.name for item in fields(cls)}


def _pick(cls: type, data: dict[str, Any]) -> dict[str, Any]:
    names = _known_fields(cls)
    return {key: value for key, value in data.items() if key in names}


# Unit levels, ordered from coarsest to finest.
LEVELS = (
    "PART",
    "CHAPTER",
    "SECTION",
    "SUBSECTION",
    "HCONTAINER",
    "ARTICLE",
    "PARAGRAPH",
    "POINT",
    "INDENT",
)

HEADING_LEVELS = {"PART", "CHAPTER", "SECTION", "SUBSECTION", "HCONTAINER"}


@dataclass
class LawMeta:
    law_id: str
    law_name: str
    law_key: Optional[str] = None
    law_name_hanja: Optional[str] = None
    law_name_english: Optional[str] = None
    short_name: Optional[str] = None
    law_type: Optional[str] = None
    law_type_code: Optional[str] = None
    ministry: Optional[str] = None
    ministry_code: Optional[str] = None
    promulgation_date: Optional[str] = None
    promulgation_no: Optional[str] = None
    effective_date: Optional[str] = None
    effective_end_date: Optional[str] = None
    revision_type: Optional[str] = None
    language: Optional[str] = None
    source_url: Optional[str] = None
    raw_path: Optional[str] = None
    raw_sha256: Optional[str] = None
    fetched_at: Optional[str] = None
    departments: list[dict[str, str]] = field(default_factory=list)
    contact_department_raw: Optional[str] = None
    extra: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LawMeta":
        return cls(**_pick(cls, data))


@dataclass
class Unit:
    level: str
    path: str
    num: Optional[str] = None
    heading: Optional[str] = None
    text: Optional[str] = None
    children: list["Unit"] = field(default_factory=list)
    source_key: Optional[str] = None
    effective_date: Optional[str] = None
    effective_end_date: Optional[str] = None
    revision_type: Optional[str] = None
    changed: Optional[bool] = None
    moved_from: Optional[str] = None
    moved_to: Optional[str] = None
    notes: list[str] = field(default_factory=list)
    raw: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["children"] = [child.to_dict() for child in self.children]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Unit":
        payload = _pick(cls, data)
        payload["children"] = [
            cls.from_dict(child) for child in data.get("children") or []
        ]
        return cls(**payload)

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()


@dataclass
class Bylaw:
    text: str
    key: Optional[str] = None
    promulgation_date: Optional[str] = None
    promulgation_no: Optional[str] = None
    preamble: Optional[str] = None
    articles: list[Unit] = field(default_factory=list)
    raw: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Bylaw":
        payload = _pick(cls, data)
        payload["articles"] = [
            Unit.from_dict(article) for article in data.get("articles") or []
        ]
        return cls(**payload)


@dataclass
class Annex:
    label: str
    text: str
    number: Optional[int] = None
    branch: Optional[int] = None
    title: Optional[str] = None
    kind: Optional[str] = None
    key: Optional[str] = None
    effective_date: Optional[str] = None
    title_raw: Optional[str] = None
    file_links: dict[str, str] = field(default_factory=dict)
    file_names: dict[str, str] = field(default_factory=dict)
    raw: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Annex":
        return cls(**_pick(cls, data))


@dataclass
class CaseMeta:
    case_id: str
    case_no: str
    case_name: Optional[str] = None
    court: Optional[str] = None
    decision_date: Optional[str] = None
    case_type: Optional[str] = None
    decision_type: Optional[str] = None
    source: Optional[str] = None
    target: str = "prec"
    source_url: Optional[str] = None
    raw_path: Optional[str] = None
    raw_sha256: Optional[str] = None
    fetched_at: Optional[str] = None
    extra: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CaseMeta":
        return cls(**_pick(cls, data))


@dataclass
class CaseSection:
    kind: str
    text: str
    heading: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CaseSection":
        return cls(**_pick(cls, data))


@dataclass
class CaseRef:
    kind: str  # "article" | "case"
    raw: str
    href: str
    law_name: Optional[str] = None
    article_chain: Optional[str] = None
    case_no: Optional[str] = None
    court: Optional[str] = None
    decision_date: Optional[str] = None
    decision_kind: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CaseRef":
        return cls(**_pick(cls, data))


@dataclass
class CaseDocument:
    meta: CaseMeta
    issues: Optional[str] = None
    summary: Optional[str] = None
    full_text: Optional[str] = None
    ref_articles: Optional[str] = None
    ref_cases: Optional[str] = None
    target_articles: Optional[str] = None
    sections: list[CaseSection] = field(default_factory=list)
    refs: list[CaseRef] = field(default_factory=list)
    case_header: dict[str, Any] = field(default_factory=dict)
    schema_version: str = "kr2akn.raw-case.v1"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "meta": self.meta.to_dict(),
            "issues": self.issues,
            "summary": self.summary,
            "full_text": self.full_text,
            "ref_articles": self.ref_articles,
            "ref_cases": self.ref_cases,
            "target_articles": self.target_articles,
            "sections": [section.to_dict() for section in self.sections],
            "refs": [ref.to_dict() for ref in self.refs],
            "case_header": self.case_header,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CaseDocument":
        return cls(
            meta=CaseMeta.from_dict(data.get("meta") or {}),
            issues=data.get("issues"),
            summary=data.get("summary"),
            full_text=data.get("full_text"),
            ref_articles=data.get("ref_articles"),
            ref_cases=data.get("ref_cases"),
            target_articles=data.get("target_articles"),
            sections=[
                CaseSection.from_dict(section)
                for section in data.get("sections") or []
            ],
            refs=[CaseRef.from_dict(ref) for ref in data.get("refs") or []],
            case_header=dict(data.get("case_header") or {}),
            schema_version=data.get("schema_version") or "kr2akn.raw-case.v1",
        )


@dataclass
class RawLaw:
    meta: LawMeta
    units: list[Unit] = field(default_factory=list)
    bylaws: list[Bylaw] = field(default_factory=list)
    annexes: list[Annex] = field(default_factory=list)
    amendment_text: Optional[str] = None
    amendment_reason: Optional[str] = None
    schema_version: str = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "meta": self.meta.to_dict(),
            "units": [unit.to_dict() for unit in self.units],
            "bylaws": [b.to_dict() for b in self.bylaws],
            "annexes": [a.to_dict() for a in self.annexes],
            "amendment_text": self.amendment_text,
            "amendment_reason": self.amendment_reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RawLaw":
        return cls(
            meta=LawMeta.from_dict(data.get("meta") or {}),
            units=[Unit.from_dict(unit) for unit in data.get("units") or []],
            bylaws=[Bylaw.from_dict(bylaw) for bylaw in data.get("bylaws") or []],
            annexes=[Annex.from_dict(annex) for annex in data.get("annexes") or []],
            amendment_text=data.get("amendment_text"),
            amendment_reason=data.get("amendment_reason"),
            schema_version=data.get("schema_version") or SCHEMA_VERSION,
        )

    def iter_units(self):
        for unit in self.units:
            yield from unit.walk()

    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for unit in self.iter_units():
            counts[unit.level] = counts.get(unit.level, 0) + 1
        return counts
