"""Minimal client for the Korean Law Open Data API (law.go.kr DRF).

Only the two endpoints needed by the frontend are implemented:
  - lawSearch.do  (find a law by name)
  - lawService.do (fetch the full raw XML for one law)

The client stores the OC key only in memory. It is never written to meta.json
or to the raw response directory.
"""

from __future__ import annotations

import datetime as dt
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from kr2akn.errors import FetchError
from kr2akn.io import sha256_bytes, write_bytes_atomic, write_json_atomic
from kr2akn.normalize import parse_date

SEARCH_URL = "https://www.law.go.kr/DRF/lawSearch.do"
SERVICE_URL = "https://www.law.go.kr/DRF/lawService.do"
USER_AGENT = "kr2akn/0.1 (raw statute ingestion)"


@dataclass(frozen=True)
class LawSearchItem:
    law_id: str
    name: str
    law_type: str | None = None
    serial_no: str | None = None
    promulgation_date: str | None = None
    effective_date: str | None = None
    detail_link: str | None = None


@dataclass(frozen=True)
class TreatySearchItem:
    """One ``lawSearch.do?target=trty`` result.

    Implements a small mapping interface alongside dataclass attributes so
    callers can use either ``item.treaty_id`` or ``item["treaty_id"]``.
    """

    treaty_id: str
    title_ko: str = ""
    title_en: str | None = None
    treaty_no: str | None = None
    treaty_type: str | None = None
    effective_date: str | None = None
    signed_date: str | None = None
    detail_link: str | None = None
    raw: dict[str, str] = field(default_factory=dict)

    def __getitem__(self, key: str) -> Any:
        if key in self.raw:
            return self.raw[key]
        return getattr(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self[key]
        except (AttributeError, KeyError):
            return default


def _local_name(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _first_value(values: dict[str, str], *names: str) -> str | None:
    for name in names:
        value = (values.get(name) or "").strip()
        if value:
            return value
    return None


def _normalize_treaty_type(value: str | None) -> str | None:
    if not value:
        return None
    lowered = value.strip().lower()
    if "양자" in value or "bilateral" in lowered:
        return "bilateral"
    if "다자" in value or "multilateral" in lowered:
        return "multilateral"
    return value.strip() or None


def _treaty_node_values(node: ET.Element) -> dict[str, str]:
    """Flatten a treaty node into a tag → text map."""
    values: dict[str, str] = {}
    for child in node.iter():
        if child is node:
            continue
        tag = _local_name(child.tag)
        text = " ".join("".join(child.itertext()).split())
        if text and tag not in values:
            values[tag] = text
    for key, value in node.attrib.items():
        tag = _local_name(key)
        if value and tag not in values:
            values[tag] = value.strip()
    return values


class LawGoClient:
    def __init__(
        self,
        oc: str,
        *,
        timeout: float = 60.0,
        retries: int = 3,
        delay: float = 1.0,
    ) -> None:
        if not oc:
            raise FetchError(
                "LAWGO_OC is required",
                "Set LAWGO_OC or pass --oc. Do not commit the OC value.",
            )
        self._oc = oc
        self.timeout = timeout
        self.retries = max(1, retries)
        self.delay = max(0.0, delay)

    # ------------------------------------------------------------------ HTTP
    def _get(self, url: str, params: dict[str, Any]) -> tuple[bytes, str]:
        query = urllib.parse.urlencode(params)
        request_url = f"{url}?{query}"
        last_error: Exception | None = None
        for attempt in range(self.retries):
            try:
                req = urllib.request.Request(
                    request_url,
                    headers={"User-Agent": USER_AGENT, "Accept": "application/xml,text/xml,*/*"},
                )
                with urllib.request.urlopen(req, timeout=self.timeout) as response:
                    return response.read(), response.geturl()
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = exc
                if attempt + 1 < self.retries:
                    time.sleep(min(2 ** attempt, 8) + self.delay)
        raise FetchError(
            f"law.go.kr request failed after {self.retries} attempts: {last_error}",
            "Check network access and the OC key.",
        )

    @staticmethod
    def _sanitize_url(url: str) -> str:
        parsed = urllib.parse.urlsplit(url)
        query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        sanitized = [(k, v) for k, v in query if k.upper() != "OC"]
        return urllib.parse.urlunsplit(
            (parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(sanitized), parsed.fragment)
        )

    # ----------------------------------------------------------------- search
    def search_laws(self, query: str, *, display: int = 100, page: int = 1) -> list[LawSearchItem]:
        data, _ = self._get(
            SEARCH_URL,
            {
                "OC": self._oc,
                "target": "law",
                "type": "XML",
                "display": display,
                "page": page,
                "query": query,
            },
        )
        try:
            root = ET.fromstring(data)
        except ET.ParseError as exc:
            raise FetchError(f"lawSearch XML parse failed: {exc}") from exc

        items: list[LawSearchItem] = []
        for node in root.findall("law"):
            law_id = (node.findtext("법령ID") or "").strip()
            name = (node.findtext("법령명한글") or "").strip()
            if not law_id or not name:
                continue
            items.append(
                LawSearchItem(
                    law_id=law_id,
                    name=name,
                    law_type=(node.findtext("법령구분명") or "").strip() or None,
                    serial_no=(node.findtext("법령일련번호") or "").strip() or None,
                    promulgation_date=(node.findtext("공포일자") or "").strip() or None,
                    effective_date=(node.findtext("시행일자") or "").strip() or None,
                    detail_link=(node.findtext("법령상세링크") or "").strip() or None,
                )
            )
        return items

    def find_exact_law(self, name: str) -> LawSearchItem:
        items = self.search_laws(name)
        exact = [item for item in items if item.name == name]
        if not exact:
            raise FetchError(
                f"no exact law named {name!r}",
                "Check the official Korean law name or use --law-id.",
            )
        # Prefer a statute over its implementing decree/rule when the API returns
        # multiple records with the same display name.
        exact.sort(key=lambda item: (item.law_type != "법률", item.law_id))
        return exact[0]

    # ---------------------------------------------------------------- treaties
    def search_treaties(
        self, query: str, page: int = 1, display: int = 20
    ) -> list[TreatySearchItem]:
        """Search law.go.kr treaties (``lawSearch.do`` with ``target=trty``)."""
        data, _ = self._get(
            SEARCH_URL,
            {
                "OC": self._oc,
                "target": "trty",
                "type": "XML",
                "display": display,
                "page": page,
                "query": query,
            },
        )
        try:
            root = ET.fromstring(data)
        except ET.ParseError as exc:
            raise FetchError(f"treaty search XML parse failed: {exc}") from exc

        item_nodes = [
            node
            for node in root.iter()
            if node is not root
            and (
                _local_name(node.tag).lower() in {"trty", "treaty"}
                or _local_name(node.tag) == "조약"
            )
        ]
        if not item_nodes and (
            _local_name(root.tag).lower() in {"trty", "treaty"}
            or _local_name(root.tag) == "조약"
        ):
            item_nodes = [root]

        items: list[TreatySearchItem] = []
        for node in item_nodes:
            values = _treaty_node_values(node)
            treaty_id = _first_value(
                values,
                "조약일련번호",
                "조약ID",
                "조약아이디",
                "일련번호",
                "ID",
                "trtyId",
                "trty_id",
            )
            if not treaty_id:
                continue
            title_ko = (
                _first_value(
                    values,
                    "조약명한글",
                    "조약명_한글",
                    "조약명",
                    "한글조약명",
                    "조약명국문",
                    "국문조약명",
                )
                or ""
            )
            items.append(
                TreatySearchItem(
                    treaty_id=treaty_id,
                    title_ko=title_ko,
                    title_en=_first_value(
                        values,
                        "조약명영문",
                        "조약명_영문",
                        "영문조약명",
                        "조약명영어",
                        "조약명_영어",
                    ),
                    treaty_no=_first_value(values, "조약번호"),
                    treaty_type=_normalize_treaty_type(
                        _first_value(values, "조약구분", "조약종류", "조약유형")
                    ),
                    effective_date=parse_date(
                        _first_value(values, "발효일자", "발효일", "시행일자")
                    ),
                    signed_date=parse_date(
                        _first_value(values, "체결일자", "체결일", "서명일자")
                    ),
                    detail_link=_first_value(
                        values, "조약상세링크", "상세링크", "detailLink"
                    ),
                    raw=values,
                )
            )
        return items

    def get_treaty(self, trty_id: str, *, mst: str | None = None) -> bytes:
        """Fetch the raw XML for one treaty (``lawService.do?target=trty``)."""
        params: dict[str, Any] = {
            "OC": self._oc,
            "target": "trty",
            "type": "XML",
            "ID": trty_id,
        }
        if mst:
            params["MST"] = mst
        data, _ = self._get(SERVICE_URL, params)
        try:
            ET.fromstring(data)
        except ET.ParseError as exc:
            raise FetchError(f"trtyService XML parse failed for {trty_id}: {exc}") from exc
        return data

    def fetch_treaty_xml(
        self, trty_id: str, *, mst: str | None = None
    ) -> tuple[bytes, str]:
        """Fetch treaty XML together with the sanitized final request URL."""
        params: dict[str, Any] = {
            "OC": self._oc,
            "target": "trty",
            "type": "XML",
            "ID": trty_id,
        }
        if mst:
            params["MST"] = mst
        data, final_url = self._get(SERVICE_URL, params)
        try:
            ET.fromstring(data)
        except ET.ParseError as exc:
            raise FetchError(f"trtyService XML parse failed for {trty_id}: {exc}") from exc
        return data, self._sanitize_url(final_url)

    # ----------------------------------------------------------------- detail
    def fetch_law_xml(self, law_id: str) -> tuple[bytes, str]:
        data, final_url = self._get(
            SERVICE_URL,
            {"OC": self._oc, "target": "eflaw", "type": "XML", "ID": law_id},
        )
        try:
            root = ET.fromstring(data)
        except ET.ParseError as exc:
            raise FetchError(f"lawService XML parse failed for {law_id}: {exc}") from exc
        if root.tag != "법령":
            message = "".join(root.itertext()).strip()[:300]
            raise FetchError(
                f"lawService returned a non-law document for {law_id}: {message}",
                "The law ID may be stale or not accessible with this OC.",
            )
        return data, self._sanitize_url(final_url)

    def search_cases(
        self,
        query: str = "*",
        *,
        target: str = "prec",
        display: int = 20,
        page: int = 1,
    ) -> list[dict[str, str]]:
        data, _ = self._get(
            SEARCH_URL,
            {
                "OC": self._oc,
                "target": target,
                "type": "XML",
                "display": display,
                "page": page,
                "query": query,
            },
        )
        try:
            root = ET.fromstring(data)
        except ET.ParseError as exc:
            raise FetchError(f"case search XML parse failed: {exc}") from exc

        tag = "prec" if target == "prec" else "Detc"
        id_tag = "판례일련번호" if target == "prec" else "헌재결정례일련번호"
        items: list[dict[str, str]] = []
        for node in root.iter(tag):
            case_id = (node.findtext(id_tag) or "").strip()
            if not case_id:
                continue
            items.append({
                "case_id": case_id,
                "case_no": (node.findtext("사건번호") or "").strip(),
                "case_name": (node.findtext("사건명") or "").strip(),
                "court": (node.findtext("법원명") or "").strip(),
                "decision_date": (node.findtext("선고일자") or node.findtext("종국일자") or "").strip(),
                "case_type": (node.findtext("사건종류명") or "").strip(),
            })
        return items

    def fetch_case_xml(self, case_id: str, *, target: str = "prec") -> tuple[bytes, str]:
        data, final_url = self._get(
            SERVICE_URL,
            {"OC": self._oc, "target": target, "type": "XML", "ID": case_id},
        )
        try:
            root = ET.fromstring(data)
        except ET.ParseError as exc:
            raise FetchError(f"caseService XML parse failed for {case_id}: {exc}") from exc
        expected = "PrecService" if target == "prec" else "DetcService"
        if root.tag != expected:
            message = "".join(root.itertext()).strip()[:300]
            raise FetchError(
                f"caseService returned a non-case document for {case_id}: {message}",
                f"Expected {expected}. The case ID may be stale or not accessible.",
            )
        return data, self._sanitize_url(final_url)

    def fetch_case_and_save(
        self,
        case_id: str,
        raw_dir: Path,
        *,
        target: str = "prec",
        force: bool = False,
        timestamp: str | None = None,
    ) -> Path:
        if not force:
            existing = sorted(
                (p for p in raw_dir.glob("*/response.xml") if p.is_file()),
                key=lambda p: p.parent.name,
            )
            if existing:
                return existing[-1].parent

        data, final_url = self.fetch_case_xml(case_id, target=target)
        ts = timestamp or dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d_%H%M%SZ")
        snapshot_dir = raw_dir / ts
        response_path = snapshot_dir / "response.xml"
        write_bytes_atomic(response_path, data)
        meta = {
            "case_id": case_id,
            "target": target,
            "source": "law.go.kr/DRF/lawService.do",
            "type": "XML",
            "url": final_url,
            "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "http_status": 200,
            "bytes": len(data),
            "sha256": sha256_bytes(data),
        }
        write_json_atomic(snapshot_dir / "meta.json", meta)
        return snapshot_dir

    def fetch_and_save(
        self,
        law_id: str,
        raw_dir: Path,
        *,
        force: bool = False,
        timestamp: str | None = None,
    ) -> Path:
        """Fetch one law and write response.xml + meta.json.

        Returns the snapshot directory. Existing snapshots are reused unless
        force=True.
        """
        if not force:
            existing = sorted(
                (p for p in raw_dir.glob("*/response.xml") if p.is_file()),
                key=lambda p: p.parent.name,
            )
            if existing:
                return existing[-1].parent

        data, final_url = self.fetch_law_xml(law_id)
        ts = timestamp or dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d_%H%M%SZ")
        snapshot_dir = raw_dir / ts
        response_path = snapshot_dir / "response.xml"
        write_bytes_atomic(response_path, data)
        meta = {
            "law_id": law_id,
            "source": "law.go.kr/DRF/lawService.do",
            "target": "eflaw",
            "type": "XML",
            "url": final_url,
            "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "http_status": 200,
            "bytes": len(data),
            "sha256": sha256_bytes(data),
        }
        write_json_atomic(snapshot_dir / "meta.json", meta)
        return snapshot_dir
