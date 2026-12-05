"""Client for the MOLEG OPEN LAW MCP endpoint (https://www.law.go.kr/lawmcp).

Uses the public, authentication-free Streamable HTTP JSON-RPC 2.0 endpoint
documented at https://open.law.go.kr/LSO/mcp/mcpConnectGuide.do. Only the
Python standard library is used so no extra runtime dependencies are required.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kr2akn.errors import FetchError, ParseError
from kr2akn.io import sha256_bytes, write_json_atomic
from kr2akn.lawgo.client import LawSearchItem

MCP_URL = "https://www.law.go.kr/lawmcp"
PROTOCOL_VERSION = "2025-03-26"
USER_AGENT = "kr2akn/0.1 (OPEN LAW MCP client)"

_ARTICLE_SPEC_RE = re.compile(
    r"^\s*(?:제\s*)?(\d+)\s*(?:조)?(?:\s*(?:의|-)\s*(\d+))?\s*$"
)
_ANNEX_LABEL_RE = re.compile(r"^별표(?:\s*(\d+(?:\s*의\s*\d+)?))?\s*$")


def parse_article_spec(spec: str | int) -> tuple[int, str | None]:
    """Parse an article specifier such as '2', '제2조', '84-2', or '제84조의2'.

    The OPEN LAW MCP ``get_article`` tool requires ``no`` as an integer and
    ``branch`` as a separate string (passing ``"84-2"`` directly is rejected).
    """
    if isinstance(spec, int) and not isinstance(spec, bool):
        if spec < 0:
            raise ParseError(f"invalid article number: {spec}")
        return spec, None
    text = str(spec or "").strip()
    match = _ARTICLE_SPEC_RE.match(text)
    if not match:
        raise ParseError(
            f"invalid article specifier: {spec!r}",
            "Use forms like '2', '제2조', '84-2', or '제84조의2'.",
        )
    no = int(match.group(1))
    branch = match.group(2)
    return no, branch


def parse_annex_no(label: str) -> str | None:
    """Extract the MCP ``no`` argument from a 별표목록 label like '별표 1의2'."""
    match = _ANNEX_LABEL_RE.match((label or "").strip())
    if not match:
        return None
    raw_no = match.group(1)
    if not raw_no:
        return None
    return re.sub(r"\s+", "", raw_no)


def unwrap_mcp_payload(data: dict[str, Any]) -> dict[str, Any]:
    """Unwrap either a JSON-RPC MCP tool result or an already-unwrapped JSON dict."""
    if not isinstance(data, dict):
        raise ParseError("MCP payload must be a JSON object")
    if "error" in data and data["error"] is not None:
        err = data["error"]
        msg = err.get("message") if isinstance(err, dict) else str(err)
        code = err.get("code") if isinstance(err, dict) else None
        raise ParseError(f"MCP error{f' ({code})' if code is not None else ''}: {msg}")

    if "result" in data and isinstance(data["result"], dict):
        result = data["result"]
        if result.get("isError"):
            content = result.get("content") or []
            detail = " ".join(
                item.get("text", "")
                for item in content
                if isinstance(item, dict) and item.get("type") == "text"
            ).strip()
            raise ParseError(f"MCP tool returned error: {detail or result}")
        content = result.get("content")
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    text = item.get("text", "")
                    try:
                        parsed = json.loads(text)
                    except json.JSONDecodeError as exc:
                        raise ParseError(f"MCP text content is not valid JSON: {exc}") from exc
                    if isinstance(parsed, dict):
                        return parsed
                    raise ParseError("MCP text content did not decode to a JSON object")
        return result

    return data


def _parse_sse_json(raw_text: str) -> dict[str, Any]:
    """Extract the JSON-RPC response object from an SSE event stream."""
    data_lines: list[str] = []
    last_obj: dict[str, Any] | None = None
    for line in raw_text.splitlines():
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
        elif not line.strip() and data_lines:
            chunk = "\n".join(data_lines).strip()
            data_lines.clear()
            if chunk and chunk != "[DONE]":
                obj = json.loads(chunk)
                if isinstance(obj, dict):
                    last_obj = obj
    if data_lines:
        chunk = "\n".join(data_lines).strip()
        if chunk and chunk != "[DONE]":
            obj = json.loads(chunk)
            if isinstance(obj, dict):
                last_obj = obj
    if last_obj is None:
        raise FetchError("MCP SSE response contained no JSON-RPC payload")
    return last_obj


@dataclass(frozen=True)
class McpServerInfo:
    name: str
    version: str
    protocol_version: str


class LawMcpClient:
    """Stateless HTTP JSON-RPC 2.0 client for https://www.law.go.kr/lawmcp."""

    def __init__(
        self,
        endpoint: str = MCP_URL,
        *,
        timeout: float = 60.0,
        retries: int = 3,
        delay: float = 0.25,
    ) -> None:
        self.endpoint = (endpoint or MCP_URL).strip()
        self.timeout = timeout
        self.retries = max(1, retries)
        self.delay = max(0.0, delay)
        self._req_id = 0

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": method,
            "params": params or {},
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        last_error: Exception | None = None
        for attempt in range(self.retries):
            try:
                req = urllib.request.Request(
                    self.endpoint,
                    data=body,
                    method="POST",
                    headers={
                        "Content-Type": "application/json",
                        "Accept": "application/json, text/event-stream",
                        "User-Agent": USER_AGENT,
                    },
                )
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                    ctype = (resp.headers.get("Content-Type") or "").lower()
                if "text/event-stream" in ctype or raw.lstrip().startswith("event:") or raw.lstrip().startswith("data:"):
                    return _parse_sse_json(raw)
                decoded = json.loads(raw)
                if not isinstance(decoded, dict):
                    raise FetchError("MCP response was not a JSON object")
                return decoded
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt + 1 < self.retries:
                    time.sleep(min(2 ** attempt, 8) + self.delay)
        raise FetchError(
            f"OPEN LAW MCP request failed after {self.retries} attempts: {last_error}",
            f"Check network access to {self.endpoint}.",
        )

    # ------------------------------------------------------------ MCP methods
    def initialize(self) -> McpServerInfo:
        resp = self._rpc(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "kr2akn", "version": "0.1.0"},
            },
        )
        res = unwrap_mcp_payload(resp)
        info = res.get("serverInfo") or {}
        return McpServerInfo(
            name=str(info.get("name") or ""),
            version=str(info.get("version") or ""),
            protocol_version=str(res.get("protocolVersion") or PROTOCOL_VERSION),
        )

    def list_tools(self) -> list[dict[str, Any]]:
        resp = self._rpc("tools/list", {})
        res = unwrap_mcp_payload(resp)
        tools = res.get("tools") or []
        return [t for t in tools if isinstance(t, dict)]

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = {k: v for k, v in (arguments or {}).items() if v is not None}
        resp = self._rpc("tools/call", {"name": name, "arguments": args})
        return unwrap_mcp_payload(resp)

    # --------------------------------------------------------- statute tools
    def search_laws(
        self,
        query: str,
        *,
        display: int = 20,
        page: int = 1,
        include_history: bool = False,
    ) -> list[LawSearchItem]:
        data = self.call_tool(
            "search_law_name",
            {
                "query": query,
                "display": display,
                "page": page,
                "include_history": include_history,
            },
        )
        items: list[LawSearchItem] = []
        for row in data.get("결과") or []:
            if not isinstance(row, dict):
                continue
            name = (row.get("법령명") or "").strip()
            mst = (row.get("MST") or "").strip()
            if not name or not mst:
                continue
            items.append(
                LawSearchItem(
                    law_id=mst,  # resolved to 법령ID by find_exact_law when needed
                    name=name,
                    law_type=(row.get("법령구분") or "").strip() or None,
                    serial_no=mst,
                    promulgation_date=(row.get("공포일자") or "").strip() or None,
                    effective_date=(row.get("시행일자") or "").strip() or None,
                    detail_link=None,
                )
            )
        return items

    def get_law_info(
        self,
        *,
        law_id: str | None = None,
        law_name: str | None = None,
        mst: str | None = None,
    ) -> dict[str, Any]:
        return self.call_tool(
            "get_law_info",
            {"law_id": law_id, "law_name": law_name, "mst": mst},
        )

    def find_exact_law(self, name: str) -> LawSearchItem:
        try:
            info = self.get_law_info(law_name=name)
            resolved_name = (info.get("법령명") or "").strip()
            resolved_id = (info.get("법령ID") or "").strip()
            current = info.get("현행_시행본") or {}
            if resolved_id and resolved_name == name:
                return LawSearchItem(
                    law_id=resolved_id,
                    name=resolved_name,
                    law_type=(info.get("법종구분") or "").strip() or None,
                    serial_no=(current.get("mst") or "").strip() or None,
                    promulgation_date=(current.get("공포일자") or "").strip() or None,
                    effective_date=(current.get("시행일자") or "").strip() or None,
                    detail_link=(info.get("출처") or "").strip() or None,
                )
        except ParseError:
            pass

        items = self.search_laws(name, display=50)
        exact = [item for item in items if item.name == name]
        if not exact:
            raise FetchError(
                f"no exact law named {name!r}",
                "Check the official Korean law name or use --law-id.",
            )
        exact.sort(key=lambda item: (item.law_type != "법률", item.law_id))
        chosen = exact[0]
        if chosen.serial_no:
            info = self.get_law_info(mst=chosen.serial_no)
            resolved_id = (info.get("법령ID") or "").strip()
            if resolved_id:
                return LawSearchItem(
                    law_id=resolved_id,
                    name=chosen.name,
                    law_type=chosen.law_type,
                    serial_no=chosen.serial_no,
                    promulgation_date=chosen.promulgation_date,
                    effective_date=chosen.effective_date,
                    detail_link=(info.get("출처") or "").strip() or None,
                )
        return chosen

    def get_structure(
        self,
        *,
        law_id: str | None = None,
        law_name: str | None = None,
        mst: str | None = None,
        ef_yd: str | None = None,
    ) -> dict[str, Any]:
        return self.call_tool(
            "get_structure",
            {"law_id": law_id, "law_name": law_name, "mst": mst, "ef_yd": ef_yd},
        )

    def get_article_list(
        self,
        *,
        law_id: str | None = None,
        law_name: str | None = None,
        mst: str | None = None,
        ef_yd: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        return self.call_tool(
            "get_article_list",
            {
                "law_id": law_id,
                "law_name": law_name,
                "mst": mst,
                "ef_yd": ef_yd,
                "offset": offset,
                "limit": limit,
            },
        )

    def get_article(
        self,
        no: int,
        branch: str | None = None,
        *,
        law_id: str | None = None,
        law_name: str | None = None,
        mst: str | None = None,
        ef_yd: str | None = None,
    ) -> dict[str, Any]:
        return self.call_tool(
            "get_article",
            {
                "law_id": law_id,
                "law_name": law_name,
                "mst": mst,
                "ef_yd": ef_yd,
                "no": int(no),
                "branch": branch,
            },
        )

    def get_law_as_of_date(
        self,
        date: str,
        *,
        law_id: str | None = None,
        law_name: str | None = None,
        mst: str | None = None,
        no: str | None = None,
        branch: str | None = None,
    ) -> dict[str, Any]:
        return self.call_tool(
            "get_law_as_of_date",
            {
                "date": date,
                "law_id": law_id,
                "law_name": law_name,
                "mst": mst,
                "no": no,
                "branch": branch,
            },
        )

    def get_attached_form(
        self,
        *,
        law_id: str | None = None,
        law_name: str | None = None,
        mst: str | None = None,
        ef_yd: str | None = None,
        no: str | None = None,
        query: str | None = None,
    ) -> dict[str, Any]:
        return self.call_tool(
            "get_attached_form",
            {
                "law_id": law_id,
                "law_name": law_name,
                "mst": mst,
                "ef_yd": ef_yd,
                "no": no,
                "query": query,
            },
        )

    # ------------------------------------------------------- precedent tools
    def search_precedents(
        self,
        query: str | None = None,
        *,
        full_text: bool | None = None,
        case_no: str | None = None,
        court: str | None = None,
        ref_law: str | None = None,
        cites: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        page: int = 1,
        display: int = 20,
    ) -> list[dict[str, Any]]:
        data = self.call_tool(
            "search_precedent",
            {
                "query": query,
                "full_text": full_text,
                "case_no": case_no,
                "court": court,
                "ref_law": ref_law,
                "cites": cites,
                "date_from": date_from,
                "date_to": date_to,
                "page": page,
                "display": display,
            },
        )
        return [row for row in (data.get("결과") or []) if isinstance(row, dict)]

    def get_precedent(
        self,
        *,
        prec_id: str | None = None,
        case_no: str | None = None,
        court: str | None = None,
        offset: int = 0,
        fetch_all: bool = True,
    ) -> dict[str, Any]:
        if not prec_id and not case_no:
            raise FetchError("prec_id or case_no is required")

        first = self.call_tool(
            "get_precedent",
            {"prec_id": prec_id, "case_no": case_no, "court": court, "offset": offset},
        )
        if not fetch_all:
            return first

        merged = dict(first)
        chunks = [first.get("판례내용") or ""]
        trunc = first.get("판례내용_잘림")
        resolved_id = str(first.get("prec_id") or prec_id or "")
        seen_offsets = {int(offset)}

        while isinstance(trunc, dict) and trunc.get("다음_offset") is not None:
            next_offset = int(trunc["다음_offset"])
            if next_offset in seen_offsets or next_offset <= max(seen_offsets):
                break
            seen_offsets.add(next_offset)
            if self.delay:
                time.sleep(self.delay)
            page = self.call_tool(
                "get_precedent",
                {
                    "prec_id": resolved_id or None,
                    "case_no": None if resolved_id else case_no,
                    "court": court,
                    "offset": next_offset,
                },
            )
            chunk = page.get("판례내용") or ""
            if chunk:
                chunks.append(chunk)
            trunc = page.get("판례내용_잘림")

        merged["판례내용"] = "\n".join(part for part in chunks if part)
        merged.pop("판례내용_잘림", None)
        return merged

    # ------------------------------------------------------- bundle helpers
    def fetch_statute_bundle(
        self,
        *,
        law_id: str | None = None,
        law_name: str | None = None,
        mst: str | None = None,
        ef_yd: str | None = None,
        articles: list[str] | None = None,
        include_annexes: bool = False,
        max_articles: int | None = None,
    ) -> dict[str, Any]:
        if not any((law_id, law_name, mst)):
            raise FetchError("law_id, law_name, or mst is required")

        info = self.get_law_info(law_id=law_id, law_name=law_name, mst=mst)
        resolved_id = str(info.get("법령ID") or law_id or "")
        current = info.get("현행_시행본") or {}
        eff_mst = mst or (str(current["mst"]) if current.get("mst") else None)
        eff_yd = ef_yd or (str(current["ef_yd"]) if current.get("ef_yd") else None)
        target_kwargs: dict[str, Any] = {}
        if eff_mst and eff_yd:
            target_kwargs = {"mst": eff_mst, "ef_yd": eff_yd}
        elif resolved_id:
            target_kwargs = {"law_id": resolved_id}
        else:
            target_kwargs = {"law_name": info.get("법령명") or law_name}

        try:
            structure = self.get_structure(**target_kwargs)
        except (FetchError, ParseError):
            structure = {}

        fetched_articles: list[dict[str, Any]] = []
        if articles:
            specs = [parse_article_spec(spec) for spec in articles]
        else:
            specs = []
            offset = 0
            limit = 100
            while True:
                if self.delay and offset > 0:
                    time.sleep(self.delay)
                toc = self.get_article_list(offset=offset, limit=limit, **target_kwargs)
                rows = toc.get("조문목록") or []
                if not rows:
                    break
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    label = (row.get("조문") or "").strip()
                    if not label:
                        continue
                    try:
                        specs.append(parse_article_spec(label))
                    except ParseError:
                        continue
                    if max_articles is not None and len(specs) >= max_articles:
                        break
                if max_articles is not None and len(specs) >= max_articles:
                    break
                total = int(toc.get("조문수") or 0)
                offset += len(rows)
                if (total and offset >= total) or len(rows) < limit:
                    break

        if max_articles is not None:
            specs = specs[:max_articles]

        for idx, (no, branch) in enumerate(specs):
            if idx and self.delay:
                time.sleep(self.delay)
            try:
                art = self.get_article(no, branch, **target_kwargs)
                fetched_articles.append(art)
            except ParseError:
                # Some TOC entries (e.g. deleted articles or preamble markers)
                # may not have retrievable article bodies.
                continue

        fetched_annexes: list[dict[str, Any]] = []
        if include_annexes:
            if self.delay:
                time.sleep(self.delay)
            annex_index = self.get_attached_form(**target_kwargs)
            annex_nos: list[str] = []
            seen_nos: set[str] = set()
            for entry in annex_index.get("별표목록") or []:
                if not isinstance(entry, dict):
                    continue
                no = parse_annex_no(entry.get("별표") or "")
                if no and no not in seen_nos:
                    seen_nos.add(no)
                    annex_nos.append(no)
            for idx, no in enumerate(annex_nos):
                if idx and self.delay:
                    time.sleep(self.delay)
                res = self.get_attached_form(no=no, **target_kwargs)
                for item in res.get("별표") or []:
                    if isinstance(item, dict):
                        fetched_annexes.append(item)

        return {
            "schema_version": "kr2akn.mcp-law.v1",
            "endpoint": self.endpoint,
            "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "info": info,
            "structure": structure,
            "articles": fetched_articles,
            "annexes": fetched_annexes,
        }

    def fetch_and_save_law(
        self,
        law_id: str | None,
        raw_dir: Path,
        *,
        law_name: str | None = None,
        mst: str | None = None,
        ef_yd: str | None = None,
        articles: list[str] | None = None,
        include_annexes: bool = False,
        max_articles: int | None = None,
        force: bool = False,
        timestamp: str | None = None,
    ) -> Path:
        if not force:
            existing = sorted(
                (p for p in raw_dir.glob("*/response.json") if p.is_file()),
                key=lambda p: p.parent.name,
            )
            if existing:
                return existing[-1].parent

        bundle = self.fetch_statute_bundle(
            law_id=law_id,
            law_name=law_name,
            mst=mst,
            ef_yd=ef_yd,
            articles=articles,
            include_annexes=include_annexes,
            max_articles=max_articles,
        )
        resolved_id = str((bundle.get("info") or {}).get("법령ID") or law_id or "")
        ts = timestamp or dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d_%H%M%SZ")
        snapshot_dir = raw_dir / ts
        response_path = snapshot_dir / "response.json"
        write_json_atomic(response_path, bundle)
        raw_bytes = response_path.read_bytes()
        meta = {
            "law_id": resolved_id,
            "source": "law.go.kr/lawmcp",
            "schema_version": "kr2akn.mcp-law.v1",
            "endpoint": self.endpoint,
            "type": "JSON",
            "article_count": len(bundle.get("articles") or []),
            "annex_count": len(bundle.get("annexes") or []),
            "fetched_at": bundle["fetched_at"],
            "bytes": len(raw_bytes),
            "sha256": sha256_bytes(raw_bytes),
        }
        write_json_atomic(snapshot_dir / "meta.json", meta)
        return snapshot_dir

    def fetch_and_save_precedent(
        self,
        raw_dir: Path,
        *,
        prec_id: str | None = None,
        case_no: str | None = None,
        court: str | None = None,
        force: bool = False,
        timestamp: str | None = None,
    ) -> tuple[str, Path]:
        if not force and prec_id:
            existing = sorted(
                (p for p in raw_dir.glob("*/response.json") if p.is_file()),
                key=lambda p: p.parent.name,
            )
            if existing:
                return prec_id, existing[-1].parent

        precedent = self.get_precedent(
            prec_id=prec_id,
            case_no=case_no,
            court=court,
            fetch_all=True,
        )
        resolved_id = str(precedent.get("prec_id") or prec_id or case_no or "unknown")
        fetched_at = dt.datetime.now(dt.timezone.utc).isoformat()
        bundle = {
            "schema_version": "kr2akn.mcp-prec.v1",
            "endpoint": self.endpoint,
            "fetched_at": fetched_at,
            "precedent": precedent,
        }
        ts = timestamp or dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d_%H%M%SZ")
        target_dir = raw_dir if raw_dir.name == resolved_id else raw_dir / resolved_id
        if not force:
            existing = sorted(
                (p for p in target_dir.glob("*/response.json") if p.is_file()),
                key=lambda p: p.parent.name,
            )
            if existing:
                return resolved_id, existing[-1].parent

        snapshot_dir = target_dir / ts
        response_path = snapshot_dir / "response.json"
        write_json_atomic(response_path, bundle)
        raw_bytes = response_path.read_bytes()
        meta = {
            "case_id": resolved_id,
            "case_no": precedent.get("사건번호"),
            "target": "prec",
            "source": "law.go.kr/lawmcp",
            "schema_version": "kr2akn.mcp-prec.v1",
            "endpoint": self.endpoint,
            "type": "JSON",
            "fetched_at": fetched_at,
            "bytes": len(raw_bytes),
            "sha256": sha256_bytes(raw_bytes),
        }
        write_json_atomic(snapshot_dir / "meta.json", meta)
        return resolved_id, snapshot_dir
