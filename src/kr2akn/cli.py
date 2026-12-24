"""Command-line interface for the raw statute pipeline."""

from __future__ import annotations

import argparse
import json
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from kr2akn import __version__
from kr2akn.akn2kr import decode_act, decode_judgment
from kr2akn.config import Config
from kr2akn.errors import DataNotFoundError, Kr2AknError
from kr2akn.case.emit import CaseEmitter
from kr2akn.case.index import CaseIndex
from kr2akn.case.mcp_reader import McpCaseReader
from kr2akn.case.reader import CaseReader
from kr2akn.io import (
    latest_raw_dir,
    latest_raw_json,
    latest_raw_xml,
    read_json,
    sha256_bytes,
    write_bytes_atomic,
    write_json_atomic,
)
from kr2akn.lawgo.client import LawGoClient
from kr2akn.lawgo.mcp import LawMcpClient, unwrap_mcp_payload
from kr2akn.model import CaseDocument, RawLaw
from kr2akn.roundtrip import roundtrip_case, roundtrip_law
from kr2akn.statute.emit import StatuteEmitter
from kr2akn.statute.mcp_reader import McpStatuteReader
from kr2akn.statute.reader import StatuteReader
from kr2akn.statute.schema_report import build_schema_report, merge_reports
from kr2akn.treaty.emit import TreatyEmitter
from kr2akn.treaty.reader import TreatyReader
from kr2akn.validate.xsd import default_xsd_path, validate_xml


def _print_json(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _config(args: argparse.Namespace) -> Config:
    return Config.from_args(
        data_dir=args.data_dir,
        out_dir=getattr(args, "out_dir", None),
        oc=getattr(args, "oc", None),
        mcp_url=getattr(args, "mcp_url", None),
        delay=getattr(args, "delay", 1.0),
        timeout=getattr(args, "timeout", 60.0),
        retries=getattr(args, "retries", 3),
    )


def _client(config: Config, args: argparse.Namespace) -> LawGoClient:
    return LawGoClient(
        config.oc or "",
        timeout=config.timeout,
        retries=config.retries,
        delay=config.delay,
    )


def _mcp_client(config: Config, args: argparse.Namespace) -> LawMcpClient:
    return LawMcpClient(
        config.mcp_url,
        timeout=config.timeout,
        retries=config.retries,
        delay=min(config.delay, 0.25) if getattr(args, "delay", None) == 1.0 else config.delay,
    )


def _read_ids_file(path: Path) -> list[str]:
    """Read one law ID per line, allowing inline '#' comments."""
    ids: list[str] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if line:
            ids.append(line.split()[0])
    return ids


def _discover_law_ids(config: Config, source: str = "auto") -> list[str]:
    ids: set[str] = set()
    if source in {"auto", "drf"}:
        raw_root = config.data_dir / "raw" / "eflaw"
        if raw_root.exists():
            ids.update(p.name for p in raw_root.iterdir() if p.is_dir())
    if source in {"auto", "mcp"}:
        mcp_root = config.data_dir / "raw" / "mcp_law"
        if mcp_root.exists():
            ids.update(p.name for p in mcp_root.iterdir() if p.is_dir())
    return sorted(ids)


def _discover_case_ids(config: Config, target: str, source: str = "auto") -> list[str]:
    ids: set[str] = set()
    if source in {"auto", "drf"}:
        raw_root = config.data_dir / "raw" / target
        if raw_root.exists():
            ids.update(p.name for p in raw_root.iterdir() if p.is_dir())
    if source in {"auto", "mcp"} and target == "prec":
        mcp_root = config.data_dir / "raw" / "mcp_prec"
        if mcp_root.exists():
            ids.update(p.name for p in mcp_root.iterdir() if p.is_dir())
    return sorted(ids)


def _load_raw(
    config: Config,
    law_id: str,
    *,
    source: str = "auto",
) -> tuple[bytes, Path, dict[str, Any], str]:
    if source in {"auto", "drf"}:
        xml_path = latest_raw_xml(config.raw_law_dir(law_id))
        if xml_path is not None:
            meta_path = xml_path.parent / "meta.json"
            meta = read_json(meta_path) if meta_path.exists() else {}
            return xml_path.read_bytes(), xml_path, meta, "drf"
    if source in {"auto", "mcp"}:
        json_path = latest_raw_json(config.raw_mcp_law_dir(law_id))
        if json_path is not None:
            meta_path = json_path.parent / "meta.json"
            meta = read_json(meta_path) if meta_path.exists() else {}
            return json_path.read_bytes(), json_path, meta, "mcp"
    raise DataNotFoundError(
        f"no raw data for law {law_id}",
        f"Run: kr2akn fetch --source mcp --law-id {law_id} --data-dir {config.data_dir}",
    )


def _build_mcp_schema_report(
    law: RawLaw,
    *,
    raw_sha256: str | None,
    raw_bytes: int,
) -> dict[str, Any]:
    warnings: list[str] = []
    if not law.units and not law.annexes:
        warnings.append("no units or annexes parsed")
    return {
        "schema_version": law.schema_version,
        "law": law.meta.to_dict(),
        "raw": {
            "root": "mcp_law",
            "sha256": raw_sha256,
            "bytes": raw_bytes,
            "tag_count": 0,
            "attribute_count": 0,
            "path_count": 0,
        },
        "raw_counts": {},
        "consistency": {},
        "unit_counts": law.counts(),
        "bylaw_count": len(law.bylaws),
        "annex_count": len(law.annexes),
        "raw_tag_counts": {},
        "raw_attribute_counts": {},
        "raw_path_counts": {},
        "field_presence": {},
        "raw_value_counts": {},
        "label_patterns": {},
        "samples": {},
        "warnings": warnings,
    }


def _parse_law(
    config: Config,
    law_id: str,
    *,
    keep_raw: bool,
    source: str = "auto",
) -> tuple[Any, dict[str, Any], Path]:
    data, raw_file, meta, actual_source = _load_raw(config, law_id, source=source)
    try:
        raw_path = str(raw_file.relative_to(config.data_dir))
    except ValueError:
        raw_path = raw_file.name

    if actual_source == "mcp":
        reader = McpStatuteReader(keep_raw=keep_raw)
        law = reader.parse(
            data,
            fallback_law_id=law_id,
            source_url=meta.get("url"),
            raw_path=raw_path,
            raw_sha256=meta.get("sha256") or sha256_bytes(data),
            fetched_at=meta.get("fetched_at"),
        )
        report = _build_mcp_schema_report(
            law,
            raw_sha256=meta.get("sha256") or sha256_bytes(data),
            raw_bytes=len(data),
        )
        return law, report, raw_file

    reader = StatuteReader(keep_raw=keep_raw)
    law = reader.parse(
        data,
        fallback_law_id=law_id,
        source_url=meta.get("url"),
        raw_path=raw_path,
        raw_sha256=meta.get("sha256") or sha256_bytes(data),
        fetched_at=meta.get("fetched_at"),
    )
    root = ET.fromstring(data)
    report = build_schema_report(
        root,
        law,
        raw_sha256=meta.get("sha256") or sha256_bytes(data),
        raw_bytes=len(data),
    )
    return law, report, raw_file


def _write_parse_outputs(config: Config, law_id: str, law: Any, report: dict[str, Any]) -> None:
    write_json_atomic(config.normalized_law_path(law_id), law.to_dict())
    write_json_atomic(config.schema_report_path(law_id), report)


def cmd_fetch(args: argparse.Namespace) -> int:
    config = _config(args)
    source = getattr(args, "source", "drf")
    if source == "mcp":
        mcp_client = _mcp_client(config, args)
        targets: list[tuple[str | None, str | None]] = []
        for lid in args.law_id or []:
            targets.append((lid, None))
        for query in args.query or []:
            item = mcp_client.find_exact_law(query)
            targets.append((item.law_id, item.name))
            print(f"[resolve] {query} -> {item.law_id} ({item.law_type})", file=sys.stderr)
        if not targets:
            raise Kr2AknError("missing_input", "Pass --law-id or --query.")

        results: list[dict[str, Any]] = []
        for index, (law_id, law_name) in enumerate(targets):
            if index:
                time.sleep(mcp_client.delay)
            key = law_id or law_name or "unknown"
            snapshot = mcp_client.fetch_and_save_law(
                law_id,
                config.raw_mcp_law_dir(key),
                law_name=law_name,
                articles=getattr(args, "article", None),
                include_annexes=getattr(args, "include_annexes", False),
                max_articles=getattr(args, "max_articles", None),
                force=args.force,
            )
            meta = read_json(snapshot / "meta.json")
            resolved_id = meta.get("law_id") or key
            results.append({
                "law_id": resolved_id,
                "source": "mcp",
                "snapshot": str(snapshot),
                "article_count": meta.get("article_count"),
                "annex_count": meta.get("annex_count"),
                "sha256": meta.get("sha256"),
                "bytes": meta.get("bytes"),
            })
            print(f"[fetch:mcp] {resolved_id} -> {snapshot}", file=sys.stderr)
        _print_json(results)
        return 0

    client = _client(config, args)
    law_ids: list[str] = []
    if args.law_id:
        law_ids.extend(args.law_id)
    if args.query:
        for query in args.query:
            item = client.find_exact_law(query)
            law_ids.append(item.law_id)
            print(f"[resolve] {query} -> {item.law_id} ({item.law_type})", file=sys.stderr)
    if not law_ids:
        raise Kr2AknError("missing_input", "Pass --law-id or --query.")

    results = []
    for index, law_id in enumerate(law_ids):
        if index:
            time.sleep(config.delay)
        snapshot = client.fetch_and_save(
            law_id,
            config.raw_law_dir(law_id),
            force=args.force,
        )
        meta = read_json(snapshot / "meta.json")
        results.append({
            "law_id": law_id,
            "source": "drf",
            "snapshot": str(snapshot),
            "sha256": meta.get("sha256"),
            "bytes": meta.get("bytes"),
        })
        print(f"[fetch] {law_id} -> {snapshot}", file=sys.stderr)
    _print_json(results)
    return 0


def cmd_parse(args: argparse.Namespace) -> int:
    config = _config(args)
    source = getattr(args, "source", "auto")
    law_ids = list(args.law_id or [])
    if args.all:
        law_ids = _discover_law_ids(config, source)
    if not law_ids:
        raise Kr2AknError("missing_input", "Pass --law-id or --all.")

    results: list[dict[str, Any]] = []
    for law_id in law_ids:
        law, report, xml_path = _parse_law(config, law_id, keep_raw=not args.no_raw, source=source)
        _write_parse_outputs(config, law_id, law, report)
        results.append({
            "law_id": law_id,
            "law_name": law.meta.law_name,
            "raw": str(xml_path),
            "normalized": str(config.normalized_law_path(law_id)),
            "schema_report": str(config.schema_report_path(law_id)),
            "unit_counts": report["unit_counts"],
            "bylaws": report["bylaw_count"],
            "annexes": report["annex_count"],
            "warnings": report["warnings"],
        })
        print(f"[parse] {law_id} {law.meta.law_name} -> {config.normalized_law_path(law_id)}", file=sys.stderr)
    _print_json(results)
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    config = _config(args)
    source = getattr(args, "source", "auto")
    law_ids = list(args.law_id or [])
    if args.all:
        law_ids = _discover_law_ids(config, source)
    if not law_ids:
        raise Kr2AknError("missing_input", "Pass --law-id or --all.")

    reports = []
    for law_id in law_ids:
        law, report, _ = _parse_law(config, law_id, keep_raw=not args.no_raw, source=source)
        reports.append(report)
        if args.json:
            continue
        print(f"== {law.meta.law_id} {law.meta.law_name} ({law.meta.law_type})")
        print(f"   promulgation={law.meta.promulgation_date} effective={law.meta.effective_date}")
        print(f"   units={report['unit_counts']} bylaws={report['bylaw_count']} annexes={report['annex_count']}")
        print(f"   raw_tags={report['raw']['tag_count']} raw_paths={report['raw']['path_count']}")
        for warning in report["warnings"]:
            print(f"   WARN {warning}")
    if args.json:
        if len(reports) == 1:
            _print_json(reports[0])
        else:
            _print_json(merge_reports(reports))
    return 0


def cmd_pipeline(args: argparse.Namespace) -> int:
    config = _config(args)
    law_ids = list(args.ids or [])
    if args.ids_file:
        law_ids.extend(_read_ids_file(Path(args.ids_file)))
    if not law_ids:
        raise Kr2AknError("missing_input", "Pass --ids or --ids-file.")

    client = _client(config, args)
    results: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    for index, law_id in enumerate(law_ids):
        if index:
            time.sleep(config.delay)
        try:
            snapshot = client.fetch_and_save(
                law_id,
                config.raw_law_dir(law_id),
                force=args.force,
            )
            law, report, xml_path = _parse_law(config, law_id, keep_raw=not args.no_raw)
            _write_parse_outputs(config, law_id, law, report)
            results.append({
                "law_id": law_id,
                "law_name": law.meta.law_name,
                "snapshot": str(snapshot),
                "unit_counts": report["unit_counts"],
                "warnings": report["warnings"],
            })
            print(
                f"[{index + 1}/{len(law_ids)}] {law_id} {law.meta.law_name} "
                f"units={sum(report['unit_counts'].values())}",
                file=sys.stderr,
            )
        except Kr2AknError as exc:
            failures.append({"law_id": law_id, "error": str(exc)})
            print(f"[{index + 1}/{len(law_ids)}] {law_id} FAILED: {exc}", file=sys.stderr)
            if args.fail_fast:
                break

    _print_json({"ok": not failures, "results": results, "failures": failures})
    return 0 if not failures else 1


def cmd_emit(args: argparse.Namespace) -> int:
    config = _config(args)
    source = getattr(args, "source", "auto")
    laws: list[tuple[str, RawLaw]] = []
    if args.model:
        for model_path in args.model:
            law = RawLaw.from_dict(read_json(Path(model_path)))
            laws.append((law.meta.law_id, law))
    else:
        law_ids = list(args.law_id or [])
        if args.all:
            law_ids = _discover_law_ids(config, source)
        if not law_ids:
            raise Kr2AknError("missing_input", "Pass --law-id, --all, or --model.")
        for law_id in law_ids:
            law, _report, _xml_path = _parse_law(config, law_id, keep_raw=False, source=source)
            laws.append((law_id, law))

    case_index = CaseIndex.from_akn_dir(config.akn_dir())
    emitter = StatuteEmitter(case_index=case_index)
    xsd_path = Path(args.xsd) if args.xsd else default_xsd_path()
    results: list[dict[str, Any]] = []
    for law_id, law in laws:
        xml_bytes = emitter.emit(
            law,
            preserve_source_text=getattr(args, "preserve_source_text", False),
        )
        out_path = config.akn_law_path(law_id)
        write_bytes_atomic(out_path, xml_bytes)
        errors = validate_xml(xml_bytes, xsd_path) if args.validate else []
        results.append({
            "law_id": law_id,
            "law_name": law.meta.law_name,
            "akn": str(out_path),
            "bytes": len(xml_bytes),
            "valid": not errors if args.validate else None,
            "errors": errors,
        })
        print(
            f"[emit] {law_id} {law.meta.law_name} -> {out_path}"
            + (f" ({len(errors)} validation errors)" if errors else ""),
            file=sys.stderr,
        )
    _print_json(results)
    return 0 if all(not item["errors"] for item in results) else 1


def cmd_validate(args: argparse.Namespace) -> int:
    xsd_path = Path(args.xsd) if args.xsd else default_xsd_path()
    xml_bytes = Path(args.input).read_bytes()
    errors = validate_xml(xml_bytes, xsd_path)
    _print_json({
        "ok": not errors,
        "input": args.input,
        "xsd": str(xsd_path),
        "errors": errors,
    })
    return 0 if not errors else 1


def _load_raw_case(
    config: Config,
    target: str,
    case_id: str,
    *,
    source: str = "auto",
) -> tuple[bytes, Path, dict[str, Any], str]:
    if source in {"auto", "drf"}:
        xml_path = latest_raw_xml(config.raw_case_dir(target, case_id))
        if xml_path is not None:
            meta_path = xml_path.parent / "meta.json"
            meta = read_json(meta_path) if meta_path.exists() else {}
            return xml_path.read_bytes(), xml_path, meta, "drf"
    if source in {"auto", "mcp"} and target == "prec":
        json_path = latest_raw_json(config.raw_mcp_case_dir(case_id))
        if json_path is not None:
            meta_path = json_path.parent / "meta.json"
            meta = read_json(meta_path) if meta_path.exists() else {}
            return json_path.read_bytes(), json_path, meta, "mcp"
    raise DataNotFoundError(
        f"no raw data for case {target}/{case_id}",
        f"Run: kr2akn fetch-case --source mcp --case-id {case_id} --data-dir {config.data_dir}",
    )


def _parse_case(
    config: Config,
    target: str,
    case_id: str,
    *,
    strict_registry: bool = False,
    source: str = "auto",
):
    data, raw_file, meta, actual_source = _load_raw_case(config, target, case_id, source=source)
    try:
        raw_path = str(raw_file.relative_to(config.data_dir))
    except ValueError:
        raw_path = raw_file.name
    if actual_source == "mcp":
        case = McpCaseReader().parse(
            data,
            fallback_id=case_id,
            source_url=meta.get("url"),
            raw_path=raw_path,
            raw_sha256=meta.get("sha256") or sha256_bytes(data),
            fetched_at=meta.get("fetched_at"),
            strict_registry=strict_registry,
        )
        return case, raw_file
    case = CaseReader().parse(
        data,
        target=target,
        fallback_id=case_id,
        source_url=meta.get("url"),
        raw_path=raw_path,
        raw_sha256=meta.get("sha256") or sha256_bytes(data),
        fetched_at=meta.get("fetched_at"),
        strict_registry=strict_registry,
    )
    return case, raw_file


def cmd_fetch_case(args: argparse.Namespace) -> int:
    config = _config(args)
    source = getattr(args, "source", "drf")
    if source == "mcp":
        if args.target != "prec":
            raise Kr2AknError(
                "unsupported_target",
                "OPEN LAW MCP precedent tools currently support --target prec only.",
            )
        mcp_client = _mcp_client(config, args)
        case_ids = list(args.case_id or [])
        case_nos = list(getattr(args, "case_no", None) or [])
        if not case_ids and not case_nos:
            raise Kr2AknError("missing_input", "Pass --case-id or --case-no.")
        results: list[dict[str, Any]] = []
        requests: list[tuple[str | None, str | None]] = [(cid, None) for cid in case_ids] + [
            (None, cno) for cno in case_nos
        ]
        for index, (cid, cno) in enumerate(requests):
            if index:
                time.sleep(mcp_client.delay)
            raw_dir = config.raw_mcp_case_dir(cid) if cid else (config.data_dir / "raw" / "mcp_prec")
            resolved_id, snapshot = mcp_client.fetch_and_save_precedent(
                raw_dir,
                prec_id=cid,
                case_no=cno,
                court=getattr(args, "court", None),
                force=args.force,
            )
            meta = read_json(snapshot / "meta.json")
            results.append({
                "case_id": resolved_id,
                "case_no": meta.get("case_no"),
                "target": "prec",
                "source": "mcp",
                "snapshot": str(snapshot),
                "sha256": meta.get("sha256"),
                "bytes": meta.get("bytes"),
            })
            print(f"[fetch-case:mcp] prec/{resolved_id} -> {snapshot}", file=sys.stderr)
        _print_json(results)
        return 0

    client = _client(config, args)
    case_ids = list(args.case_id or [])
    if not case_ids:
        raise Kr2AknError("missing_input", "Pass --case-id.")
    results = []
    for index, case_id in enumerate(case_ids):
        if index:
            time.sleep(config.delay)
        snapshot = client.fetch_case_and_save(
            case_id,
            config.raw_case_dir(args.target, case_id),
            target=args.target,
            force=args.force,
        )
        meta = read_json(snapshot / "meta.json")
        results.append({
            "case_id": case_id,
            "target": args.target,
            "source": "drf",
            "snapshot": str(snapshot),
            "sha256": meta.get("sha256"),
            "bytes": meta.get("bytes"),
        })
        print(f"[fetch-case] {args.target}/{case_id} -> {snapshot}", file=sys.stderr)
    _print_json(results)
    return 0


def cmd_emit_case(args: argparse.Namespace) -> int:
    config = _config(args)
    source = getattr(args, "source", "auto")
    parsed: list[tuple[str, str, CaseDocument]] = []
    if args.model:
        for model_path in args.model:
            case = CaseDocument.from_dict(read_json(Path(model_path)))
            parsed.append((case.meta.target, case.meta.case_id, case))
    else:
        case_ids = list(args.case_id or [])
        if args.all:
            case_ids = _discover_case_ids(config, args.target, source)
        if not case_ids:
            raise Kr2AknError("missing_input", "Pass --case-id, --all, or --model.")
        strict_registry = not getattr(args, "allow_unknown", False)
        for case_id in case_ids:
            case, _xml_path = _parse_case(
                config,
                args.target,
                case_id,
                strict_registry=strict_registry,
                source=source,
            )
            parsed.append((args.target, case_id, case))

    # Include judgments already on disk plus the current batch, so references
    # between two cases emitted in one run resolve to their FRBR Work URI.
    case_index = CaseIndex.from_akn_dir(config.akn_dir())
    for _target, _case_id, case in parsed:
        case_index.add_case(case)

    emitter = CaseEmitter(case_index=case_index)
    xsd_path = Path(args.xsd) if args.xsd else default_xsd_path()
    results: list[dict[str, Any]] = []
    for target, case_id, case in parsed:
        xml_bytes = emitter.emit(
            case,
            preserve_source_text=getattr(args, "preserve_source_text", False),
        )
        out_path = config.akn_case_path(target, case_id)
        write_bytes_atomic(out_path, xml_bytes)
        errors = validate_xml(xml_bytes, xsd_path) if args.validate else []
        resolved_refs = sum(
            1
            for ref in case.refs
            if ref.kind == "case" and case_index.work_uri(ref.case_no)
        )
        case_refs = sum(1 for ref in case.refs if ref.kind == "case")
        results.append({
            "case_id": case_id,
            "target": target,
            "case_no": case.meta.case_no,
            "case_name": case.meta.case_name,
            "akn": str(out_path),
            "bytes": len(xml_bytes),
            "valid": not errors if args.validate else None,
            "errors": errors,
            "case_refs": case_refs,
            "case_refs_resolved": resolved_refs,
            "case_header": case.case_header,
        })
        print(
            f"[emit-case] {target}/{case_id} {case.meta.case_no} -> {out_path}"
            + (f" ({len(errors)} validation errors)" if errors else ""),
            file=sys.stderr,
        )
    _print_json(results)
    return 0 if all(not item["errors"] for item in results) else 1


def cmd_emit_case_md(args: argparse.Namespace) -> int:
    """precedent-kr Markdown → AKN judgments (single file or whole corpus)."""
    from kr2akn.case.index import CaseIndex
    from kr2akn.case.md_batch import BatchOptions, guard_output_dir, identity_suffixes, run_batch
    from kr2akn.case.md_reader import MarkdownCaseReader, fallback_id_from_path, iter_case_files

    out_dir = Path(args.akn_out_dir)
    guard_output_dir(out_dir)

    if args.input:
        # One-off conversion of explicit files.
        xsd_path = Path(args.xsd) if args.xsd else default_xsd_path()
        case_index = CaseIndex.from_akn_dir(out_dir)
        reader = MarkdownCaseReader()
        results: list[dict[str, Any]] = []
        cases = []
        for path in args.input:
            case = reader.parse_file(path, fallback_id=fallback_id_from_path(path))
            cases.append((path, case))
            case_index.add_case(case)
        emitter = CaseEmitter(case_index=case_index)
        for path, case in cases:
            xml_bytes = emitter.emit(
                case,
                preserve_source_text=getattr(args, "preserve_source_text", False),
            )
            out_path = out_dir / f"{case.meta.case_id}.akn.xml"
            write_bytes_atomic(out_path, xml_bytes)
            errors = validate_xml(xml_bytes, xsd_path) if args.validate else []
            results.append({
                "source": str(path),
                "case_id": case.meta.case_id,
                "case_no": case.meta.case_no,
                "sections": [section.kind for section in case.sections],
                "refs": len(case.refs),
                "akn": str(out_path),
                "bytes": len(xml_bytes),
                "valid": not errors if args.validate else None,
                "errors": errors,
            })
            print(
                f"[emit-case-md] {path} -> {out_path}"
                + (f" ({len(errors)} validation errors)" if errors else ""),
                file=sys.stderr,
            )
        _print_json(results)
        return 0 if all(not item["errors"] for item in results) else 1

    # Apply directory filters up front so the duplicate-identity scan only
    # covers the files that will actually be emitted.
    root = Path(args.data_dir)
    filtered = list(iter_case_files(root))
    if not filtered:
        raise DataNotFoundError(
            "no Markdown judgments found",
            f"Pass --data-dir pointing at a precedent-kr checkout, not {args.data_dir}.",
        )
    if args.case_type:
        filtered = [path for path in filtered if args.case_type.strip() in path.relative_to(root).parts]
    if args.court_tier:
        filtered = [path for path in filtered if args.court_tier.strip() in path.relative_to(root).parts]
    suffixes = identity_suffixes(filtered)
    options = BatchOptions(
        source_dir=root,
        out_dir=out_dir,
        limit=args.limit,
        workers=max(1, args.workers),
        validate=args.validate,
        force=args.force,
        case_type=args.case_type,
        court_tier=args.court_tier,
        xsd=Path(args.xsd) if args.xsd else None,
        preserve_source_text=getattr(args, "preserve_source_text", False),
        disambiguate=not args.no_disambiguate,
    )
    print(
        f"[emit-case-md] {len(filtered)} candidate files, "
        f"{len(suffixes)} files share a case identity",
        file=sys.stderr,
    )
    last = {"done": 0, "total": len(filtered)}

    def progress(done: int, total: int) -> None:
        if done == total or done - last["done"] >= 1000:
            last["done"] = done
            print(f"[emit-case-md] {done}/{total}", file=sys.stderr)

    result = run_batch(options, progress=progress)
    _print_json(result.to_dict())
    return 0 if result.failed == 0 else 1


def cmd_treaty(args: argparse.Namespace) -> int:
    """Convert law.go.kr trty XML files into AKN treaty XML expressions."""
    config = _config(args)
    inputs: list[str] = list(getattr(args, "inputs", None) or [])
    inputs.extend(list(getattr(args, "input_files", None) or []))
    single_input = getattr(args, "input", None)
    if isinstance(single_input, str):
        inputs.append(single_input)
    elif single_input:
        inputs.extend(str(item) for item in single_input)
    if not inputs:
        raise Kr2AknError(
            "missing_input",
            "Pass at least one law.go.kr trty XML file.",
        )

    out_arg = getattr(args, "output_dir", None) or getattr(args, "out_dir", None)
    output_dir = (
        Path(out_arg).expanduser()
        if out_arg
        else config.akn_dir() / "treaty"
    )
    reader = TreatyReader()
    emitter = TreatyEmitter()
    results: list[dict[str, Any]] = []
    for raw_path in inputs:
        path = Path(raw_path)
        data = path.read_bytes()
        treaty = reader.parse(
            data,
            fallback_treaty_id=path.stem or None,
            raw_path=str(path),
            raw_sha256=sha256_bytes(data),
        )
        emitted = emitter.emit_both(treaty)
        files: dict[str, str] = {}
        sizes: dict[str, int] = {}
        for lang, xml_bytes in emitted.items():
            out_path = output_dir / f"{treaty.meta.treaty_id}.{lang}.akn.xml"
            write_bytes_atomic(out_path, xml_bytes)
            files[lang] = str(out_path)
            sizes[lang] = len(xml_bytes)
        results.append({
            "treaty_id": treaty.meta.treaty_id,
            "title_ko": treaty.meta.title_ko,
            "title_en": treaty.meta.title_en,
            "korean": files.get("kor"),
            "english": files.get("eng"),
            "files": files,
            "languages": list(emitted),
            "bytes": sizes,
            "input": str(path),
        })
        print(
            f"[treaty] {treaty.meta.treaty_id} {treaty.meta.title_ko or ''} "
            f"-> {', '.join(files.values())}",
            file=sys.stderr,
        )
    _print_json(results)
    return 0


def cmd_merge(args: argparse.Namespace) -> int:
    config = _config(args)
    report_dir = config.report_dir()
    reports = [
        read_json(path)
        for path in sorted(report_dir.glob("*.schema.json"))
        if path.name != "aggregate.schema.json"
    ]
    if not reports:
        raise DataNotFoundError(
            "no schema reports found",
            f"Run: kr2akn parse --all --data-dir {config.data_dir}",
        )
    merged = merge_reports(reports)
    write_json_atomic(config.aggregate_report_path(), merged)
    print(f"[merge] {len(reports)} reports -> {config.aggregate_report_path()}", file=sys.stderr)
    _print_json({
        "law_count": merged["law_count"],
        "unit_counts_total": merged["unit_counts_total"],
        "warnings": len(merged["warnings"]),
    })
    return 0


def cmd_akn2kr(args: argparse.Namespace) -> int:
    xml_bytes = Path(args.input).read_bytes()
    root = ET.fromstring(xml_bytes)
    tags = {child.tag.split("}", 1)[-1] for child in root}
    kind = args.kind
    if kind == "auto":
        if "act" in tags:
            kind = "act"
        elif "judgment" in tags:
            kind = "judgment"
        else:
            raise Kr2AknError(
                "unsupported_input",
                "Expected an <act> or <judgment> document; pass --kind explicitly.",
            )
    if kind == "act":
        model = decode_act(xml_bytes)
    else:
        model = decode_judgment(xml_bytes)
    data = model.to_dict()
    if args.output:
        write_json_atomic(Path(args.output), data)
        print(f"[akn2kr] {args.input} -> {args.output}", file=sys.stderr)
    else:
        _print_json(data)
    return 0


def cmd_emit_mcp(args: argparse.Namespace) -> int:
    """Convert a saved OPEN LAW MCP JSON payload (bundle or tool result) to AKN XML."""
    input_path = Path(args.input)
    raw_bytes = input_path.read_bytes()
    payload = unwrap_mcp_payload(read_json(input_path))
    kind = args.kind
    if kind == "auto":
        if "precedent" in payload or "prec_id" in payload or "사건번호" in payload:
            kind = "precedent"
        elif any(k in payload for k in ("articles", "info", "조문", "별표", "법령명")):
            kind = "law"
        else:
            raise Kr2AknError(
                "unsupported_input",
                "Cannot detect MCP payload kind; pass --kind law or --kind precedent.",
            )

    xsd_path = Path(args.xsd) if args.xsd else default_xsd_path()
    preserve = getattr(args, "preserve_source_text", False)
    sha = sha256_bytes(raw_bytes)
    if kind == "law":
        law = McpStatuteReader(keep_raw=False).parse(
            payload,
            fallback_law_id=args.law_id,
            raw_path=input_path.name,
            raw_sha256=sha,
        )
        xml_bytes = StatuteEmitter().emit(law, preserve_source_text=preserve)
    else:
        case = McpCaseReader().parse(
            payload,
            fallback_id=args.case_id,
            raw_path=input_path.name,
            raw_sha256=sha,
            strict_registry=not getattr(args, "allow_unknown", False),
        )
        xml_bytes = CaseEmitter().emit(case, preserve_source_text=preserve)

    errors = validate_xml(xml_bytes, xsd_path) if args.validate else []
    if args.output:
        out_path = Path(args.output)
        write_bytes_atomic(out_path, xml_bytes)
        _print_json({
            "kind": kind,
            "input": str(input_path),
            "akn": str(out_path),
            "bytes": len(xml_bytes),
            "valid": not errors if args.validate else None,
            "errors": errors,
        })
    else:
        sys.stdout.write(xml_bytes.decode("utf-8"))
    return 0 if not errors else 1


def cmd_roundtrip(args: argparse.Namespace) -> int:
    config = _config(args)
    source = getattr(args, "source", "auto")
    strict_registry = not getattr(args, "allow_unknown", False)

    law_ids = list(args.law_id or [])
    case_ids = list(args.case_id or [])
    if args.all:
        law_ids = _discover_law_ids(config, source)
        targets = ["prec", "detc"]
    else:
        targets = [args.target] if case_ids else []
    if not law_ids and not case_ids and not args.all:
        raise Kr2AknError("missing_input", "Pass --law-id, --case-id, or --all.")

    results: list[dict[str, Any]] = []
    ok = True

    parsed_cases: list[tuple[str, str, Any]] = []
    case_index = CaseIndex.from_akn_dir(config.akn_dir())
    for target in targets:
        ids = case_ids or _discover_case_ids(config, target, source)
        for case_id in ids:
            case, _xml_path = _parse_case(
                config,
                target,
                case_id,
                strict_registry=strict_registry,
                source=source,
            )
            parsed_cases.append((target, case_id, case))
            case_index.add_case(case)

    emitter = StatuteEmitter(case_index=case_index)
    for law_id in law_ids:
        law, _report, _xml_path = _parse_law(config, law_id, keep_raw=False, source=source)
        result = roundtrip_law(
            law,
            emitter,
            case_index=case_index,
            strict_model=args.strict_model,
            preserve_source_text=args.preserve_source_text,
        )
        item = result.to_dict()
        item["law_id"] = law_id
        results.append(item)
        ok = ok and result.equal
        if args.strict_model and result.model_differences:
            ok = False
        print(
            f"[roundtrip] act {law_id} {'ok' if result.equal else 'MISMATCH'}"
            + (f": {result.difference}" if result.difference else "")
            + (
                f" ({len(result.model_differences)} model differences)"
                if result.model_differences
                else ""
            ),
            file=sys.stderr,
        )

    case_emitter = CaseEmitter(case_index=case_index)
    for target, case_id, case in parsed_cases:
        result = roundtrip_case(
            case,
            case_emitter,
            case_index=case_index,
            strict_model=args.strict_model,
            preserve_source_text=args.preserve_source_text,
        )
        item = result.to_dict()
        item["target"] = target
        item["case_id"] = case_id
        results.append(item)
        ok = ok and result.equal
        if args.strict_model and result.model_differences:
            ok = False
        print(
            f"[roundtrip] judgment {target}/{case_id} {'ok' if result.equal else 'MISMATCH'}"
            + (f": {result.difference}" if result.difference else "")
            + (
                f" ({len(result.model_differences)} model differences)"
                if result.model_differences
                else ""
            ),
            file=sys.stderr,
        )

    _print_json({"ok": ok, "results": results})
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kr2akn",
        description="Korean statute and case-law to OASIS Akoma Ntoso converter.",
    )
    parser.add_argument("--version", action="version", version=f"kr2akn {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--data-dir", help="Raw data directory (default: KR2AKN_DATA_DIR or ./data)")
        p.add_argument("--out-dir", help="Normalized JSON output directory")
        p.add_argument("--oc", help="law.go.kr OC key (default: LAWGO_OC)")
        p.add_argument("--mcp-url", help="OPEN LAW MCP endpoint URL (default: https://www.law.go.kr/lawmcp)")
        p.add_argument("--delay", type=float, default=1.0, help="Delay between API calls (seconds)")
        p.add_argument("--timeout", type=float, default=60.0, help="HTTP timeout (seconds)")
        p.add_argument("--retries", type=int, default=3, help="HTTP retry count")

    p_fetch = sub.add_parser("fetch", help="Fetch raw statute data from law.go.kr (DRF or OPEN LAW MCP)")
    common(p_fetch)
    p_fetch.add_argument("--source", choices=["drf", "mcp"], default="drf", help="Upstream backend (mcp requires no OC)")
    p_fetch.add_argument("--law-id", action="append", help="Law ID (repeatable)")
    p_fetch.add_argument("--query", action="append", help="Exact Korean law name (repeatable)")
    p_fetch.add_argument("--article", action="append", help="Article to fetch with --source mcp (e.g. 2, 84의2; repeatable)")
    p_fetch.add_argument("--include-annexes", action="store_true", help="Also fetch 별표 entries when --source mcp")
    p_fetch.add_argument("--max-articles", type=int, help="Cap number of articles fetched when --source mcp")
    p_fetch.add_argument("--force", action="store_true", help="Refetch even if a snapshot exists")
    p_fetch.set_defaults(func=cmd_fetch)

    p_parse = sub.add_parser("parse", help="Parse raw statute XML/MCP JSON into normalized JSON + schema report")
    common(p_parse)
    p_parse.add_argument("--source", choices=["auto", "drf", "mcp"], default="auto", help="Input snapshot source")
    p_parse.add_argument("--law-id", action="append", help="Law ID (repeatable)")
    p_parse.add_argument("--all", action="store_true", help="Parse every law under data/raw")
    p_parse.add_argument("--no-raw", action="store_true", help="Do not keep raw field maps in JSON")
    p_parse.set_defaults(func=cmd_parse)

    p_inspect = sub.add_parser("inspect", help="Print schema summaries")
    common(p_inspect)
    p_inspect.add_argument("--source", choices=["auto", "drf", "mcp"], default="auto", help="Input snapshot source")
    p_inspect.add_argument("--law-id", action="append", help="Law ID (repeatable)")
    p_inspect.add_argument("--all", action="store_true", help="Inspect every law under data/raw")
    p_inspect.add_argument("--json", action="store_true", help="Print full JSON report")
    p_inspect.add_argument("--no-raw", action="store_true", help="Do not keep raw field maps in JSON")
    p_inspect.set_defaults(func=cmd_inspect)

    p_pipe = sub.add_parser("pipeline", help="Fetch + parse a list of law IDs")
    common(p_pipe)
    p_pipe.add_argument("--ids", nargs="+", help="Law IDs")
    p_pipe.add_argument("--ids-file", help="File with one law ID per line")
    p_pipe.add_argument("--force", action="store_true", help="Refetch even if a snapshot exists")
    p_pipe.add_argument("--no-raw", action="store_true", help="Do not keep raw field maps in JSON")
    p_pipe.add_argument("--fail-fast", action="store_true", help="Stop at the first failure")
    p_pipe.set_defaults(func=cmd_pipeline)

    p_emit = sub.add_parser("emit", help="Emit AKN act XML from parsed raw law")
    common(p_emit)
    p_emit.add_argument("--source", choices=["auto", "drf", "mcp"], default="auto", help="Input snapshot source")
    p_emit.add_argument("--law-id", action="append", help="Law ID (repeatable)")
    p_emit.add_argument("--all", action="store_true", help="Emit every law under data/raw")
    p_emit.add_argument(
        "--model",
        action="append",
        help="Raw-law model JSON produced by akn2kr (repeatable)",
    )
    p_emit.add_argument("--validate", action="store_true", help="Validate against the OASIS AKN XSD")
    p_emit.add_argument("--xsd", help="Path to akomantoso30.xsd")
    p_emit.add_argument(
        "--preserve-source-text",
        action="store_true",
        help="Store original bylaw/annex text in kr: provenance for exact akn2kr recovery",
    )
    p_emit.set_defaults(func=cmd_emit)

    p_validate = sub.add_parser("validate", help="Validate an AKN XML file against the OASIS XSD")
    common(p_validate)
    p_validate.add_argument("--input", required=True, help="AKN XML file")
    p_validate.add_argument("--xsd", help="Path to akomantoso30.xsd")
    p_validate.set_defaults(func=cmd_validate)

    p_fetch_case = sub.add_parser("fetch-case", help="Fetch raw precedent/Constitutional Court data")
    common(p_fetch_case)
    p_fetch_case.add_argument("--source", choices=["drf", "mcp"], default="drf", help="Upstream backend (mcp requires no OC)")
    p_fetch_case.add_argument("--case-id", action="append", help="Case ID / prec_id (repeatable)")
    p_fetch_case.add_argument("--case-no", action="append", help="Case number for --source mcp (e.g. 2018다248909; repeatable)")
    p_fetch_case.add_argument("--court", help="Court name filter for --source mcp")
    p_fetch_case.add_argument("--target", choices=["prec", "detc"], default="prec")
    p_fetch_case.add_argument("--force", action="store_true", help="Refetch even if a snapshot exists")
    p_fetch_case.set_defaults(func=cmd_fetch_case)

    p_emit_case = sub.add_parser("emit-case", help="Emit AKN judgment XML from a parsed case")
    common(p_emit_case)
    p_emit_case.add_argument("--source", choices=["auto", "drf", "mcp"], default="auto", help="Input snapshot source")
    p_emit_case.add_argument("--case-id", action="append", help="Case ID (repeatable)")
    p_emit_case.add_argument("--target", choices=["prec", "detc"], default="prec")
    p_emit_case.add_argument("--all", action="store_true", help="Emit every case under data/raw/<target>")
    p_emit_case.add_argument(
        "--model",
        action="append",
        help="Raw-case model JSON produced by akn2kr (repeatable)",
    )
    p_emit_case.add_argument("--validate", action="store_true", help="Validate against the OASIS AKN XSD")
    p_emit_case.add_argument("--xsd", help="Path to akomantoso30.xsd")
    p_emit_case.add_argument(
        "--allow-unknown",
        action="store_true",
        help="Allow unknown court/case codes (fallback 127/511). Default is strict.",
    )
    p_emit_case.add_argument(
        "--preserve-source-text",
        action="store_true",
        help="Store original case source text in kr: provenance for exact akn2kr recovery",
    )
    p_emit_case.set_defaults(func=cmd_emit_case)

    p_emit_case_md = sub.add_parser(
        "emit-case-md",
        help="Emit AKN judgment XML from precedent-kr Markdown files (corpus batch)",
    )
    common(p_emit_case_md)
    p_emit_case_md.add_argument(
        "--akn-out-dir",
        "--akn-dir",
        dest="akn_out_dir",
        required=True,
        help="AKN output directory (use a dedicated <data>/akn/prec_md, never <data>/akn)",
    )
    p_emit_case_md.add_argument(
        "--input",
        action="append",
        help="A single .md file (repeatable). Omit to walk the corpus under --data-dir.",
    )
    p_emit_case_md.add_argument("--limit", type=int, help="Convert at most N files")
    p_emit_case_md.add_argument("--case-type", help="Filter by 사건종류 directory (민사, 형사, ...)")
    p_emit_case_md.add_argument("--court-tier", help="Filter by 법원등급 directory (대법원, 하급심, ...)")
    p_emit_case_md.add_argument("--workers", type=int, default=1, help="Parallel worker processes")
    p_emit_case_md.add_argument("--validate", action="store_true", help="Validate against the OASIS AKN XSD")
    p_emit_case_md.add_argument("--xsd", help="Path to akomantoso30.xsd")
    p_emit_case_md.add_argument("--force", action="store_true", help="Re-emit files already recorded in the manifest")
    p_emit_case_md.add_argument(
        "--no-disambiguate",
        action="store_true",
        help="Do not suffix duplicate case identities (two files may then share one FRBR Work URI)",
    )
    p_emit_case_md.add_argument(
        "--preserve-source-text",
        action="store_true",
        help="Store original case source text in kr: provenance for exact akn2kr recovery",
    )
    p_emit_case_md.set_defaults(func=cmd_emit_case_md)

    p_merge = sub.add_parser("merge", help="Merge per-law schema reports")
    common(p_merge)
    p_merge.set_defaults(func=cmd_merge)

    p_treaty = sub.add_parser(
        "treaty",
        help="Convert law.go.kr trty XML files into AKN treaty XML (kor/eng)",
    )
    common(p_treaty)
    p_treaty.add_argument(
        "inputs",
        nargs="*",
        help="law.go.kr trty XML file(s)",
    )
    p_treaty.add_argument(
        "--input",
        dest="input_files",
        action="append",
        help="law.go.kr trty XML file (repeatable)",
    )
    p_treaty.add_argument(
        "--output-dir",
        help="AKN output directory (default: <data-dir>/akn/treaty)",
    )
    p_treaty.set_defaults(func=cmd_treaty)

    p_akn2kr = sub.add_parser(
        "akn2kr",
        help="Decode AKN act/judgment XML into the Korean intermediate model",
    )
    common(p_akn2kr)
    p_akn2kr.add_argument("--input", required=True, help="AKN XML file")
    p_akn2kr.add_argument(
        "--kind",
        choices=["auto", "act", "judgment"],
        default="auto",
        help="Document kind (default: detect from the root child)",
    )
    p_akn2kr.add_argument("--output", help="Write the model JSON here instead of stdout")
    p_akn2kr.set_defaults(func=cmd_akn2kr)

    p_emit_mcp = sub.add_parser(
        "emit-mcp",
        help="Convert a saved OPEN LAW MCP JSON payload (bundle or tool result) to AKN XML",
    )
    common(p_emit_mcp)
    p_emit_mcp.add_argument("--input", required=True, help="MCP JSON file (bundle or JSON-RPC response)")
    p_emit_mcp.add_argument("--output", help="Output AKN XML path (default: stdout)")
    p_emit_mcp.add_argument("--kind", choices=["auto", "law", "precedent"], default="auto")
    p_emit_mcp.add_argument("--law-id", help="Fallback law ID when absent from MCP payload")
    p_emit_mcp.add_argument("--case-id", help="Fallback case ID when absent from MCP payload")
    p_emit_mcp.add_argument("--validate", action="store_true", help="Validate against the OASIS AKN XSD")
    p_emit_mcp.add_argument("--xsd", help="Path to akomantoso30.xsd")
    p_emit_mcp.add_argument("--allow-unknown", action="store_true")
    p_emit_mcp.add_argument("--preserve-source-text", action="store_true")
    p_emit_mcp.set_defaults(func=cmd_emit_mcp)

    p_roundtrip = sub.add_parser(
        "roundtrip",
        help="Check emit → decode → emit canonical equality for laws and cases",
    )
    common(p_roundtrip)
    p_roundtrip.add_argument("--source", choices=["auto", "drf", "mcp"], default="auto", help="Input snapshot source")
    p_roundtrip.add_argument("--law-id", action="append", help="Law ID (repeatable)")
    p_roundtrip.add_argument("--case-id", action="append", help="Case ID (repeatable)")
    p_roundtrip.add_argument("--target", choices=["prec", "detc"], default="prec")
    p_roundtrip.add_argument("--all", action="store_true", help="Check every law and case under data/raw")
    p_roundtrip.add_argument(
        "--allow-unknown",
        action="store_true",
        help="Allow unknown court/case codes (fallback 127/511). Default is strict.",
    )
    p_roundtrip.add_argument(
        "--strict-model",
        action="store_true",
        help="Also compare the decoded model field by field with the parsed model",
    )
    p_roundtrip.add_argument(
        "--preserve-source-text",
        action="store_true",
        help="Emit original source text in kr: provenance for exact model recovery",
    )
    p_roundtrip.set_defaults(func=cmd_roundtrip)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Kr2AknError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
