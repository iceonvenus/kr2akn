"""Regex patterns for Korean legal citations.

The tokenizer is deliberately conservative: it only recognises article-chain
citations (제N조[의M][제N항][제N호][가목]) and explicit case-number citations.
Bare 제N항/제N호 references without an article are left as text.
"""

from __future__ import annotations

import re

CHAIN_TEXT = (
    r"제\s*\d+\s*조"
    r"(?:\s*의\s*\d+)?"
    r"(?:\s*제\s*\d+\s*항)?"
    r"(?:\s*제\s*\d+\s*호)?"
    r"(?:\s*[가-하]\s*목)?"
)

LAW_QUOTED_RE = re.compile(
    rf"「(?P<law>[^」]+)」(?:\s*(?P<chain>{CHAIN_TEXT}))?",
    re.UNICODE,
)

# Korean particles may follow "이 법" / "이 부칙". The particle is consumed so
# the optional article chain can still be recognised, but it is not part of the
# law name.
_PARTICLE = (
    r"(?:에서|으로|부터|까지|에는|에게|으로서|으로써"
    r"|은|는|이|가|을|를|의|에|과|와|도|만)"
)

SAME_LAW_RE = re.compile(
    rf"(?P<same>같은\s*법|동법|이\s*법)"
    rf"(?={_PARTICLE}|[^가-힣])"
    rf"{_PARTICLE}?"
    rf"(?:\s*(?P<chain>{CHAIN_TEXT}))?",
    re.UNICODE,
)

# 부칙 안에서는 "이 부칙 제N조"가 같은 부칙의 조문을 가리킨다. A bare
# 제N조 in a 부칙 or 개정문 is usually an amendment-scoped reference, not a
# citation of the consolidated main law.
SAME_BYLAW_RE = re.compile(
    rf"(?P<same>이\s*부칙|같은\s*부칙|동\s*부칙)"
    rf"(?={_PARTICLE}|[^가-힣])"
    rf"{_PARTICLE}?"
    rf"(?:\s*(?P<chain>{CHAIN_TEXT}))?",
    re.UNICODE,
)

CASE_RE = re.compile(
    r"(?P<court>대법원|헌법재판소|[가-힣]+법원)\s*"
    r"(?:(?P<date>\d{4}\.\s*\d{1,2}\.\s*\d{1,2}\.?)\s*)?"
    r"(?:선고\s*)?"
    r"(?P<case_no>\d{2,4}[가-힣]{1,4}\d+)"
    r"\s*(?P<kind>판결|결정|명령)?",
    re.UNICODE,
)

BARE_RE = re.compile(rf"(?P<chain>{CHAIN_TEXT})", re.UNICODE)

CHAIN_RE = re.compile(
    r"제\s*(?P<jo>\d+)\s*조"
    r"(?:\s*의\s*(?P<branch>\d+))?"
    r"(?:\s*제\s*(?P<hang>\d+)\s*항)?"
    r"(?:\s*제\s*(?P<ho>\d+)\s*호)?"
    r"(?:\s*(?P<mok>[가-하])\s*목)?",
    re.UNICODE,
)
