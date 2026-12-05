"""Court and case-code registries.

The registries are versioned JSON files. ``courts.v1.json`` is a dense national
court index (0-127), rather than a fixed-bit-slice tier encoding.
Tier filtering uses a 128-bit mask derived from the registry instead.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from kr2akn.errors import ParseError

_REGISTRY_DIR = Path(__file__).resolve().parents[1] / "registries"


def _normalize(value: str) -> str:
    return re.sub(r"[\sㆍ·]", "", value or "")


@lru_cache(maxsize=1)
def court_data() -> dict:
    """Court registry.

    Prefers ``courts.v1.1.json`` (v1 + historical/branch/military courts and
    measured alias variants from the precedent-kr corpus) and falls back to
    the frozen ``courts.v1.json`` when v1.1 is absent. The v1 file is never
    modified; its ids are append-only, so v1.1 reuses every v1 id.
    """
    augmented = _REGISTRY_DIR / "courts.v1.1.json"
    path = augmented if augmented.is_file() else _REGISTRY_DIR / "courts.v1.json"
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def code_data() -> dict:
    """Case-code registry.

    Prefers ``case_codes.v1.1.json`` (v1 + 35 codes measured in the
    precedent-kr corpus, e.g. 다카/민상/형상 — 4,034 documents) and falls back
    to the frozen ``case_codes.v1.json`` when v1.1 is absent. The v1 file is
    never modified.
    """
    augmented = _REGISTRY_DIR / "case_codes.v1.1.json"
    path = augmented if augmented.is_file() else _REGISTRY_DIR / "case_codes.v1.json"
    return json.loads(path.read_text(encoding="utf-8"))


class CourtRegistry:
    def __init__(self) -> None:
        self._by_alias: dict[str, dict] = {}
        for court in court_data()["courts"]:
            for alias in [court["name"], *court.get("aliases", [])]:
                self._by_alias[_normalize(alias)] = court

    def resolve(self, name: str | None, *, strict: bool = False) -> dict | None:
        if not name:
            if strict:
                raise ParseError(
                    "missing court name",
                    "Add a court name to the raw case or allow the unknown-court fallback.",
                )
            return None
        key = _normalize(name)
        candidates = [key]
        # Common abbreviations in case citations. Apply the expansion both to
        # the whole string and to the parent-court prefix ("수원지법 성남지원",
        # "서울가법" -> "서울가정법원").
        candidates.append(key.replace("지법", "지방법원"))
        candidates.append(key.replace("고법", "고등법원"))
        candidates.append(key.replace("가법", "가정법원"))
        if key.endswith("법원"):
            candidates.append(key[:-2])
        else:
            candidates.append(key + "법원")
        for candidate in candidates:
            if candidate in self._by_alias:
                return self._by_alias[candidate]
        if strict:
            raise ParseError(
                f"unknown court: {name}",
                "Add the court to src/kr2akn/registries/courts.v1.1.json or pass --allow-unknown.",
            )
        return None


class CaseCodeRegistry:
    def __init__(self) -> None:
        self._by_code: dict[str, dict] = {
            entry["code"]: entry for entry in code_data()["codes"]
        }

    def resolve(self, code: str, *, strict: bool = False) -> dict | None:
        entry = self._by_code.get(code)
        if entry is not None:
            return entry
        if strict:
            raise ParseError(
                f"unknown case code: {code!r}",
                "Add the code to src/kr2akn/registries/case_codes.v1.json or pass --allow-unknown.",
            )
        return None


def validate_registry_data() -> list[str]:
    """Return deterministic consistency errors for the bundled registries.

    This is intentionally dependency-free so it can run in tests and in a
    packaging check without touching the network.
    """
    errors: list[str] = []
    courts = court_data()
    ids: set[int] = set()
    aliases: dict[str, int] = {}
    for court in courts["courts"]:
        cid = int(court["id"])
        if not 0 <= cid <= 127:
            errors.append(f"court id out of range: {cid}")
        if cid in ids:
            errors.append(f"duplicate court id: {cid}")
        ids.add(cid)
        if cid != 127 and not 0 <= int(court["tier"]) <= 3:
            errors.append(f"court tier out of range: {cid}")
        for alias in [court["name"], *court.get("aliases", [])]:
            key = _normalize(alias)
            if key in aliases and aliases[key] != cid:
                errors.append(f"alias {alias!r} maps to both {aliases[key]} and {cid}")
            aliases[key] = cid

    codes = code_data()
    code_ids: set[int] = set()
    code_strings: set[str] = set()
    for entry in codes["codes"]:
        cid = int(entry["id"])
        code = entry["code"]
        if not 0 <= cid <= 511:
            errors.append(f"case code id out of range: {cid}")
        if cid in code_ids:
            errors.append(f"duplicate case code id: {cid}")
        code_ids.add(cid)
        if not code:
            errors.append(f"empty case code for id {cid}")
        if code in code_strings:
            errors.append(f"duplicate case code: {code}")
        code_strings.add(code)
    if len(code_ids) > 512:
        errors.append(f"case code registry exceeds the 9-bit space: {len(code_ids)}")
    return errors
