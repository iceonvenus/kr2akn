"""Text and label normalization for Korean legal raw XML.

All helpers are pure and deterministic. They do not depend on the DB layer or
on any locale-specific behavior.
"""

from __future__ import annotations

import re
from typing import Optional

_CIRCLED_DIGITS = {
    "①": 1, "②": 2, "③": 3, "④": 4, "⑤": 5,
    "⑥": 6, "⑦": 7, "⑧": 8, "⑨": 9, "⑩": 10,
    "⑪": 11, "⑫": 12, "⑬": 13, "⑭": 14, "⑮": 15,
    "⑯": 16, "⑰": 17, "⑱": 18, "⑲": 19, "⑳": 20,
}

_KOREAN_MOK = {
    "가": 1, "나": 2, "다": 3, "라": 4, "마": 5, "바": 6, "사": 7,
    "아": 8, "자": 9, "차": 10, "카": 11, "타": 12, "파": 13, "하": 14,
}

_RE_HEADING = re.compile(
    r"^제\s*(\d+)\s*(편|장|절|관|항)(?:\s*의\s*(\d+))?\b\s*(.*)$", re.UNICODE
)
_RE_ARTICLE = re.compile(r"제\s*(\d+)\s*조(?:\s*의\s*(\d+))?", re.UNICODE)
_RE_ARTICLE_TITLE = re.compile(
    r"^\s*제\s*(\d+)\s*조(?:\s*의\s*(\d+))?\s*\(([^)]*)\)\s*", re.UNICODE
)
_RE_LEAD_CIRCLED = re.compile(r"^\s*([①-⑳])\s*", re.UNICODE)
_RE_LEAD_NUMBER = re.compile(r"^\s*(\d+)\s*[\.\)]\s*", re.UNICODE)
_RE_LEAD_POINT = re.compile(r"^\s*(\d+(?:\s*의\s*\d+)?)\s*[\.\)]\s*", re.UNICODE)
_RE_LEAD_MOK = re.compile(r"^\s*([가-하](?:\s*의\s*\d+)?)\s*[\.\)]\s*", re.UNICODE)
_RE_REVISION_NOTE = re.compile(
    r"<개정\s*(\d{4})\s*\.?\s*(\d{1,2})\s*\.?\s*(\d{1,2})\s*\.?\s*>", re.UNICODE
)


def clean_text(value: Optional[str]) -> Optional[str]:
    """Normalize whitespace without dropping line boundaries.

    Raw law XML uses newlines inside article bodies. We keep single newlines
    (they carry paragraph-like structure in some sources) but collapse runs of
    spaces/tabs and 3+ newlines.
    """
    if value is None:
        return None
    text = value.replace("\u00a0", " ").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = text.strip()
    return text or None


def parse_date(value: Optional[str]) -> Optional[str]:
    """Convert YYYYMMDD, YYYY.MM.DD, or YYYY.M.D to ISO date."""
    if not value:
        return None
    text = value.strip()
    parts = [part for part in re.split(r"[^0-9]+", text) if part]
    if len(parts) == 1 and len(parts[0]) == 8:
        year, month, day = parts[0][:4], parts[0][4:6], parts[0][6:8]
    elif len(parts) == 3:
        year, month, day = parts
        if len(year) != 4:
            return None
        month = month.zfill(2)
        day = day.zfill(2)
    else:
        return None
    return f"{year}-{month}-{day}"


def parse_int(value: Optional[str]) -> Optional[int]:
    if not value:
        return None
    match = re.search(r"\d+", value)
    return int(match.group(0)) if match else None


def parse_circled(value: Optional[str]) -> Optional[int]:
    if not value:
        return None
    for char in value.strip():
        if char in _CIRCLED_DIGITS:
            return _CIRCLED_DIGITS[char]
    return None


def parse_mok(value: Optional[str]) -> Optional[int]:
    if not value:
        return None
    for char in value.strip():
        if char in _KOREAN_MOK:
            return _KOREAN_MOK[char]
    return None


def parse_heading_line(line: str) -> Optional[tuple[str, int, int, str, str]]:
    """Parse a heading line into (kind, number, branch, num_text, title)."""
    text = (clean_text(line) or "").split("\n", 1)[0].strip()
    if not text:
        return None
    match = _RE_HEADING.match(text)
    if not match:
        return None
    number = int(match.group(1))
    kind = match.group(2)
    branch = int(match.group(3) or 0)
    title = (match.group(4) or "").strip()
    title = re.sub(r"\s*(<[^>]*>|\[[^\]]*\]|〔[^〕]*〕)\s*$", "", title).strip()
    num_text = f"제{number}{kind}" + (f"의{branch}" if branch else "")
    return kind, number, branch, num_text, title


def extract_heading_lines(text: Optional[str]) -> list[tuple[str, int, int, str, str]]:
    if not text:
        return []
    out: list[tuple[str, int, int, str, str]] = []
    for line in (clean_text(text) or "").split("\n"):
        parsed = parse_heading_line(line)
        if parsed is not None:
            out.append(parsed)
    return out


def parse_article_label(text: Optional[str]) -> Optional[tuple[int, int]]:
    """Return (article_no, branch_no) for '제4조의2' style labels."""
    if not text:
        return None
    match = _RE_ARTICLE.search(re.sub(r"\s+", "", text))
    if not match:
        return None
    return int(match.group(1)), int(match.group(2) or 0)


def extract_article_title(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    match = _RE_ARTICLE_TITLE.match(text)
    if not match:
        return None
    title = (match.group(3) or "").strip()
    return title or None


def strip_article_lead(text: Optional[str]) -> Optional[str]:
    """Remove a leading '제N조(제목)' from an article body."""
    if not text:
        return None
    stripped = _RE_ARTICLE_TITLE.sub("", text, count=1)
    return clean_text(stripped)


def strip_leading_marker(text: Optional[str], level: str, label: Optional[str]) -> Optional[str]:
    """Remove the leading ①/1./1의2./가. marker when it matches the label."""
    if not text:
        return None
    body = text
    if level == "PARAGRAPH":
        match = _RE_LEAD_CIRCLED.match(body)
        if match:
            number = _CIRCLED_DIGITS.get(match.group(1))
            if label is None or str(number) == str(label):
                return clean_text(body[match.end():])
        match = _RE_LEAD_NUMBER.match(body)
        if match and (label is None or match.group(1) == str(label)):
            return clean_text(body[match.end():])
    elif level == "POINT":
        match = _RE_LEAD_POINT.match(body)
        if match:
            raw = re.sub(r"\s+", "", match.group(1))
            normalized = raw.replace("의", "-")
            if label is None or normalized == str(label):
                return clean_text(body[match.end():])
    elif level == "INDENT":
        match = _RE_LEAD_MOK.match(body)
        if match:
            raw = re.sub(r"\s+", "", match.group(1))
            normalized = raw.replace("의", "-")
            if label is None or normalized == str(label):
                return clean_text(body[match.end():])
        match = _RE_LEAD_NUMBER.match(body)
        if match and (label is None or match.group(1) == str(label)):
            return clean_text(body[match.end():])
    return clean_text(body)


def _parse_label_int(label: Optional[str]) -> Optional[int]:
    if label is None:
        return None
    return parse_int(label) or parse_mok(label)


def split_revision_notes(text: Optional[str]) -> tuple[Optional[str], list[str]]:
    """Split trailing '<개정 2009.2.6>' notes from an article body."""
    if not text:
        return text, []
    notes = [m.group(0).strip() for m in _RE_REVISION_NOTE.finditer(text)]
    if not notes:
        return clean_text(text), []
    first = _RE_REVISION_NOTE.search(text)
    assert first is not None
    return clean_text(text[: first.start()]), notes


def ascii_label(value: Optional[str]) -> str:
    """Deterministic ASCII-ish label for eId fragments.

    Korean 목 labels are transliterated to keep eIds stable and URL-safe.
    Unknown characters are replaced by their Unicode code point in hex.
    """
    if not value:
        return "x"
    translit = {
        "가": "ga", "나": "na", "다": "da", "라": "ra", "마": "ma",
        "바": "ba", "사": "sa", "아": "a", "자": "ja", "차": "cha",
        "카": "ka", "타": "ta", "파": "pa", "하": "ha",
    }
    text = value.strip()
    if text in translit:
        return translit[text]
    out: list[str] = []
    for char in text:
        if char.isascii() and char.isalnum():
            out.append(char.lower())
        elif char in {"-", "_"}:
            out.append(char)
        elif char in translit:
            out.append(translit[char])
        elif char in _CIRCLED_DIGITS:
            out.append(str(_CIRCLED_DIGITS[char]))
        else:
            out.append(f"u{ord(char):04x}")
    result = "".join(out)
    return result or "x"
