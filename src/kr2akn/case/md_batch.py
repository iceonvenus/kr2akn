"""Batch export of precedent-kr Markdown judgments to AKN ``judgment`` XML.

This is the corpus-scale counterpart of ``emit-case``: it walks a
precedent-kr checkout, converts every file, validates each document, and
writes one ``<판례일련번호>.akn.xml`` per case.

Design constraints:

* **Resume.** Every finished case appends one manifest line. A rerun skips
  cases already recorded as ``ok``, so an interrupted batch continues where
  it stopped. ``--force`` re-emits everything.
* **Isolation.** Output goes to a dedicated directory (``akn/prec_md``).
  The runner refuses ``akn/`` itself and any directory that already holds
  AKN files, so the statute corpus is never overwritten.
* **Determinism.** The manifest records the selected file order.
* **Unique eIds.** Every emitted document is checked for duplicate ``eId``
  attributes before it is written; a duplicate is a per-file failure, never
  a warning.
* **XSD.** ``--validate`` validates each document against the OASIS AKN
  schema, using one shared compiled schema per worker.
"""

from __future__ import annotations

import json
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from kr2akn.case.caseno import build_document_identity
from kr2akn.case.emit import CaseEmitter
from kr2akn.case.md_reader import MarkdownCaseReader, fallback_id_from_path, iter_case_files
from kr2akn.errors import Kr2AknError, ParseError
from kr2akn.io import write_bytes_atomic
from kr2akn.validate.xsd import default_xsd_path

MANIFEST_NAME = "manifest.jsonl"
DUPLICATE_EID_ERROR = "duplicate_eid"


def _duplicate_eids(xml_bytes: bytes) -> list[str]:
    """Return eIds that appear more than once in one document."""
    seen: dict[str, int] = {}
    for match in re.finditer(rb'\beId="([^"]+)"', xml_bytes):
        eid = match.group(1).decode("utf-8", "replace")
        seen[eid] = seen.get(eid, 0) + 1
    return sorted(eid for eid, count in seen.items() if count > 1)


def guard_output_dir(out_dir: Path) -> None:
    """Refuse to write into the statute AKN tree.

    Statute AKN files are ``<data>/akn/<law_id>.akn.xml``; judgments must go
    to a dedicated sub-directory such as ``<data>/akn/prec_md``. Passing
    ``<data>/akn`` itself, or an existing statute file's directory, is
    rejected before any file is touched so the statute corpus can never be
    overwritten.
    """
    out_dir = out_dir.resolve()
    if out_dir.name == "akn":
        raise Kr2AknError(
            "unsafe_output_dir",
            f"refusing to write judgments into the statute AKN directory: {out_dir}",
            "Pass --out-dir <data>/akn/prec_md (a dedicated sub-directory).",
        )
    # A target that already contains statute AKN is also off-limits — unless it
    # is our own previous run (identified by the resume manifest), which is the
    # normal case when re-running with --workers after a partial batch.
    if out_dir.is_dir() and any(out_dir.glob("*.akn.xml")):
        if not (out_dir / MANIFEST_NAME).is_file():
            raise Kr2AknError(
                "unsafe_output_dir",
                f"output directory already contains AKN files: {out_dir}",
                "Choose an empty dedicated directory such as <data>/akn/prec_md.",
            )


@dataclass
class BatchOptions:
    source_dir: Path
    out_dir: Path
    limit: Optional[int] = None
    workers: int = 1
    validate: bool = False
    force: bool = False
    case_type: Optional[str] = None
    court_tier: Optional[str] = None
    xsd: Optional[Path] = None
    preserve_source_text: bool = False
    case_ids: tuple[str, ...] = ()
    disambiguate: bool = True


@dataclass
class BatchResult:
    total: int = 0
    ok: int = 0
    failed: int = 0
    skipped: int = 0
    bytes: int = 0
    validated: int = 0
    validation_failures: int = 0
    duplicate_eid: int = 0
    error_kinds: dict[str, int] = field(default_factory=dict)
    failures: list[dict[str, Any]] = field(default_factory=list)
    case_header_collisions: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "ok": self.ok,
            "failed": self.failed,
            "skipped": self.skipped,
            "bytes": self.bytes,
            "validated": self.validated,
            "validation_failures": self.validation_failures,
            "duplicate_eid": self.duplicate_eid,
            "case_header_collisions": self.case_header_collisions,
            "error_kinds": dict(sorted(self.error_kinds.items())),
            "failures": self.failures,
        }


def _error_kind(exc: BaseException) -> str:
    if isinstance(exc, ParseError):
        message = str(exc)
        for token, kind in (
            ("unknown court", "unknown_court"),
            ("unknown case code", "unknown_case_code"),
            ("cannot parse case number", "case_no_unparseable"),
            ("case serial out of range", "serial_out_of_range"),
            ("case year out of range", "case_year_out_of_range"),
            ("사건번호 not found", "missing_case_no"),
            ("case ID not found", "missing_case_id"),
        ):
            if token in message:
                return kind
        return "parse_error"
    if isinstance(exc, Kr2AknError):
        return exc.code
    return type(exc).__name__


def _select_files(options: BatchOptions) -> list[Path]:
    root = options.source_dir
    files = list(iter_case_files(root))
    if options.case_type:
        wanted = options.case_type.strip()
        files = [p for p in files if wanted in p.relative_to(root).parts]
    if options.court_tier:
        wanted = options.court_tier.strip()
        files = [p for p in files if wanted in p.relative_to(root).parts]
    if options.case_ids:
        wanted = set(options.case_ids)
        files = [
            p
            for p in files
            if p.stem.rsplit("_", 1)[-1] in wanted or p.stem in wanted
        ]
    if options.limit is not None:
        files = files[: options.limit]
    return files


def _peek_frontmatter(path: Path) -> dict[str, str]:
    """Read only the frontmatter of a file (cheap pre-pass)."""
    from kr2akn.case.frontmatter import split_markdown

    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    fields, _body = split_markdown(text)
    return fields


def identity_suffixes(files: Iterable[Path]) -> dict[str, str]:
    """Return ``path -> identitySuffix`` for files that share a case identity.

    The packed identity is ``serial|court|year``. Two files with different
    case numbers never collide; two files with the *same* case number do
    (``93므621(본소), 638(반소)`` appears twice in precedent-kr). Every file in
    a colliding group receives ``s{판례일련번호}`` as its suffix, which is
    stable across runs and independent of traversal order.
    """
    from kr2akn.case.md_reader import KEY_ID, normalize_case_no

    groups: dict[str, list[tuple[Path, str]]] = {}
    for path in files:
        fields = _peek_frontmatter(path)
        case_no = normalize_case_no(fields.get("사건번호"))
        case_id = (fields.get(KEY_ID) or "").strip() or fallback_id_from_path(path) or ""
        if not case_no or not case_id:
            continue
        groups.setdefault(case_no, []).append((path, case_id))
    suffixes: dict[str, str] = {}
    for members in groups.values():
        if len(members) < 2:
            continue
        for path, case_id in members:
            suffixes[str(path)] = f"s{case_id}"
    return suffixes


def _read_manifest(path: Path) -> dict[str, dict[str, Any]]:
    """Return ``path -> last record`` for resume.

    The manifest is append-only, so a retried file appears more than once;
    the last record wins.
    """
    done: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return done
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        key = record.get("path")
        if key:
            done[str(key)] = record
    return done


def _path_key(path: Path) -> str:
    return str(path)


class _Validator:
    """Compile the schema once per process (lxml schemas are not picklable)."""

    _schema = None
    _path: Optional[Path] = None

    @classmethod
    def errors(cls, xml_bytes: bytes, xsd: Optional[Path]) -> list[str]:
        # validate_xml re-parses the schema on every call; compile once here.
        if cls._schema is None or cls._path != xsd:
            from lxml import etree

            path = Path(xsd) if xsd else default_xsd_path()
            if not path.exists():
                return [f"schema_not_found: {path}"]
            cls._schema = etree.XMLSchema(etree.parse(str(path)))
            cls._path = path
        from lxml import etree

        try:
            document = etree.fromstring(xml_bytes)
        except etree.XMLSyntaxError as exc:
            return [f"xml_syntax: {exc}"]
        if cls._schema.validate(document):
            return []
        return [f"line {error.line}: {error.message}" for error in cls._schema.error_log]


def _process_one(task: tuple[str, Optional[str], bool]) -> dict[str, Any]:
    """Worker: convert one Markdown file. Never raises."""
    path_str, suffix, preserve_source_text = task
    path = Path(path_str)
    started = time.time()
    record: dict[str, Any] = {"path": path_str}
    try:
        reader = MarkdownCaseReader()
        case_id = fallback_id_from_path(path)
        case = reader.parse_file(path, fallback_id=case_id, strict_registry=True)
        if suffix:
            case.meta.extra["identitySuffix"] = suffix
        record["case_id"] = case.meta.case_id
        record["case_no"] = case.meta.case_no
        record["court"] = case.meta.court
        record["case_type"] = case.meta.case_type
        record["sections"] = len(case.sections)
        record["refs"] = len(case.refs)
        xml_bytes = CaseEmitter().emit(case, preserve_source_text=preserve_source_text)
        if not xml_bytes:
            raise ParseError("empty emission")
        duplicates = _duplicate_eids(xml_bytes)
        if duplicates:
            record.update(
                status="failed",
                error=DUPLICATE_EID_ERROR,
                detail=duplicates[:5],
            )
            return record
        record["case_header"] = build_document_identity(case.case_header, case)
        record["bytes"] = len(xml_bytes)
        record["_xml"] = xml_bytes
    except Kr2AknError as exc:
        record.update(status="failed", error=_error_kind(exc), detail=str(exc))
    except Exception as exc:  # noqa: BLE001 - a batch must not die on one file
        record.update(status="failed", error=type(exc).__name__, detail=str(exc))
    record["elapsed"] = round(time.time() - started, 3)
    return record


def _process_and_write(
    task: tuple[str, Optional[str], bool],
    out_dir_str: str,
    validate: bool,
    xsd_str: Optional[str],
    force: bool,
) -> dict[str, Any]:
    """Worker: convert, validate, and atomically write one file."""
    out_dir = Path(out_dir_str)
    record = _process_one(task)
    if record.get("status") == "failed":
        return record
    case_id = record["case_id"]
    out_path = out_dir / f"{case_id}.akn.xml"
    xml_bytes = record.pop("_xml")
    if out_path.exists() and not force:
        # The manifest already recorded this file as ok and `run_batch` only
        # schedules it again when it is missing from the manifest (for example
        # after a partial write). Trust the manifest, keep the bytes on disk.
        existing = out_path.read_bytes()
        if validate:
            errors = _Validator.errors(existing, Path(xsd_str) if xsd_str else None)
            record["validation_errors"] = errors
            if errors:
                record.update(status="failed", error="xsd_invalid", detail=errors[:3])
                return record
        record.update(status="ok", akn=str(out_path), bytes=len(existing), resumed=True)
        return record
    if validate:
        errors = _Validator.errors(xml_bytes, Path(xsd_str) if xsd_str else None)
        record["validation_errors"] = errors
        if errors:
            record.update(status="failed", error="xsd_invalid", detail=errors[:3])
            return record
    write_bytes_atomic(out_path, xml_bytes)
    record.update(status="ok", akn=str(out_path), bytes=len(xml_bytes))
    return record


def run_batch(
    options: BatchOptions,
    *,
    progress: Optional[Callable[[int, int], None]] = None,
) -> BatchResult:
    guard_output_dir(options.out_dir)
    options.out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = options.out_dir / MANIFEST_NAME

    files = _select_files(options)
    done = {} if options.force else _read_manifest(manifest_path)
    result = BatchResult(total=len(files))

    resolved: list[Path] = []
    skipped = 0
    for path in files:
        previous = done.get(_path_key(path))
        if previous is not None and previous.get("status") == "ok":
            skipped += 1
            continue
        resolved.append(path)
    result.skipped = skipped

    # Two precedent-kr files may share a case number; give every such file a
    # stable identity suffix before conversion so their FRBR Work URIs differ.
    suffixes = identity_suffixes(files) if options.disambiguate else {}
    tasks = [
        (str(path), suffixes.get(str(path)), options.preserve_source_text)
        for path in resolved
    ]
    write_mode = options.workers <= 1
    case_headers: dict[str, set[str]] = {}

    def consume(record: dict[str, Any]) -> None:
        manifest_line = {key: value for key, value in record.items() if not key.startswith("_")}
        with manifest_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(manifest_line, ensure_ascii=False) + "\n")
        header = record.get("case_header")
        case_id = record.get("case_id")
        if record.get("status") == "ok":
            result.ok += 1
            result.bytes += int(record.get("bytes") or 0)
            if record.get("validation_errors") == []:
                result.validated += 1
            if header and case_id:
                case_headers.setdefault(str(header), set()).add(str(case_id))
        else:
            result.failed += 1
            kind = str(record.get("error") or "unknown")
            result.error_kinds[kind] = result.error_kinds.get(kind, 0) + 1
            if kind == DUPLICATE_EID_ERROR:
                result.duplicate_eid += 1
            if kind == "xsd_invalid":
                result.validation_failures += 1
            if len(result.failures) < 500:
                result.failures.append({
                    "path": record.get("path"),
                    "case_id": case_id,
                    "error": kind,
                    "detail": record.get("detail"),
                })
        if progress is not None:
            progress(result.ok + result.failed + result.skipped, result.total)

    def finalize() -> BatchResult:
        result.case_header_collisions = sum(
            1 for case_ids in case_headers.values() if len(case_ids) > 1
        )
        return result

    if write_mode:
        for task in tasks:
            record = _process_and_write(
                task,
                str(options.out_dir),
                options.validate,
                str(options.xsd) if options.xsd else None,
                options.force,
            )
            consume(record)
        return finalize()

    with ProcessPoolExecutor(max_workers=options.workers) as pool:
        futures = [
            pool.submit(
                _process_and_write,
                task,
                str(options.out_dir),
                options.validate,
                str(options.xsd) if options.xsd else None,
                options.force,
            )
            for task in tasks
        ]
        for future in as_completed(futures):
            try:
                record = future.result()
            except Exception as exc:  # noqa: BLE001 - pool-level failure
                record = {"status": "failed", "error": type(exc).__name__, "detail": str(exc)}
            consume(record)
    return finalize()


def iter_emitted(out_dir: Path) -> Iterable[Path]:
    yield from sorted(out_dir.glob("*.akn.xml"))


def summarize_manifest(path: Path) -> dict[str, Any]:
    """Aggregate a manifest without touching the emitted files."""
    counts: dict[str, int] = {}
    total_bytes = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        status = str(record.get("status"))
        counts[status] = counts.get(status, 0) + 1
        if status == "ok":
            total_bytes += int(record.get("bytes") or 0)
    return {"status_counts": counts, "bytes": total_bytes}


def main_argv(argv: Optional[list[str]] = None) -> int:
    """Small standalone entry point used by ``python -m kr2akn.case.md_batch``."""
    import argparse

    parser = argparse.ArgumentParser(description="precedent-kr Markdown -> AKN judgment XML")
    parser.add_argument("--data-dir", required=True, help="precedent-kr checkout")
    parser.add_argument("--out-dir", required=True, help="output directory (e.g. data/akn/prec_md)")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--case-type")
    parser.add_argument("--court-tier")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    options = BatchOptions(
        source_dir=Path(args.data_dir),
        out_dir=Path(args.out_dir),
        limit=args.limit,
        workers=max(1, args.workers),
        validate=args.validate,
        force=args.force,
        case_type=args.case_type,
        court_tier=args.court_tier,
    )

    def progress(done: int, total: int) -> None:
        if done % 500 == 0 or done == total:
            print(f"[md-batch] {done}/{total}", file=sys.stderr)

    result = run_batch(options, progress=progress)
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    return 0 if result.failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main_argv())
