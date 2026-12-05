"""AKN roundtrip checks.

A document roundtrips when ``emit → decode → emit`` produces canonically
identical AKN. This is stronger than a text diff: it proves the decoder
recovered every field that affects emission.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any, Iterator, Optional

from kr2akn.akn import canonicalize
from kr2akn.akn2kr import decode_act, decode_judgment
from kr2akn.case.emit import CaseEmitter
from kr2akn.case.index import CaseIndex
from kr2akn.model import CaseDocument, RawLaw
from kr2akn.statute.emit import StatuteEmitter


@dataclass(frozen=True)
class RoundtripResult:
    kind: str
    identifier: str
    equal: bool
    first_bytes: int
    second_bytes: int
    difference: Optional[str] = None
    model_differences: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        data = {
            "kind": self.kind,
            "id": self.identifier,
            "equal": self.equal,
            "first_bytes": self.first_bytes,
            "second_bytes": self.second_bytes,
            "difference": self.difference,
        }
        if self.model_differences:
            data["model_differences"] = list(self.model_differences)
        return data


def _local(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def _text(value: Optional[str]) -> str:
    return (value or "").strip()


def _flatten(value: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "raw":
                continue
            child_path = f"{path}.{key}" if path else key
            yield from _flatten(child, child_path)
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            yield from _flatten(child, f"{path}[{index}]")
    else:
        yield path, value


def _normalize(value: Any) -> Any:
    """Ignore trailing whitespace on each line of structured text.

    AKN content elements are line-oriented; a trailing space before a block
    boundary is not meaningful and is stripped by the emitter's block
    handling. Everything else is compared exactly.
    """
    if isinstance(value, str):
        return "\n".join(line.rstrip() for line in value.splitlines())
    return value


def model_differences(left: Any, right: Any, *, limit: int = 20) -> tuple[str, ...]:
    """Compare two model objects field by field, ignoring raw field maps.

    ``raw`` maps are ingestion provenance and are intentionally not emitted,
    so they are excluded from the model-identity check.
    """
    left_values = dict(_flatten(left.to_dict()))
    right_values = dict(_flatten(right.to_dict()))
    differences: list[str] = []
    for path in sorted(set(left_values) | set(right_values)):
        if _normalize(left_values.get(path)) == _normalize(right_values.get(path)):
            continue
        differences.append(
            f"{path}: {left_values.get(path)!r} != {right_values.get(path)!r}"
        )
        if len(differences) >= limit:
            differences.append("...")
            break
    return tuple(differences)


def _attribute_difference(
    left: dict[str, str],
    right: dict[str, str],
) -> Optional[str]:
    for key in sorted(set(left) | set(right)):
        if left.get(key) != right.get(key):
            return f"@{key}: {left.get(key)!r} != {right.get(key)!r}"
    return None


def _difference(left: ET.Element, right: ET.Element, path: str = "") -> Optional[str]:
    if left.tag != right.tag:
        return f"{path}: tag {_local(left.tag)} != {_local(right.tag)}"
    attribute_diff = _attribute_difference(left.attrib, right.attrib)
    if attribute_diff:
        return f"{path}: {attribute_diff}"
    if _text(left.text) != _text(right.text):
        return f"{path}: text {_text(left.text)[:80]!r} != {_text(right.text)[:80]!r}"
    if len(left) != len(right):
        return f"{path}: child count {len(left)} != {len(right)}"
    for index, (left_child, right_child) in enumerate(zip(left, right)):
        child_path = f"{path}/{_local(left_child.tag)}[{index}]"
        difference = _difference(left_child, right_child, child_path)
        if difference:
            return difference
    return None


def _compare(
    kind: str,
    identifier: str,
    first: bytes,
    second: bytes,
    *,
    model_differences: tuple[str, ...] = (),
) -> RoundtripResult:
    first_canonical = canonicalize(first)
    second_canonical = canonicalize(second)
    equal = first_canonical == second_canonical
    difference = None
    if not equal:
        difference = _difference(ET.fromstring(first), ET.fromstring(second), f"/{kind}")
    return RoundtripResult(
        kind=kind,
        identifier=identifier,
        equal=equal,
        first_bytes=len(first),
        second_bytes=len(second),
        difference=difference,
        model_differences=model_differences,
    )


def roundtrip_law(
    law: RawLaw,
    emitter: Optional[StatuteEmitter] = None,
    *,
    case_index: Optional[CaseIndex] = None,
    strict_model: bool = False,
    preserve_source_text: bool = False,
) -> RoundtripResult:
    emitter = emitter or StatuteEmitter(case_index=case_index)
    first = emitter.emit(
        law,
        case_index=case_index,
        preserve_source_text=preserve_source_text,
    )
    decoded = decode_act(first)
    second = emitter.emit(
        decoded,
        case_index=case_index,
        preserve_source_text=preserve_source_text,
    )
    differences = model_differences(law, decoded) if strict_model else ()
    return _compare(
        "act",
        law.meta.law_id,
        first,
        second,
        model_differences=differences,
    )


def roundtrip_case(
    case: CaseDocument,
    emitter: Optional[CaseEmitter] = None,
    *,
    case_index: Optional[CaseIndex] = None,
    strict_model: bool = False,
    preserve_source_text: bool = False,
) -> RoundtripResult:
    emitter = emitter or CaseEmitter(case_index=case_index)
    first = emitter.emit(
        case,
        case_index=case_index,
        preserve_source_text=preserve_source_text,
    )
    decoded = decode_judgment(first)
    second = emitter.emit(
        decoded,
        case_index=case_index,
        preserve_source_text=preserve_source_text,
    )
    differences = model_differences(case, decoded) if strict_model else ()
    return _compare(
        "judgment",
        case.meta.case_id,
        first,
        second,
        model_differences=differences,
    )
