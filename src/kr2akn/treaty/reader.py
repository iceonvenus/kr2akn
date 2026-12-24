"""Korean National Law Information Center treaty (``target=trty``) parsing.

The law.go.kr ``lawService.do?target=trty`` response carries treaty metadata
under ``조약기본정보`` and the Korean/English treaty body under ``조약내용`` /
``조약본문`` and ``조약영문내용`` / ``영문조약내용``. This module turns that raw
XML into a small typed model that mirrors the statute reader.

Article labels are kept exactly as published (``제1조`` / ``Article 1``) while
the emitter derives a language-neutral ``art_{N}`` eId from the article number
so the Korean and English expressions stay aligned.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Iterator, NamedTuple, Optional

from kr2akn.errors import ParseError
from kr2akn.normalize import clean_text, parse_date

SCHEMA_VERSION = "kr2akn.treaty.v1"

_META_TAGS = ("조약기본정보", "기본정보", "조약정보")
_KO_CONTENT_TAGS = (
    "조약내용",
    "조약전문",
    "조약본문",
    "조약맺음말",
    "국문내용",
    "한글내용",
    "조약국문내용",
    "국문",
    "맺음말",
    "최종문",
)
_EN_CONTENT_TAGS = (
    "조약영문내용",
    "영문조약내용",
    "조약영문본문",
    "영문조약본문",
    "조약영문전문",
    "영문전문",
    "조약영문맺음말",
    "영문맺음말",
    "영문내용",
    "영어내용",
    "조약영문",
    "영문",
    "English",
    "english",
)

_BLOCK_TAGS = {
    "조약전문",
    "전문",
    "조약본문",
    "본문",
    "맺음말",
    "최종문",
    "결문",
    "서명",
    "서명문",
    "조문",
    "단",
    "항",
    "호",
    "목",
    "p",
    "para",
    "paragraph",
    "article",
    "부속서",
}

_KO_ARTICLE_RE = re.compile(
    r"(?m)^[ \t]*제[ \t]*(\d+)[ \t]*조(?:[ \t]*의[ \t]*(\d+))?"
    r"[ \t]*(?:\(([^)\n]*)\)|\[([^\]\n]*)\]|<([^>\n]*)>)?[ \t]*"
)
_KO_ARTICLE_INLINE_RE = re.compile(
    r"제[ \t]*(\d+)[ \t]*조(?:[ \t]*의[ \t]*(\d+))?"
    r"[ \t]*(?:\(([^)\n]*)\)|\[([^\]\n]*)\]|<([^>\n]*)>)?"
)
_EN_ARTICLE_RE = re.compile(
    r"(?im)^[ \t]*Article[ \t]+(\d+)(?:[ \t]*[-–][ \t]*(\d+))?"
    r"(?:[ \t]*\n?[ \t]*\(([^)\n]*)\))?[ \t]*[.:]?[ \t]*"
)
_EN_ARTICLE_INLINE_RE = re.compile(
    r"(?i)Article[ \t]+(\d+)(?:[ \t]*[-–][ \t]*(\d+))?"
    r"(?:[ \t]*\(([^)\n]*)\))?"
)

_KO_CONCLUSION_RE = re.compile(
    r"(?m)^[ \t]*(?:"
    r"이상(?:의)?[ \t]+증거로|"
    r"위[ \t]+증거로|"
    r"이에[ \t]+대한[ \t]+증거로|"
    r"(?:이|본)[ \t]+(?:협약|조약|협정|의정서)의[ \t]+정본|"
    r"정본(?:은|을)|"
    r"\(서명\)|"
    r"서명(?:일|자|란)?[ \t]*[:：]|"
    r"IN[ \t]+WITNESS[ \t]+WHEREOF|"
    r"DONE[ \t]+(?:at|in)|"
    r"IN[ \t]+FAITH[ \t]+WHEREOF"
    r")",
)
_EN_CONCLUSION_RE = re.compile(
    r"(?im)^[ \t]*(?:"
    r"IN[ \t]+WITNESS[ \t]+WHEREOF|"
    r"DONE[ \t]+(?:at|in)|"
    r"IN[ \t]+FAITH[ \t]+WHEREOF|"
    r"SIGNED[ \t]+at"
    r")",
)


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def _normalize_type(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    lowered = value.strip().lower()
    if "양자" in value or "bilateral" in lowered:
        return "bilateral"
    if "다자" in value or "multilateral" in lowered:
        return "multilateral"
    return value.strip() or None


def _first_value(values: dict[str, str], *names: str) -> Optional[str]:
    for name in names:
        value = (values.get(name) or "").strip()
        if value:
            return value
    return None


def _flatten_values(element: ET.Element) -> dict[str, str]:
    """Collect tag → text for all descendants, keeping first non-empty value."""
    values: dict[str, str] = {}
    for child in element.iter():
        if child is element:
            continue
        tag = _strip_ns(child.tag)
        text = clean_text(html.unescape("".join(child.itertext())))
        if text and tag not in values:
            values[tag] = text
    for key, value in element.attrib.items():
        tag = _strip_ns(key)
        decoded = html.unescape(value) if value else value
        if decoded and decoded.strip() and tag not in values:
            values[tag] = decoded.strip()
    return values


def _normalize_content(raw: str) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    lines = [line.strip() for line in text.split("\n")]
    out: list[str] = []
    blank = False
    for line in lines:
        if not line:
            if out and not blank:
                out.append("")
            blank = True
            continue
        out.append(line)
        blank = False
    return "\n".join(out).strip()


def _element_text_block(element: Optional[ET.Element]) -> str:
    """Extract text while preserving boundaries between child blocks."""
    if element is None:
        return ""
    parts: list[str] = []

    def emit_newline() -> None:
        if parts and not parts[-1].endswith("\n"):
            parts.append("\n")

    def walk(node: ET.Element) -> None:
        if node.text:
            parts.append(node.text)
        for child in node:
            tag = _strip_ns(child.tag)
            block = tag in _BLOCK_TAGS or bool(len(child))
            if block:
                emit_newline()
            walk(child)
            if block:
                emit_newline()
            if child.tail:
                parts.append(child.tail)

    walk(element)
    return "".join(parts)


def _find_content_elements(root: ET.Element, tags: tuple[str, ...]) -> list[ET.Element]:
    wanted = set(tags)
    found: list[tuple[ET.Element, tuple[ET.Element, ...]]] = []

    def walk(node: ET.Element, ancestors: tuple[ET.Element, ...]) -> None:
        for child in node:
            if _strip_ns(child.tag) in wanted:
                found.append((child, ancestors + (node,)))
            walk(child, ancestors + (node,))

    if _strip_ns(root.tag) in wanted:
        found.append((root, ()))
    walk(root, ())

    ancestor_ids = {id(element) for element, _ancestors in found}
    selected: list[ET.Element] = []
    for element, ancestors in found:
        if any(id(ancestor) in ancestor_ids for ancestor in ancestors):
            continue
        selected.append(element)
    return selected


def _extract_content_text(
    root: ET.Element, tags: tuple[str, ...]
) -> Optional[str]:
    elements = _find_content_elements(root, tags)
    if not elements:
        return None
    chunks = [_normalize_content(_element_text_block(element)) for element in elements]
    text = _normalize_content("\n\n".join(chunk for chunk in chunks if chunk))
    return text or None


@dataclass(frozen=True)
class TreatyMeta:
    treaty_id: str
    treaty_no: Optional[str] = None
    title_ko: Optional[str] = None
    title_en: Optional[str] = None
    treaty_type: Optional[str] = None
    effective_date: Optional[str] = None
    signed_date: Optional[str] = None
    gazette_date: Optional[str] = None
    counterparty: Optional[str] = None
    international_alias: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class TreatyArticle(NamedTuple):
    num: str
    heading: Optional[str]
    text: Optional[str]


@dataclass
class TreatyContent:
    preamble: Optional[str]
    articles: list[TreatyArticle] = field(default_factory=list)
    conclusions: Optional[str] = None

    def __iter__(self) -> Iterator[Any]:
        yield self.preamble
        yield self.articles
        yield self.conclusions

    def to_dict(self) -> dict[str, Any]:
        return {
            "preamble": self.preamble,
            "articles": [list(article) for article in self.articles],
            "conclusions": self.conclusions,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TreatyContent":
        articles = [
            TreatyArticle(
                num=item[0],
                heading=item[1] if len(item) > 1 else None,
                text=item[2] if len(item) > 2 else None,
            )
            if not isinstance(item, dict)
            else TreatyArticle(
                num=item.get("num", ""),
                heading=item.get("heading"),
                text=item.get("text"),
            )
            for item in data.get("articles") or []
        ]
        return cls(
            preamble=data.get("preamble"),
            articles=articles,
            conclusions=data.get("conclusions"),
        )


@dataclass
class TreatyDocument:
    meta: TreatyMeta
    korean: TreatyContent
    english: Optional[TreatyContent] = None
    schema_version: str = SCHEMA_VERSION

    @property
    def kor(self) -> TreatyContent:
        return self.korean

    @property
    def eng(self) -> Optional[TreatyContent]:
        return self.english

    @property
    def has_english(self) -> bool:
        return self.english is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "meta": asdict(self.meta),
            "korean": self.korean.to_dict(),
            "english": self.english.to_dict() if self.english else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TreatyDocument":
        meta_data = data.get("meta") or {}
        known = {item.name for item in fields(TreatyMeta)}
        return cls(
            meta=TreatyMeta(**{
                key: value
                for key, value in meta_data.items()
                if key in known
            }),
            korean=TreatyContent.from_dict(data.get("korean") or {}),
            english=(
                TreatyContent.from_dict(data["english"])
                if data.get("english")
                else None
            ),
            schema_version=data.get("schema_version") or SCHEMA_VERSION,
        )


def _article_matches(text: str, language: str) -> list[re.Match[str]]:
    if language == "eng":
        matches = list(_EN_ARTICLE_RE.finditer(text))
        if len(matches) < 2:
            inline = list(_EN_ARTICLE_INLINE_RE.finditer(text))
            if len(inline) > len(matches):
                matches = inline
        return matches
    matches = list(_KO_ARTICLE_RE.finditer(text))
    if len(matches) < 2:
        inline = list(_KO_ARTICLE_INLINE_RE.finditer(text))
        if len(inline) > len(matches):
            matches = inline
    return matches


def _match_heading(match: re.Match[str]) -> Optional[str]:
    for group in match.groups()[2:]:
        if group:
            cleaned = clean_text(group)
            if cleaned:
                return cleaned
    return None


def _article_number(match: re.Match[str], language: str) -> str:
    number = int(match.group(1))
    branch = match.group(2)
    if language == "eng":
        label = f"Article {number}"
        if branch:
            label += f"-{int(branch)}"
        return label
    label = f"제{number}조"
    if branch:
        label += f"의{int(branch)}"
    return label


def _split_conclusions(
    body: str, language: str
) -> tuple[str, Optional[str]]:
    if not body:
        return body, None
    pattern = _EN_CONCLUSION_RE if language == "eng" else _KO_CONCLUSION_RE
    match = pattern.search(body)
    if not match:
        return body.strip(), None
    before = body[: match.start()].strip()
    after = body[match.start() :].strip()
    return before, after or None


def parse_treaty_content(text: Optional[str], *, language: str = "kor") -> TreatyContent:
    """Parse one language's article text into preamble/articles/conclusions."""
    language = "eng" if language.lower().startswith("en") else "kor"
    normalized = _normalize_content(text or "")
    if not normalized:
        return TreatyContent(preamble=None, articles=[], conclusions=None)

    matches = _article_matches(normalized, language)
    if not matches:
        return TreatyContent(
            preamble=normalized,
            articles=[],
            conclusions=None,
        )

    preamble = normalized[: matches[0].start()].strip() or None
    articles: list[TreatyArticle] = []
    conclusions: Optional[str] = None
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(normalized)
        body = normalized[start:end].strip()
        if index + 1 == len(matches):
            body, conclusions = _split_conclusions(body, language)
        articles.append(
            TreatyArticle(
                num=_article_number(match, language),
                heading=_match_heading(match),
                text=body or None,
            )
        )

    if not articles:
        return TreatyContent(preamble=normalized, articles=[], conclusions=None)

    return TreatyContent(
        preamble=preamble,
        articles=articles,
        conclusions=conclusions,
    )


class TreatyReader:
    """Parse a law.go.kr ``target=trty`` XML response."""

    def __init__(self, *, keep_raw: bool = False) -> None:
        self.keep_raw = keep_raw

    # ------------------------------------------------------------------ meta
    def parse_meta(
        self,
        root: ET.Element,
        *,
        fallback_treaty_id: Optional[str] = None,
    ) -> TreatyMeta:
        meta_element: Optional[ET.Element] = None
        if _strip_ns(root.tag) in _META_TAGS:
            meta_element = root
        else:
            for node in root.iter():
                if _strip_ns(node.tag) in _META_TAGS:
                    meta_element = node
                    break
        if meta_element is None:
            meta_element = root

        values = _flatten_values(meta_element)
        if root is not meta_element:
            for key, value in root.attrib.items():
                tag = _strip_ns(key)
                if value and tag not in values:
                    values[tag] = value.strip()

        treaty_id = _first_value(
            values,
            "조약일련번호",
            "조약ID",
            "조약아이디",
            "일련번호",
            "ID",
            "MST",
            "trtyId",
            "trty_id",
        ) or fallback_treaty_id
        if not treaty_id:
            raise ParseError(
                "조약일련번호 not found in treaty metadata",
                "Pass fallback_treaty_id or check the trty XML response.",
            )

        title_ko = _first_value(
            values,
            "조약명_한글",
            "조약명한글",
            "조약명",
            "한글조약명",
            "조약명국문",
            "국문조약명",
            "국문명",
        )
        title_en = _first_value(
            values,
            "조약명_영문",
            "조약명영문",
            "조약영문명",
            "영문조약명",
            "조약명영어",
            "조약명_영어",
            "영문명",
        )
        return TreatyMeta(
            treaty_id=treaty_id,
            treaty_no=_first_value(values, "조약번호"),
            title_ko=title_ko,
            title_en=title_en,
            treaty_type=_normalize_type(
                _first_value(
                    values,
                    "조약구분",
                    "조약종류",
                    "조약유형",
                    "조약구분명",
                    "조약의종류",
                )
            ),
            effective_date=parse_date(
                _first_value(
                    values,
                    "발효일자",
                    "발효일",
                    "발효년월일",
                    "시행일자",
                    "효력발생일",
                )
            ),
            signed_date=parse_date(
                _first_value(
                    values,
                    "체결일자",
                    "체결일",
                    "체결년월일",
                    "서명일자",
                    "서명일",
                    "조약체결일",
                )
            ),
            gazette_date=parse_date(
                _first_value(
                    values,
                    "공포일자",
                    "공포일",
                    "공포년월일",
                    "공고일자",
                    "관보게재일",
                    "관보게재일자",
                    "게재일자",
                )
            ),
            counterparty=_first_value(
                values,
                "상대국",
                "상대국명",
                "상대국가",
                "상대방국",
                "상대방",
                "체약상대국",
                "체약국",
                "당사국",
            ),
            international_alias=_first_value(
                values,
                "국제조약명",
                "국제약칭",
                "국제조약명칭",
                "국제명",
                "조약약칭",
                "약칭",
                "통칭",
                "별칭",
            ),
        )

    # --------------------------------------------------------------- content
    def parse_korean(self, root: ET.Element) -> TreatyContent:
        text = _extract_content_text(root, _KO_CONTENT_TAGS)
        return parse_treaty_content(text, language="kor")

    def parse_english(self, root: ET.Element) -> Optional[TreatyContent]:
        text = _extract_content_text(root, _EN_CONTENT_TAGS)
        if not text:
            return None
        content = parse_treaty_content(text, language="eng")
        if not content.preamble and not content.articles and not content.conclusions:
            return None
        return content

    # ------------------------------------------------------------------ root
    def parse(
        self,
        data: bytes | str | Path,
        *,
        fallback_treaty_id: Optional[str] = None,
        source_url: Optional[str] = None,
        raw_path: Optional[str] = None,
        raw_sha256: Optional[str] = None,
        fetched_at: Optional[str] = None,
    ) -> TreatyDocument:
        if isinstance(data, Path):
            raw_bytes = data.read_bytes()
        elif isinstance(data, str):
            raw_bytes = data.encode("utf-8")
        else:
            raw_bytes = data
        try:
            root = ET.fromstring(raw_bytes)
        except ET.ParseError as exc:
            raise ParseError(f"treaty XML parse failed: {exc}") from exc

        meta = self.parse_meta(root, fallback_treaty_id=fallback_treaty_id)
        korean = self.parse_korean(root)
        english = self.parse_english(root)
        return TreatyDocument(meta=meta, korean=korean, english=english)


def parse_treaty(
    data: bytes | str | Path,
    *,
    fallback_treaty_id: Optional[str] = None,
    **kwargs: Any,
) -> TreatyDocument:
    return TreatyReader().parse(
        data, fallback_treaty_id=fallback_treaty_id, **kwargs
    )


def parse_treaty_xml(
    data: bytes | str | Path,
    *,
    fallback_treaty_id: Optional[str] = None,
    **kwargs: Any,
) -> TreatyDocument:
    return parse_treaty(data, fallback_treaty_id=fallback_treaty_id, **kwargs)


read_treaty = parse_treaty


def parse_korean_content(text: str) -> TreatyContent:
    return parse_treaty_content(text, language="kor")


def parse_english_content(text: str) -> TreatyContent:
    return parse_treaty_content(text, language="eng")


__all__ = [
    "SCHEMA_VERSION",
    "TreatyArticle",
    "TreatyContent",
    "TreatyDocument",
    "TreatyMeta",
    "TreatyReader",
    "parse_english_content",
    "parse_korean_content",
    "parse_treaty",
    "parse_treaty_content",
    "parse_treaty_xml",
    "read_treaty",
]
