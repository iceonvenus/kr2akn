"""Runtime configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    data_dir: Path
    out_dir: Path
    oc: str | None
    mcp_url: str = "https://www.law.go.kr/lawmcp"
    delay: float = 1.0
    timeout: float = 60.0
    retries: int = 3

    @classmethod
    def from_args(
        cls,
        *,
        data_dir: str | Path | None = None,
        out_dir: str | Path | None = None,
        oc: str | None = None,
        mcp_url: str | None = None,
        delay: float = 1.0,
        timeout: float = 60.0,
        retries: int = 3,
    ) -> "Config":
        base = Path(data_dir or os.environ.get("KR2AKN_DATA_DIR") or "data").expanduser()
        out = Path(out_dir).expanduser() if out_dir else base / "normalized"
        return cls(
            data_dir=base,
            out_dir=out,
            oc=oc or os.environ.get("LAWGO_OC"),
            mcp_url=mcp_url or os.environ.get("LAWGO_MCP_URL") or "https://www.law.go.kr/lawmcp",
            delay=delay,
            timeout=timeout,
            retries=retries,
        )

    def raw_law_dir(self, law_id: str) -> Path:
        return self.data_dir / "raw" / "eflaw" / law_id

    def raw_mcp_law_dir(self, law_id: str) -> Path:
        return self.data_dir / "raw" / "mcp_law" / law_id

    def raw_case_dir(self, target: str, case_id: str) -> Path:
        return self.data_dir / "raw" / target / case_id

    def raw_mcp_case_dir(self, case_id: str) -> Path:
        return self.data_dir / "raw" / "mcp_prec" / case_id

    def report_dir(self) -> Path:
        return self.data_dir / "reports"

    def normalized_law_path(self, law_id: str) -> Path:
        return self.out_dir / f"{law_id}.law.json"

    def schema_report_path(self, law_id: str) -> Path:
        return self.report_dir() / f"{law_id}.schema.json"

    def aggregate_report_path(self) -> Path:
        return self.report_dir() / "aggregate.schema.json"

    def akn_dir(self) -> Path:
        return self.data_dir / "akn"

    def akn_law_path(self, law_id: str) -> Path:
        return self.akn_dir() / f"{law_id}.akn.xml"

    def akn_case_path(self, target: str, case_id: str) -> Path:
        return self.akn_dir() / target / f"{case_id}.akn.xml"
