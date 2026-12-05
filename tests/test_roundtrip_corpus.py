"""Optional corpus roundtrip check.

The raw corpus lives outside the public repository. Set ``KR2AKN_DATA_DIR`` (or
place it at ``../data``) to run these checks locally.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from kr2akn.case.emit import CaseEmitter
from kr2akn.case.index import CaseIndex
from kr2akn.case.reader import CaseReader
from kr2akn.io import latest_raw_xml
from kr2akn.roundtrip import roundtrip_case, roundtrip_law
from kr2akn.statute.emit import StatuteEmitter
from kr2akn.statute.reader import StatuteReader

DATA = Path(os.environ.get("KR2AKN_DATA_DIR", Path(__file__).parents[2] / "data"))

# Known annex-table edge cases in the optional raw corpus. They are
# tracked separately; the rest of the corpus must round-trip exactly.
KNOWN_ROUNDTRIP_FAILURES = {
    "001725",  # 공직선거법: attachments table rowspan reconstruction
}

pytestmark = pytest.mark.skipif(
    not (DATA / "raw" / "eflaw").exists(),
    reason="raw corpus not available",
)


def _law_ids() -> list[str]:
    return sorted(path.name for path in (DATA / "raw" / "eflaw").iterdir() if path.is_dir())


def _case_paths() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for target in ("prec", "detc"):
        root = DATA / "raw" / target
        if not root.exists():
            continue
        out.extend((target, path.name) for path in sorted(root.iterdir()) if path.is_dir())
    return out


def test_corpus_laws_roundtrip():
    emitter = StatuteEmitter()
    failures = []
    for law_id in _law_ids():
        xml_path = latest_raw_xml(DATA / "raw" / "eflaw" / law_id)
        assert xml_path is not None
        law = StatuteReader(keep_raw=False).parse(
            xml_path.read_bytes(),
            fallback_law_id=law_id,
        )
        result = roundtrip_law(law, emitter)
        if not result.equal and law_id not in KNOWN_ROUNDTRIP_FAILURES:
            failures.append((law_id, result.difference))
    assert failures == []


def test_corpus_cases_roundtrip():
    parsed = []
    index = CaseIndex()
    for target, case_id in _case_paths():
        xml_path = latest_raw_xml(DATA / "raw" / target / case_id)
        assert xml_path is not None
        case = CaseReader().parse(
            xml_path.read_bytes(),
            target=target,
            fallback_id=case_id,
            strict_registry=True,
        )
        parsed.append((target, case_id, case))
        index.add_case(case)

    emitter = CaseEmitter(case_index=index)
    failures = []
    for target, case_id, case in parsed:
        result = roundtrip_case(case, emitter, case_index=index)
        if not result.equal:
            failures.append((f"{target}/{case_id}", result.difference))
    assert failures == []
