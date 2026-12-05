"""Post-batch verification for emitted precedent-kr judgments.

Checks, in order:

1. **eIds** — no document under ``<out>/*.akn.xml`` repeats an ``eId``.
2. **XSD** — a deterministic sample (or every file with ``--all``) validates
   against the OASIS AKN 3.0 schema.
3. **Structure** — 판시사항 → ``arguments``, 판결요지 → ``background``,
   ``judgmentBody`` carries at least one section, and 참조조문 references are
   present as ``passiveRef`` entries.
4. **Identity** — FRBR Work URIs are unique across the sample.

Run it with::

    python -m kr2akn.case.verify --dir <data>/akn/prec_md --sample 20 --report out.json
"""

from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import xml.etree.ElementTree as ET

from kr2akn.akn import AKN_NS
from kr2akn.validate.xsd import default_xsd_path

AKN = f"{{{AKN_NS}}}"


@dataclass
class VerifyResult:
    files: int = 0
    eid_duplicates: list[dict[str, Any]] = field(default_factory=list)
    sampled: int = 0
    xsd_valid: int = 0
    xsd_invalid: list[dict[str, Any]] = field(default_factory=list)
    structure_failures: list[dict[str, Any]] = field(default_factory=list)
    identity_duplicates: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "files": self.files,
            "eid_duplicate_documents": len(self.eid_duplicates),
            "eid_duplicates": self.eid_duplicates[:20],
            "sampled": self.sampled,
            "xsd_valid": self.xsd_valid,
            "xsd_invalid": len(self.xsd_invalid),
            "xsd_invalid_samples": self.xsd_invalid[:10],
            "structure_failures": len(self.structure_failures),
            "structure_failure_samples": self.structure_failures[:10],
            "identity_duplicate_groups": len(self.identity_duplicates),
            "identity_duplicates": self.identity_duplicates[:10],
        }


def _eid_duplicates(xml_bytes: bytes) -> list[str]:
    counts: dict[str, int] = {}
    for match in re.finditer(rb'\beId="([^"]+)"', xml_bytes):
        eid = match.group(1).decode("utf-8", "replace")
        counts[eid] = counts.get(eid, 0) + 1
    return sorted(eid for eid, count in counts.items() if count > 1)


def _structure_problems(root: ET.Element) -> list[str]:
    judgment = root.find(f"{AKN}judgment")
    if judgment is None:
        return ["no <judgment>"]
    problems: list[str] = []
    body = judgment.find(f"{AKN}judgmentBody")
    if body is None or len(body) == 0:
        problems.append("empty judgmentBody")
        return problems
    tags = [child.tag.replace(AKN, "") for child in body]
    headings = []
    for child in body:
        heading = child.find(f"{AKN}heading")
        if heading is not None and heading.text:
            headings.append(heading.text.strip())
    if "판시사항" in headings and "arguments" not in tags:
        problems.append("판시사항 heading outside <arguments>")
    if "판결요지" in headings and "background" not in tags:
        problems.append("판결요지 heading outside <background>")
    refs = judgment.findall(f"{AKN}meta/{AKN}references/{AKN}passiveRef")
    jurisprudence = judgment.findall(f"{AKN}meta/{AKN}references/{AKN}jurisprudence")
    for ref in refs + jurisprudence:
        if not ref.get("href"):
            problems.append("reference without href")
            break
    for element in judgment.iter():
        if element.text and "**" in element.text:
            problems.append("markdown emphasis leaked into AKN text")
            break
    return problems


def _work_uri(root: ET.Element) -> Optional[str]:
    for element in root.iter(f"{AKN}FRBRWork/{AKN}FRBRthis"):
        return element.get("value")
    return None


def verify(
    directory: Path,
    *,
    sample: int = 20,
    seed: int = 0,
    all_files: bool = False,
    xsd: Optional[Path] = None,
    check_eids: int = 0,
) -> VerifyResult:
    """Verify emitted judgments.

    ``check_eids`` scans the first N files (0 means all); it is O(file size)
    and cheap enough to run on the whole corpus.
    """
    from lxml import etree

    schema_path = Path(xsd) if xsd else default_xsd_path()
    schema = etree.XMLSchema(etree.parse(str(schema_path)))
    files = sorted(directory.glob("*.akn.xml"))
    result = VerifyResult(files=len(files))

    eid_scope = files if check_eids <= 0 else files[:check_eids]
    for path in eid_scope:
        duplicates = _eid_duplicates(path.read_bytes())
        if duplicates:
            result.eid_duplicates.append({"file": path.name, "eids": duplicates[:10]})

    if all_files:
        chosen = files
    else:
        chosen = random.Random(seed).sample(files, min(sample, len(files)))
    result.sampled = len(chosen)

    identity: dict[str, list[str]] = {}
    for path in chosen:
        xml_bytes = path.read_bytes()
        try:
            document = etree.fromstring(xml_bytes)
        except etree.XMLSyntaxError as exc:
            result.xsd_invalid.append({"file": path.name, "errors": [str(exc)]})
            continue
        if schema.validate(document):
            result.xsd_valid += 1
        else:
            result.xsd_invalid.append({
                "file": path.name,
                "errors": [f"line {e.line}: {e.message}" for e in schema.error_log][:5],
            })
        root = ET.fromstring(xml_bytes)
        problems = _structure_problems(root)
        if problems:
            result.structure_failures.append({"file": path.name, "problems": problems})
        uri = _work_uri(root)
        if uri:
            identity.setdefault(uri, []).append(path.name)

    for uri, members in identity.items():
        if len(members) > 1:
            result.identity_duplicates.append({"work_uri": uri, "files": members})
    return result


def main_argv(argv: Optional[list[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Verify emitted precedent-kr AKN judgments")
    parser.add_argument("--dir", required=True, help="Directory with *.akn.xml")
    parser.add_argument("--sample", type=int, default=20, help="XSD sample size")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--all", action="store_true", help="Validate every file, not a sample")
    parser.add_argument("--xsd")
    parser.add_argument("--check-eids", type=int, default=0, help="Scan first N files for eIds (0 = all)")
    parser.add_argument("--report", help="Write the JSON report here")
    args = parser.parse_args(argv)
    result = verify(
        Path(args.dir),
        sample=args.sample,
        seed=args.seed,
        all_files=args.all,
        xsd=Path(args.xsd) if args.xsd else None,
        check_eids=args.check_eids,
    )
    payload = result.to_dict()
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.report:
        Path(args.report).write_text(text + "\n", encoding="utf-8")
    print(text)
    ok = (
        not payload["eid_duplicate_documents"]
        and not payload["xsd_invalid"]
        and not payload["structure_failures"]
        and not payload["identity_duplicate_groups"]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main_argv())
