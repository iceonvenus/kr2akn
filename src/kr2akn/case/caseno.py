"""Case-number header: 64-bit packed v3 layout.

Layout (v3):

    [63:40] serial/doc_id  24b
    [39:33] court_id        7b
    [32:26] year-1947       7b
    [25:14] N (sentences)  12b
    [13: 2] M (references) 12b
    [ 1: 0] reserved        2b

This supersedes an earlier 43-bit draft layout (court 7 / year 7 /
case_code 9 / serial 20 / N 12 / M 9), where ``serial_no`` overflowed 20 bits on
real court serials up to 5,490,134 (e.g. 2023가단5490134) and fields sat at
incompatible offsets. In v3, ``case_code`` is not packed in the header; the
canonical case number is carried as the document identifier.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from kr2akn.case.registry import CaseCodeRegistry, CourtRegistry, code_data, court_data
from kr2akn.errors import ParseError
from kr2akn.model import CaseDocument

MAX_SERIAL = (1 << 24) - 1  # 16,777,215 — measured max is 5,490,134
MAX_N = (1 << 12) - 1  # 4,095
MAX_M = (1 << 12) - 1  # 4,095

# A source `사건번호` often lists several joined cases: `93므621(본소),638(반소)`,
# `80스10, 11, 12, ...`, `2011고합165-1(분리)`. The header packs the *first*
# number; the full string is preserved as `caseNo`. Parenthetical annotations
# (`(본소)`, `(병합)`, `(분리)`, `(반심)`) and orphan footnote markers (`주1)`)
# are not part of any number and must not be folded into the serial.
_ANNOTATION_RE = re.compile(r"\([^()]*\)")
_ORPHAN_NOTE_RE = re.compile(r"주\s*\d+\s*\)")
_CASE_NO_RE = re.compile(r"(\d{2,4})([가-힣]{1,6})(\d+)")
# Tribunals (중앙해양안전심판원) number decisions `중해심제2008-26호`: a code,
# a CE year, and a serial joined by a hyphen rather than by digit adjacency.
_TRIBUNAL_NO_RE = re.compile(r"([가-힣]{1,6}?)\s*제\s*(\d{4})\s*[-–]\s*(\d+)\s*호?\s*$")


def _first_case_token(text: str) -> str:
    """Return the leading `YYYY가123` token of a (possibly multi-case) string."""
    value = text or ""
    previous = None
    while previous != value:  # unwrap nested "(병합)(분리)"
        previous = value
        value = _ANNOTATION_RE.sub("", value)
    return _ORPHAN_NOTE_RE.sub("", value)

# Tokens that must not be mistaken for sentence boundaries. Dates such as
# "2023. 5. 18." and decimal numbers are protected before punctuation counting.
_PROTECTED_PATTERNS = (
    re.compile(r"\d{4}\s*\.\s*\d{1,2}\s*\.\s*\d{1,2}\s*\.?"),
    re.compile(r"\d+(?:\.\d+)+"),
    # Common Latin abbreviations and ellipses. They are not sentence ends in
    # Korean legal prose, but the generic punctuation rule would treat them as
    # one.
    re.compile(
        r"(?i)(?<![A-Za-z])"
        r"(?:No|pp|cf|e\.g|i\.e|U\.S|Mr|Mrs|Ms|Dr|Inc|Ltd|Co|v)\."
    ),
    re.compile(r"…+|\.{2,}"),
)
_LIST_MARKER_RE = re.compile(
    r"(?m)^[ \t]*(?:\d+|[가-하]|[①-⑳])[.)][ \t]+"
)
_PROTECT_OPEN = "\ue000"
_PROTECT_CLOSE = "\ue001"

_QUOTE_PAIRS = {
    "“": "”",
    "‘": "’",
    "「": "」",
    "『": "』",
    "〈": "〉",
    "《": "》",
}
_QUOTE_CLOSERS = set(_QUOTE_PAIRS.values())


def _sentence_ends(value: str):
    """Yield end offsets for terminal punctuation outside quotation marks.

    Korean judgments quote statutes and lower-court reasoning at length. A
    period inside ``“...”`` or ``"..."`` is not a sentence boundary for the
    surrounding text. The scanner tracks curly/corner quote depth and straight
    double-quote toggles so quoted material stays in one chunk.
    """
    depth = 0
    straight_double = False
    index = 0
    while index < len(value):
        char = value[index]
        if char in _QUOTE_PAIRS:
            depth += 1
        elif char in _QUOTE_CLOSERS:
            depth = max(0, depth - 1)
        elif char == '"':
            straight_double = not straight_double
        elif char in ".!?" and depth == 0 and not straight_double:
            end = index + 1
            while end < len(value) and value[end] in ".!?":
                end += 1
            if end == len(value) or value[end].isspace():
                yield end
            index = end
            continue
        index += 1


@dataclass(frozen=True)
class CaseNumber:
    year: int
    code: str
    serial: int
    raw: str
    # True when the case-number year was unusable (for example the reporter
    # citation `4248민상1340`, whose "year" is a volume/page reference) and the
    # header fell back to the judgment year supplied by the caller.
    year_fallback: bool = False


def normalize_year(value: str) -> int:
    """Normalise the year field of a case number.

    Three forms occur in the corpus:
      * 4-digit CE (`2023다12345`)
      * 2-digit CE, restored as 19xx/20xx
      * 4-digit Dangi (檀紀, 4200..4330) -> CE = Dangi - 2333
        e.g. `4284민상13` = 1951, `4294행상53` = 1961. Measured: 1,460 such
        case numbers in precedent-kr (the README documents only 17 *dated*
        precedents; case-number years are far more common).
    """
    n = int(value)
    if len(value) == 4:
        if 4200 <= n <= 4330:
            return n - 2333
        return n
    if 47 <= n <= 99:
        return 1900 + n
    return 2000 + n


def parse_case_no(text: str, *, fallback_year: int | None = None) -> CaseNumber:
    value = _first_case_token(text)
    match = _CASE_NO_RE.search(value)
    code = None
    if match:
        year_raw, code, serial_raw = match.group(1), match.group(2), match.group(3)
    else:
        tribunal = _TRIBUNAL_NO_RE.search(value)
        if not tribunal or "심" not in tribunal.group(1):
            raise ParseError(
                f"cannot parse case number: {text!r}",
                "Expected a form such as 2025다217842 or 2022헌마1312.",
            )
        year_raw, code, serial_raw = tribunal.group(2), tribunal.group(1), tribunal.group(3)
    year = normalize_year(year_raw)
    serial = int(serial_raw)
    year_fallback = False
    if not (1947 <= year <= 2074):
        if fallback_year is not None and 1947 <= fallback_year <= 2074:
            year = fallback_year
            year_fallback = True
        else:
            raise ParseError(f"case year out of range: {year}")
    if not (1 <= serial <= MAX_SERIAL):
        raise ParseError(f"case serial out of range: {serial}")
    return CaseNumber(
        year=year,
        code=code,
        serial=serial,
        raw=text,
        year_fallback=year_fallback,
    )


def pack_header(
    *,
    court_id: int,
    year: int,
    code_id: int | None = None,
    serial: int,
    sentence_count: int = 0,
    reference_count: int = 0,
) -> int:
    """Pack one 64-bit case header in the v3 layout.

    ``code_id`` is accepted for backward compatibility but is NOT packed: the
    canonical case number carries ``case_code`` instead of the packed header.
    """
    if not (0 <= court_id <= 127):
        raise ParseError(f"court_id out of range: {court_id}")
    if not (1947 <= year <= 2074):
        raise ParseError(f"year out of range: {year}")
    if not (1 <= serial <= MAX_SERIAL):
        raise ParseError(f"serial out of range: {serial}")
    if not (0 <= sentence_count <= MAX_N):
        raise ParseError(f"sentence_count out of range: {sentence_count}")
    if not (0 <= reference_count <= MAX_M):
        raise ParseError(f"reference_count out of range: {reference_count}")
    year_field = year - 1947
    if not (0 <= year_field <= 127):
        raise ParseError(f"case year {year} < 1947 or > 2074")
    return (
        (serial << 40)
        | (court_id << 33)
        | (year_field << 26)
        | (sentence_count << 14)
        | (reference_count << 2)
    )


def unpack_header(header: int) -> dict[str, int]:
    """Decode a 64-bit case header (v3 layout).

    ``case_id`` is the identity tuple ``header >> 26`` (serial + court + year),
    replacing the old ``case_id43``.
    """
    return {
        "serial_no": (header >> 40) & 0xFFFFFF,
        "court_id": (header >> 33) & 0x7F,
        "year": ((header >> 26) & 0x7F) + 1947,
        "sentence_count": (header >> 14) & 0xFFF,
        "reference_count": (header >> 2) & 0xFFF,
        "reserved": header & 0x3,
        "case_id": header >> 26,
    }


def split_sentences(text: str | None) -> list[str]:
    """Deterministically split Korean legal prose into sentence-like chunks.

    This is intentionally rule based, not a linguistic parser. It protects
    dates and decimals, removes line-leading list markers (``1.``, ``가.``,
    ``①``), and then splits on terminal punctuation followed by whitespace or
    the end of the text. It fixes the two common false positives in raw
    judgments: citation dates and numbered paragraph markers.
    """
    if not text:
        return []
    value = (
        text.replace("<br/>", "\n")
        .replace("<br>", "\n")
        .replace("</br>", "\n")
        .replace("\u3000", " ")
        .replace("&nbsp;", " ")
    )
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"[ \t\f\v]+", " ", value).strip()
    if not value:
        return []

    value = _LIST_MARKER_RE.sub("", value)
    placeholders: list[str] = []

    def protect(match: re.Match[str]) -> str:
        placeholders.append(match.group(0))
        return f"{_PROTECT_OPEN}{len(placeholders) - 1}{_PROTECT_CLOSE}"

    for pattern in _PROTECTED_PATTERNS:
        value = pattern.sub(protect, value)

    chunks: list[str] = []
    start = 0
    for end in _sentence_ends(value):
        chunk = value[start:end].strip()
        if chunk:
            chunks.append(chunk)
        start = end
    tail = value[start:].strip()
    if tail:
        chunks.append(tail)

    def restore(chunk: str) -> str:
        for index, token in enumerate(placeholders):
            chunk = chunk.replace(f"{_PROTECT_OPEN}{index}{_PROTECT_CLOSE}", token)
        return chunk.strip()

    return [restored for chunk in chunks if (restored := restore(chunk))]


def sentence_count(text: str | None) -> int:
    """Uncapped sentence count used for overflow provenance."""
    return len(split_sentences(text))


def count_sentences(text: str | None) -> int:
    """Sentence count capped to the 12-bit header field."""
    return min(sentence_count(text), MAX_N)


def _case_sentence_count(case: CaseDocument) -> int:
    if case.sections:
        return sum(sentence_count(section.text) for section in case.sections)
    return sentence_count(case.full_text)


def build_document_identity(case_header: dict, case: CaseDocument) -> str:
    """Return the FRBR ``caseId`` for the document, with an optional suffix.

    ``caseId`` is the packed identity ``serial|court|year``. The published
    corpus contains genuinely distinct files that share a case number and
    therefore a packed identity (for example ``93므621(본소), 638(반소)``
    appears twice with different ``판례일련번호``). A caller that detects that
    collision sets ``CaseMeta.extra["identitySuffix"]`` to a stable token
    (derived from the source serial) and this helper appends it, so two
    documents never claim the same FRBR Work URI::

        /akn/kr/judgment/42417199123        (unique)
        /akn/kr/judgment/42417199123-s145683 (duplicate resolved by serial)

    The packed 64-bit ``blockHeader64`` is never altered; the suffix only
    qualifies the document identity used in FRBR URIs and ``kr:caseId``.
    """
    base = str(case_header.get("caseId") or case_header.get("caseId43") or "0")
    suffix = (case.meta.extra or {}).get("identitySuffix") or ""
    if suffix and base != "0" and "caseId" in case_header:
        return f"{base}-{suffix}"
    return base


def build_case_header(case: CaseDocument, *, strict: bool = False) -> dict:
    fallback_year = None
    if case.meta.decision_date:
        match = re.match(r"(\d{4})", str(case.meta.decision_date))
        if match:
            fallback_year = int(match.group(1))
    number = parse_case_no(case.meta.case_no, fallback_year=fallback_year)
    courts = CourtRegistry()
    codes = CaseCodeRegistry()
    court = courts.resolve(case.meta.court, strict=strict)
    code = codes.resolve(number.code, strict=strict)
    court_id = int(court["id"]) if court else 127
    code_id = int(code["id"]) if code else 511
    sentence_total = _case_sentence_count(case)
    reference_total = len(case.refs)
    sentence_count_capped = min(sentence_total, MAX_N)
    reference_count = min(reference_total, MAX_M)
    court_frozen = bool(court_data().get("frozen"))
    code_frozen = bool(code_data().get("frozen"))
    header = pack_header(
        court_id=court_id,
        year=number.year,
        code_id=code_id,
        serial=number.serial,
        sentence_count=sentence_count_capped,
        reference_count=reference_count,
    )
    sentence_blocks = max(1, (sentence_total + MAX_N - 1) // MAX_N)
    header_data = {
        "caseNo": number.raw,
        "court": case.meta.court,
        "courtId": court_id,
        "tier": int(court["tier"]) if court else None,
        "year": number.year,
        "caseYearFallback": "decision_date" if number.year_fallback else None,
        "caseCode": code_id,
        "caseCodeRaw": number.code,
        "serialNo": number.serial,
        # Decimal strings keep the 64-bit value lossless in JavaScript/JSON.
        # `caseId` is the v3 identity tuple `header >> 26`
        # (serial 24b | court 7b | year-1947 7b). `caseCode` is not packed in
        # the header, so it is excluded from the identity on purpose.
        "caseId": str(header >> 26),
        "caseIdHex": hex(header >> 26),
        "blockHeader64": str(header),
        "blockHeader64Hex": hex(header),
        "sentenceCount": sentence_count_capped,
        "sentenceCountTotal": sentence_total,
        "sentenceOverflow": sentence_total > MAX_N,
        "sentenceBlockCount": sentence_blocks,
        "referenceCount": reference_count,
        "referenceCountTotal": reference_total,
        "referenceOverflow": reference_total > MAX_M,
        "registryVersion": f"{court_data()['version']}+{code_data()['version']}",
        "courtRegistryFrozen": court_frozen,
        "codeRegistryFrozen": code_frozen,
        "registryFrozen": court_frozen and code_frozen,
        "unknownCourt": court is None,
        "unknownCode": code is None,
    }
    return {key: value for key, value in header_data.items() if value is not None}
