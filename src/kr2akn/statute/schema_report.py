"""Schema inspection reports for raw statute XML.

The report is intentionally verbose: it is the evidence used to lock the
intermediate schema before AKN emission.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import Counter
from typing import Any, Iterable

from kr2akn.model import RawLaw
from kr2akn.statute.reader import element_text, strip_ns

_KEY_TAGS = (
    "조문단위", "조문번호", "조문여부", "조문제목", "조문내용",
    "조문참고자료", "조문변경여부", "조문이동이전", "조문이동이후",
    "조문시행일자", "조문제개정유형",
    "항", "항번호", "항내용", "호", "호번호", "호내용", "목", "목번호", "목내용",
    "부칙단위", "부칙내용", "별표단위", "별표구분", "별표번호", "별표가지번호",
    "별표제목", "별표내용",
)

_VALUE_TAGS = (
    "조문여부", "조문변경여부", "조문제개정유형", "법종구분", "제개정구분",
    "언어", "공포법령여부", "별표구분",
)

_LABEL_TAGS = ("항번호", "호번호", "목번호")
_KOREAN_MOK_CHARS = set("가나다라마바사아자차카타파하")


def _walk_paths(root: ET.Element) -> tuple[Counter[str], Counter[str], Counter[str]]:
    tag_counts: Counter[str] = Counter()
    attr_counts: Counter[str] = Counter()
    path_counts: Counter[str] = Counter()

    def visit(element: ET.Element, path: list[str]) -> None:
        tag = strip_ns(element.tag)
        tag_counts[tag] += 1
        current = path + [tag]
        path_counts["/".join(current)] += 1
        for attr in element.attrib:
            attr_counts[f"{tag}@{strip_ns(attr)}"] += 1
        for child in list(element):
            visit(child, current)

    visit(root, [])
    return tag_counts, attr_counts, path_counts


def _field_presence(root: ET.Element) -> dict[str, dict[str, int]]:
    presence: dict[str, dict[str, int]] = {}
    for tag in _KEY_TAGS:
        nodes = [node for node in root.iter() if strip_ns(node.tag) == tag]
        if not nodes:
            continue
        entry: dict[str, int] = {"total": len(nodes)}
        # Direct children of the tag (field presence for container tags).
        child_names: set[str] = set()
        for node in nodes:
            for child in list(node):
                child_names.add(strip_ns(child.tag))
        for child_name in sorted(child_names):
            count = 0
            for node in nodes:
                for child in list(node):
                    if strip_ns(child.tag) == child_name and (clean := element_text(child).strip()):
                        if clean:
                            count += 1
                            break
            entry[child_name] = count
        # Non-empty text for leaf tags.
        if not child_names:
            entry["nonempty"] = sum(1 for node in nodes if element_text(node).strip())
        presence[tag] = entry
    return presence


def _value_counts(root: ET.Element) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for tag in _VALUE_TAGS:
        counter: Counter[str] = Counter()
        for node in root.iter():
            if strip_ns(node.tag) != tag:
                continue
            value = element_text(node).strip()
            if value:
                counter[value] += 1
        if counter:
            out[tag] = dict(sorted(counter.items(), key=lambda item: (-item[1], item[0]))[:20])
    return out


def _label_patterns(root: ET.Element) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for tag in _LABEL_TAGS:
        counter: Counter[str] = Counter()
        for node in root.iter():
            if strip_ns(node.tag) != tag:
                continue
            value = element_text(node).strip()
            if not value:
                counter["empty"] += 1
            elif any(char in "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳" for char in value):
                counter["circled"] += 1
            elif any(char in _KOREAN_MOK_CHARS for char in value):
                counter["korean"] += 1
            elif "의" in value and any(char.isdigit() for char in value):
                counter["numeric_branch"] += 1
            elif any(char.isdigit() for char in value):
                counter["numeric"] += 1
            else:
                counter["other"] += 1
        if counter:
            out[tag] = dict(sorted(counter.items()))
    return out


def _sample(values: Iterable[str], limit: int = 5) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = value.strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text[:400])
        if len(out) >= limit:
            break
    return out


def _samples(root: ET.Element, law: RawLaw) -> dict[str, list[str]]:
    def values(tag: str) -> Iterable[str]:
        for node in root.iter():
            if strip_ns(node.tag) == tag:
                yield element_text(node)

    return {
        "headings": _sample(
            f"{u.num or ''} {u.heading or ''}".strip()
            for u in law.iter_units()
            if u.level in {"PART", "CHAPTER", "SECTION", "SUBSECTION"}
        ),
        "articles": _sample(
            f"{u.num or ''} {u.heading or ''}".strip()
            for u in law.iter_units()
            if u.level == "ARTICLE"
        ),
        "paragraphs": _sample(
            f"{u.num or ''} {(u.text or '')[:120]}".strip()
            for u in law.iter_units()
            if u.level == "PARAGRAPH"
        ),
        "points": _sample(
            f"{u.num or ''} {(u.text or '')[:120]}".strip()
            for u in law.iter_units()
            if u.level == "POINT"
        ),
        "indents": _sample(
            f"{u.num or ''} {(u.text or '')[:120]}".strip()
            for u in law.iter_units()
            if u.level == "INDENT"
        ),
        "bylaws": _sample(b.text[:200] for b in law.bylaws),
        "annexes": _sample(f"{a.label} {a.title or ''}" for a in law.annexes),
        "raw_조문내용": _sample(values("조문내용")),
    }


def _raw_counts(root: ET.Element) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for node in root.iter():
        tag = strip_ns(node.tag)
        if tag == "조문단위":
            flag = ""
            for child in list(node):
                if strip_ns(child.tag) == "조문여부":
                    flag = element_text(child).strip()
                    break
            if flag == "조문":
                counts["articles"] += 1
            elif flag == "전문":
                counts["headings"] += 1
        elif tag == "항":
            body = ""
            for child in list(node):
                if strip_ns(child.tag) == "항내용":
                    body = element_text(child).strip()
                    break
            if body:
                counts["paragraphs"] += 1
        elif tag == "호":
            counts["points"] += 1
        elif tag == "목":
            counts["indents"] += 1
        elif tag == "부칙단위":
            counts["bylaws"] += 1
        elif tag == "별표단위":
            counts["annexes"] += 1
    return dict(sorted(counts.items()))


def _consistency(raw_counts: dict[str, int], law: RawLaw) -> dict[str, bool]:
    units = law.counts()
    return {
        "articles": raw_counts.get("articles", 0) == units.get("ARTICLE", 0),
        "headings": raw_counts.get("headings", 0) == sum(
            units.get(level, 0) for level in ("PART", "CHAPTER", "SECTION", "SUBSECTION", "HCONTAINER")
        ),
        "paragraphs": raw_counts.get("paragraphs", 0) == units.get("PARAGRAPH", 0),
        "points": raw_counts.get("points", 0) == units.get("POINT", 0),
        "indents": raw_counts.get("indents", 0) == units.get("INDENT", 0),
        "bylaws": raw_counts.get("bylaws", 0) == len(law.bylaws),
        "annexes": raw_counts.get("annexes", 0) == len(law.annexes),
    }


def _warnings(law: RawLaw) -> list[str]:
    warnings: list[str] = []
    paths: Counter[str] = Counter()
    for unit in law.iter_units():
        paths[unit.path] += 1
    duplicates = sorted(path for path, count in paths.items() if count > 1)
    if duplicates:
        warnings.append(f"duplicate unit paths: {len(duplicates)} (e.g. {duplicates[:3]})")

    empty_articles = [
        unit.path for unit in law.iter_units()
        if unit.level == "ARTICLE" and not unit.text and not unit.children
    ]
    if empty_articles:
        warnings.append(f"empty articles: {len(empty_articles)} (e.g. {empty_articles[:3]})")

    no_number_paragraphs = [
        unit.path for unit in law.iter_units()
        if unit.level == "PARAGRAPH" and not unit.num
    ]
    if no_number_paragraphs:
        warnings.append(f"paragraphs without num: {len(no_number_paragraphs)}")

    if not law.units:
        warnings.append("no units parsed")
    return warnings


def build_schema_report(
    root: ET.Element,
    law: RawLaw,
    *,
    raw_sha256: str | None = None,
    raw_bytes: int | None = None,
) -> dict[str, Any]:
    tag_counts, attr_counts, path_counts = _walk_paths(root)
    raw_counts = _raw_counts(root)
    consistency = _consistency(raw_counts, law)
    warnings = _warnings(law)
    warnings.extend(
        f"consistency mismatch: {name}"
        for name, ok in consistency.items()
        if not ok
    )
    return {
        "schema_version": law.schema_version,
        "law": law.meta.to_dict(),
        "raw": {
            "root": strip_ns(root.tag),
            "sha256": raw_sha256,
            "bytes": raw_bytes,
            "tag_count": len(tag_counts),
            "attribute_count": len(attr_counts),
            "path_count": len(path_counts),
        },
        "raw_counts": raw_counts,
        "consistency": consistency,
        "unit_counts": law.counts(),
        "bylaw_count": len(law.bylaws),
        "annex_count": len(law.annexes),
        "raw_tag_counts": dict(sorted(tag_counts.items())),
        "raw_attribute_counts": dict(sorted(attr_counts.items())),
        "raw_path_counts": dict(sorted(path_counts.items())),
        "field_presence": _field_presence(root),
        "raw_value_counts": _value_counts(root),
        "label_patterns": _label_patterns(root),
        "samples": _samples(root, law),
        "warnings": warnings,
    }


def merge_reports(reports: list[dict[str, Any]]) -> dict[str, Any]:
    """Merge per-law reports into one corpus report with stable ordering."""
    tag_counts: Counter[str] = Counter()
    attr_counts: Counter[str] = Counter()
    path_counts: Counter[str] = Counter()
    unit_counts: Counter[str] = Counter()
    raw_counts: Counter[str] = Counter()
    field_presence: dict[str, Counter[str]] = {}
    value_counts: dict[str, Counter[str]] = {}
    label_patterns: dict[str, Counter[str]] = {}
    laws: list[dict[str, Any]] = []
    warnings: list[str] = []
    consistency_failures: list[str] = []

    for report in reports:
        law = report["law"]
        laws.append({
            "law_id": law["law_id"],
            "law_name": law["law_name"],
            "law_type": law.get("law_type"),
            "promulgation_date": law.get("promulgation_date"),
            "effective_date": law.get("effective_date"),
            "unit_counts": report["unit_counts"],
            "bylaw_count": report["bylaw_count"],
            "annex_count": report["annex_count"],
            "warnings": report["warnings"],
        })
        tag_counts.update(report["raw_tag_counts"])
        attr_counts.update(report["raw_attribute_counts"])
        path_counts.update(report["raw_path_counts"])
        unit_counts.update(report["unit_counts"])
        raw_counts.update(report.get("raw_counts", {}))
        warnings.extend(f"{law['law_id']}: {w}" for w in report["warnings"])
        consistency_failures.extend(
            f"{law['law_id']}: {name}"
            for name, ok in report.get("consistency", {}).items()
            if not ok
        )
        for tag, fields in report["field_presence"].items():
            counter = field_presence.setdefault(tag, Counter())
            counter.update(fields)
        for tag, fields in report.get("raw_value_counts", {}).items():
            counter = value_counts.setdefault(tag, Counter())
            counter.update(fields)
        for tag, fields in report.get("label_patterns", {}).items():
            counter = label_patterns.setdefault(tag, Counter())
            counter.update(fields)

    return {
        "schema_version": "kr2akn.raw-law.v1",
        "law_count": len(reports),
        "laws": sorted(laws, key=lambda item: item["law_id"]),
        "unit_counts_total": dict(sorted(unit_counts.items())),
        "raw_counts_total": dict(sorted(raw_counts.items())),
        "consistency_failures": consistency_failures,
        "raw_tag_counts_total": dict(sorted(tag_counts.items())),
        "raw_attribute_counts_total": dict(sorted(attr_counts.items())),
        "raw_path_counts_total": dict(sorted(path_counts.items())),
        "field_presence_total": {
            tag: dict(sorted(counter.items())) for tag, counter in sorted(field_presence.items())
        },
        "raw_value_counts_total": {
            tag: dict(sorted(counter.items(), key=lambda item: (-item[1], item[0]))[:30])
            for tag, counter in sorted(value_counts.items())
        },
        "label_patterns_total": {
            tag: dict(sorted(counter.items())) for tag, counter in sorted(label_patterns.items())
        },
        "warnings": warnings,
    }
