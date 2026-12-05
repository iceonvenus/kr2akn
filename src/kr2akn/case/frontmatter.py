"""YAML frontmatter handling for the precedent-kr Markdown reader.

The precedent-kr frontmatter is deliberately flat: ``키: 값`` lines, with an
empty list written as ``[]`` and every date as a quoted or plain ``YYYY-MM-DD``
string. The project does not depend on PyYAML, and a flat parser keeps the
reader free of a new dependency while staying predictable on malformed input.

Two details matter for correctness:

* ``출처: https://www.law.go.kr/...`` contains ``:`` — only the *first*
  colon is a key/value separator.
* Korean case names contain parentheses, commas and ``·`` — nothing is
  unquoted or split on those.
"""

from __future__ import annotations

from typing import Optional

_QUOTES = ('"', "'")


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in _QUOTES:
        return value[1:-1]
    return value


def parse_frontmatter_block(block: str) -> dict[str, str]:
    """Parse flat ``key: value`` lines.

    Returns ``key -> raw string``. Empty values (``[]``, ``""``, ``null``,
    ``~``) map to ``""`` so callers can treat them as absent. Nested mappings
    and block scalars are not part of the precedent-kr format and are ignored
    rather than guessed at.
    """
    data: dict[str, str] = {}
    for raw_line in block.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        if raw_line[:1] in (" ", "\t", "-"):
            # Indented continuation or list item: not part of the flat format.
            continue
        if ":" not in raw_line:
            continue
        key, value = raw_line.split(":", 1)
        key = key.strip()
        if not key:
            continue
        value = _unquote(value)
        if value in ("", "[]", "{}", "null", "~"):
            value = ""
        data[key] = value
    return data


def split_markdown(text: str) -> tuple[dict[str, str], str]:
    """Split ``---\\n<frontmatter>\\n---\\n<body>`` into ``(fields, body)``.

    Files without a leading ``---`` line are returned with empty fields and
    the whole text as body. A UTF-8 BOM is tolerated.
    """
    text = text.lstrip("\ufeff")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.startswith("---\n"):
        if text.rstrip() == "---":
            return {}, ""
        return {}, text
    end = text.find("\n---", 4)
    if end == -1:
        return {}, text
    block = text[4:end]
    body = text[end + 4:]
    if body.startswith("\n"):
        body = body[1:]
    return parse_frontmatter_block(block), body


def first(value: Optional[str]) -> Optional[str]:
    """Return a stripped value, or ``None`` when it is blank."""
    if value is None:
        return None
    value = value.strip()
    return value or None
