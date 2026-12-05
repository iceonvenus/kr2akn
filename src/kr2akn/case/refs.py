"""Parse 참조조문 / 참조판례 strings into structured case references."""

from __future__ import annotations

import re
import urllib.parse
from typing import Optional

from kr2akn.model import CaseRef
from kr2akn.normalize import parse_date

_GROUP_RE = re.compile(r"\s*/\s*")
_LEAD_GROUP_RE = re.compile(r"^\[\d+\]\s*")
_ARTICLE_RE = re.compile(r"^(?P<law>.*?)\s*(?P<chain>제\s*\d+\s*조.*)$")
# List markers are not law names.  The source Markdown puts ``가.``/``나.``
# (and sometimes ``①``/``1)``) between references; without this they leak
# into ``lawName`` as ``"나."``.
_MARKER_RE = re.compile(r"^(?:[가-힣]\.|[①-⑳]|\d+[.)])\s*")
_PAREN_RE = re.compile(r"\([^)]*\)?")
_BRACKET_RE = re.compile(r"\[[^\]]*\]?")
_ARTICLE_ANY_RE = re.compile(r"제\s*\d+\s*조(?:\s*의\s*\d+)?")
_PARAGRAPH_ONLY_RE = re.compile(r"^제\s*\d+\s*항")
# Relative law tokens inherit the last absolute law name.  ``같은법시행령``
# is the parent act's enforcement decree, not a law literally named that.
_RELATIVE_LAWS = {"같은법", "같은 법", "동법", "이법", "이 법"}
_RELATIVE_DERIVED = {
    "같은법시행령": "시행령",
    "같은 법 시행령": "시행령",
    "동법시행령": "시행령",
    "같은법시행규칙": "시행규칙",
    "같은 법 시행규칙": "시행규칙",
    "동법시행규칙": "시행규칙",
}


def _clean_law_name(law: str) -> str:
    """Strip list markers / amendment notes from a law token.

    ``구 회사정리법(2005. 3. 31. 법률 제7428호 …)`` → ``회사정리법``.
    The parenthetical is a version note, not part of the act title.
    """
    value = _MARKER_RE.sub("", law.strip())
    value = _PAREN_RE.sub(" ", value)
    value = _BRACKET_RE.sub(" ", value)
    value = re.sub(r"\s+", " ", value).strip(" .,;·")
    if value.startswith("구 "):
        value = value[2:].strip()
    return value
_CASE_RE = re.compile(
    r"(?P<court>대법원|헌법재판소|[가-힣]+법원|[가-힣]+지법|[가-힣]+고법)\s*"
    r"(?:(?P<date>\d{4}\.\s*\d{1,2}\.\s*\d{1,2}\.?)\s*)?"
    r"(?:선고\s*)?"
    r"(?P<case_no>\d{2,4}[가-힣]{1,4}\d+)"
    r"\s*(?P<kind>판결|결정|명령)?"
)
_CASE_PARTS_RE = re.compile(r"^(?P<year>\d{2,4})(?P<code>[가-힣]{1,4})(?P<serial>\d+)$")
_SERIAL_CONT_RE = re.compile(r"\s*,\s*(?P<serial>\d+)")


def _clean_ref_text(text: str | None) -> str:
    if not text:
        return ""
    value = text.replace("<br/>", "\n").replace("<br>", "\n").replace("</br>", "\n")
    value = re.sub(r"<[^>]+>", " ", value)
    value = value.replace("&nbsp;", " ").replace("\u3000", " ")
    return value.strip()


def _law_urn(law_name: str) -> str:
    return f"urn:kr:law-name:{urllib.parse.quote(law_name.strip(), safe='')}"


def _case_urn(case_no: str) -> str:
    return f"urn:kr:case:{urllib.parse.quote(case_no.strip(), safe='')}"


def _unresolved(raw: str) -> str:
    return f"urn:kr:unresolved:{urllib.parse.quote(raw.strip(), safe='')}"


def parse_article_refs(text: Optional[str]) -> list[CaseRef]:
    text = _clean_ref_text(text)
    if not text:
        return []
    # The source puts hard line breaks inside a single reference
    # (``나. \n 제347조``).  Collapsing whitespace here keeps ``_ARTICLE_RE``
    # (which does not match newlines) working.
    text = re.sub(r"\s+", " ", text).strip()
    refs: list[CaseRef] = []
    current_law: Optional[str] = None
    current_article: Optional[str] = None
    for group in _GROUP_RE.split(text):
        group = _LEAD_GROUP_RE.sub("", group.strip())
        if not group:
            continue
        for token in (part.strip() for part in group.split(",")):
            token = _MARKER_RE.sub("", token).strip(" .,;")
            if not token:
                continue
            match = _ARTICLE_RE.match(token)
            if match:
                law = _clean_law_name(match.group("law"))
                chain = match.group("chain").strip()
            else:
                law = ""
                chain = token
            # Amendment notes may trail the article (``제3조(현행)``).
            chain = _PAREN_RE.sub(" ", chain).strip(" .,;")
            # Relative references (``같은 법 제3조``) inherit the last
            # absolute law.  ``같은법시행령`` becomes ``<parent> 시행령``.
            relative = _clean_law_name(law) if law else ""
            if relative in _RELATIVE_LAWS:
                resolved_law = current_law
            elif relative in _RELATIVE_DERIVED:
                suffix = _RELATIVE_DERIVED[relative]
                resolved_law = f"{current_law} {suffix}" if current_law else None
            elif law:
                current_law = law
                resolved_law = law
            else:
                resolved_law = current_law
            # Only article-bearing tokens become references.  A bare
            # ``제2항`` continues the previous article; annotation scraps
            # such as ``실효)`` are dropped instead of becoming fake laws.
            article = _ARTICLE_ANY_RE.search(chain)
            if article:
                current_article = article.group(0)
            elif _PARAGRAPH_ONLY_RE.match(chain) and current_article:
                chain = f"{current_article} {chain}"
            else:
                continue
            href = _law_urn(resolved_law) if resolved_law else _unresolved(token)
            refs.append(CaseRef(
                kind="article",
                raw=token,
                href=href,
                law_name=resolved_law,
                article_chain=chain,
            ))
    return refs


def _add_case_ref(
    refs: list[CaseRef],
    *,
    case_no: str,
    court: str | None,
    decision_date: str | None,
    decision_kind: str | None,
    raw: str,
) -> None:
    refs.append(CaseRef(
        kind="case",
        raw=raw.strip(),
        href=_case_urn(case_no),
        case_no=case_no,
        court=court,
        decision_date=decision_date,
        decision_kind=decision_kind,
    ))


def parse_case_refs(text: Optional[str]) -> list[CaseRef]:
    text = _clean_ref_text(text)
    if not text:
        return []
    refs: list[CaseRef] = []
    for match in _CASE_RE.finditer(text):
        case_no = match.group("case_no")
        court = match.group("court")
        decision_kind = match.group("kind")
        decision_date = parse_date(match.group("date"))
        _add_case_ref(
            refs,
            case_no=case_no,
            court=court,
            decision_date=decision_date,
            decision_kind=decision_kind,
            raw=match.group(0),
        )

        # Korean citations often abbreviate repeated serial numbers:
        #   "65다1311, 1312"  -> 65다1311 + 65다1312
        #   "2002다40098, 40104"
        parts = _CASE_PARTS_RE.match(case_no)
        if parts is None:
            continue
        position = match.end()
        while True:
            continuation = _SERIAL_CONT_RE.match(text, position)
            if continuation is None:
                break
            expanded = (
                f"{parts.group('year')}{parts.group('code')}"
                f"{continuation.group('serial')}"
            )
            _add_case_ref(
                refs,
                case_no=expanded,
                court=court,
                decision_date=decision_date,
                decision_kind=decision_kind,
                raw=f"{expanded} {decision_kind or ''}".strip(),
            )
            position = continuation.end()
    if not refs:
        refs.append(CaseRef(kind="case", raw=text.strip(), href=_unresolved(text)))
    return refs


def parse_refs(
    ref_articles: Optional[str],
    ref_cases: Optional[str],
    target_articles: Optional[str] = None,
) -> list[CaseRef]:
    refs = parse_article_refs(ref_articles)
    if target_articles:
        refs.extend(parse_article_refs(target_articles))
    refs.extend(parse_case_refs(ref_cases))
    return refs
