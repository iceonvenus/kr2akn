"""Offline tests for MOLEG OPEN LAW MCP compatibility."""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from kr2akn.case.emit import CaseEmitter
from kr2akn.case.mcp_reader import McpCaseReader
from kr2akn.cli import main
from kr2akn.errors import ParseError
from kr2akn.lawgo.mcp import LawMcpClient, parse_annex_no, parse_article_spec, unwrap_mcp_payload
from kr2akn.roundtrip import roundtrip_case, roundtrip_law
from kr2akn.statute.emit import StatuteEmitter
from kr2akn.statute.mcp_reader import McpStatuteReader
from kr2akn.validate.xsd import default_xsd_path, validate_xml

SAMPLE_GET_ARTICLE_2 = {
    "법령명": "민법",
    "법령_시행일자": "20260317",
    "조문": "제2조",
    "조문번호": "2",
    "가지번호": "",
    "제목": "신의성실",
    "본문": "제2조(신의성실)",
    "항": [
        {"항번호": "①", "내용": "①권리의 행사와 의무의 이행은 신의에 좇아 성실히 하여야 한다."},
        {"항번호": "②", "내용": "②권리는 남용하지 못한다."},
    ],
    "시행일자": "20260317",
    "참고자료": "",
    "출처": "https://www.law.go.kr/법령/민법/제2조",
}

SAMPLE_GET_ARTICLE_84_2 = {
    "법령명": "부동산등기법",
    "법령_시행일자": "20250131",
    "조문": "제84조의2",
    "조문번호": "84",
    "가지번호": "2",
    "제목": "신탁재산에 관한 등기신청의 특례",
    "본문": "제84조의2(신탁재산에 관한 등기신청의 특례) 다음 각 호의 어느 하나에 해당하는 경우 수탁자는 단독으로 신청할 수 있다.",
    "항": [
        {
            "항번호": "",
            "내용": "",
            "호": [
                {"호번호": "1.", "내용": "1. 「신탁법」 제3조제1항제3호에 따라 신탁을 설정하는 경우"},
                {
                    "호번호": "2.",
                    "내용": "2. 다음 각 목의 행위를 하는 경우",
                    "목": [
                        {"목번호": "가.", "내용": "가. 고유재산 귀속"},
                        {"목번호": "나.", "내용": "나. 신탁재산 귀속"},
                    ],
                },
            ],
        }
    ],
    "시행일자": "20250131",
    "참고자료": "[본조신설 2013.5.28]",
    "출처": "https://www.law.go.kr/법령/부동산등기법/제84조의2",
}

SAMPLE_ANNEX_7 = {
    "별표": "별표 7",
    "제목": "과태료의 부과기준(제60조 관련)",
    "구분": "별표",
    "전체줄수": 10,
    "원문PDF": "https://www.law.go.kr/LSW/flDownload.do?flSeq=150839805",
    "별표주소": "https://www.law.go.kr/법령별표서식/(근로기준법%20시행령,7)",
    "본문": (
        "■ 근로기준법 시행령 [별표 7]\n\n"
        "┌──────────┬─────┬─────┐\n"
        "│위반행위  │1차  │2차  │\n"
        "├──────────┼─────┼─────┤\n"
        "│미교부    │30만 │50만 │\n"
        "└──────────┴─────┴─────┘"
    ),
}

SAMPLE_STATUTE_BUNDLE = {
    "schema_version": "kr2akn.mcp-law.v1",
    "endpoint": "https://www.law.go.kr/lawmcp",
    "fetched_at": "2026-12-06T00:00:00+00:00",
    "info": {
        "법령명": "부동산등기법",
        "법령ID": "001697",
        "법종구분": "법률",
        "소관부처": "법무부",
        "전화번호": "02-2110-3164",
        "담당부서": [{"부서명": "법무심의관실", "연락처": "02-2110-3164"}],
        "현행_시행본": {
            "시행일자": "20250131",
            "공포일자": "20240130",
            "공포번호": "20100",
            "제개정구분": "일부개정",
            "mst": "259001",
            "ef_yd": "20250131",
        },
        "제개정이유": {"내용": "신탁재산 특례 정비"},
        "출처": "https://www.law.go.kr/LSW/lsInfoP.do?lsId=001697",
    },
    "structure": {"법령명": "부동산등기법", "count": 1, "구조": ["제1장 총칙"]},
    "articles": [SAMPLE_GET_ARTICLE_84_2],
    "annexes": [SAMPLE_ANNEX_7],
}

SAMPLE_PRECEDENT = {
    "prec_id": "205791",
    "사건명": "손해배상(기)",
    "사건번호": "2018다248909",
    "선고일자": "20190221",
    "법원명": "대법원",
    "사건종류": "민사",
    "판결유형": "전원합의체 판결",
    "판시사항": "[1] 일반육체노동 가동연한은 만 65세까지로 보아야 한다.",
    "판결요지": "[1] 특별한 사정이 없는 한 만 65세까지 가동할 수 있다.",
    "참조조문": "[1] 민법 제393조, 제750조",
    "참조판례": "[1] 대법원 1989. 12. 26. 선고 88다카16867 전원합의체 판결",
    "출처": "https://www.law.go.kr/LSW/precInfoP.do?precSeq=205791",
    "판례내용": "【원고, 상고인】 홍길동\n【주 문】 원심판결을 파기한다.\n【이 유】 상고이유를 판단한다.",
}


def test_parse_article_spec_and_annex_no():
    assert parse_article_spec("2") == (2, None)
    assert parse_article_spec("제2조") == (2, None)
    assert parse_article_spec("84-2") == (84, "2")
    assert parse_article_spec("제84조의2") == (84, "2")
    assert parse_annex_no("별표 1") == "1"
    assert parse_annex_no("별표 1의2") == "1의2"
    assert parse_annex_no("별표") is None
    with pytest.raises(ParseError):
        parse_article_spec("전문")


def test_unwrap_mcp_payload_variants():
    assert unwrap_mcp_payload({"법령명": "민법"}) == {"법령명": "민법"}
    envelope = {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {"content": [{"type": "text", "text": json.dumps(SAMPLE_GET_ARTICLE_2, ensure_ascii=False)}]},
    }
    assert unwrap_mcp_payload(envelope)["조문"] == "제2조"
    with pytest.raises(ParseError):
        unwrap_mcp_payload({"jsonrpc": "2.0", "id": 1, "error": {"code": -32602, "message": "bad"}})
    with pytest.raises(ParseError):
        unwrap_mcp_payload({"result": {"isError": True, "content": [{"type": "text", "text": "fail"}]}})


def test_mcp_client_precedent_pagination_and_sse():
    page1 = dict(SAMPLE_PRECEDENT)
    page1["판례내용"] = "【주문】 파기."
    page1["판례내용_잘림"] = {"전체글자수": 20, "offset": 0, "다음_offset": 8}
    page2 = {
        "prec_id": "205791",
        "사건명": "손해배상(기)",
        "사건번호": "2018다248909",
        "선고일자": "20190221",
        "법원명": "대법원",
        "판례내용": "【이유】 정당.",
    }

    class FakeResp:
        def __init__(self, body: str, ctype: str = "application/json; charset=utf-8"):
            self._body = body.encode("utf-8")
            self.headers = {"Content-Type": ctype}

        def read(self) -> bytes:
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    responses = [
        FakeResp(
            "event: message\ndata: "
            + json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(page1, ensure_ascii=False)}]}}, ensure_ascii=False)
            + "\n\n",
            "text/event-stream",
        ),
        FakeResp(
            json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": json.dumps(page2, ensure_ascii=False)}]}}, ensure_ascii=False)
        ),
    ]

    with patch("urllib.request.urlopen", side_effect=responses):
        client = LawMcpClient(delay=0.0)
        full = client.get_precedent(case_no="2018다248909", fetch_all=True)

    assert "판례내용_잘림" not in full
    assert "【주문】 파기." in full["판례내용"]
    assert "【이유】 정당." in full["판례내용"]


def test_mcp_statute_reader_bundle_and_single_article_emit_valid_roundtrip():
    law = McpStatuteReader(keep_raw=False).parse(SAMPLE_STATUTE_BUNDLE)
    assert law.meta.law_id == "001697"
    assert law.meta.law_name == "부동산등기법"
    assert law.amendment_reason == "신탁재산 특례 정비"
    art = law.units[0]
    assert art.path == "art_84-2"
    # Empty 항 wrapper promoted 호 directly under article
    assert [child.level for child in art.children] == ["POINT", "POINT"]
    assert [child.level for child in art.children[1].children] == ["INDENT", "INDENT"]
    assert len(law.annexes) == 1

    emitter = StatuteEmitter()
    xml_bytes = emitter.emit(law)
    assert validate_xml(xml_bytes, default_xsd_path()) == []
    assert b"<table " in xml_bytes
    rt = roundtrip_law(law, emitter, strict_model=True, preserve_source_text=True)
    assert rt.equal, rt.difference
    assert not rt.model_differences

    # Single raw JSON-RPC get_article envelope
    envelope = {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {"content": [{"type": "text", "text": json.dumps(SAMPLE_GET_ARTICLE_2, ensure_ascii=False)}]},
    }
    single = McpStatuteReader(keep_raw=False).parse(envelope, fallback_law_id="001706")
    single_xml = emitter.emit(single)
    assert validate_xml(single_xml, default_xsd_path()) == []


def test_mcp_case_reader_emits_valid_roundtrip():
    case = McpCaseReader().parse(SAMPLE_PRECEDENT)
    assert case.meta.case_id == "205791"
    assert case.meta.case_no == "2018다248909"
    emitter = CaseEmitter()
    xml_bytes = emitter.emit(case)
    assert validate_xml(xml_bytes, default_xsd_path()) == []
    rt = roundtrip_case(case, emitter, strict_model=True, preserve_source_text=True)
    assert rt.equal, rt.difference
    assert not rt.model_differences


def test_cli_emit_mcp_and_snapshot_pipeline(tmp_path: Path):
    bundle_path = tmp_path / "statute.json"
    bundle_path.write_text(json.dumps(SAMPLE_STATUTE_BUNDLE, ensure_ascii=False), encoding="utf-8")
    out_xml = tmp_path / "001697.akn.xml"

    assert main(["emit-mcp", "--input", str(bundle_path), "--output", str(out_xml), "--validate"]) == 0
    assert out_xml.exists()
    assert validate_xml(out_xml.read_bytes(), default_xsd_path()) == []

    prec_path = tmp_path / "prec.json"
    prec_path.write_text(json.dumps(SAMPLE_PRECEDENT, ensure_ascii=False), encoding="utf-8")
    buf = io.StringIO()
    with patch("sys.stdout", buf):
        assert main(["emit-mcp", "--input", str(prec_path), "--validate"]) == 0
    assert "<judgment " in buf.getvalue()

    # Stored MCP snapshots work with parse + emit + roundtrip via --source mcp
    data_dir = tmp_path / "data"
    law_snap = data_dir / "raw" / "mcp_law" / "001697" / "20261206_000000Z"
    law_snap.mkdir(parents=True)
    (law_snap / "response.json").write_text(
        json.dumps(SAMPLE_STATUTE_BUNDLE, ensure_ascii=False),
        encoding="utf-8",
    )
    (law_snap / "meta.json").write_text('{"law_id":"001697","source":"law.go.kr/lawmcp"}', encoding="utf-8")

    case_snap = data_dir / "raw" / "mcp_prec" / "205791" / "20261206_000000Z"
    case_snap.mkdir(parents=True)
    (case_snap / "response.json").write_text(
        json.dumps({"schema_version": "kr2akn.mcp-prec.v1", "precedent": SAMPLE_PRECEDENT}, ensure_ascii=False),
        encoding="utf-8",
    )
    (case_snap / "meta.json").write_text('{"case_id":"205791","target":"prec"}', encoding="utf-8")

    assert main(["parse", "--source", "mcp", "--all", "--data-dir", str(data_dir)]) == 0
    assert main(["emit", "--source", "mcp", "--all", "--data-dir", str(data_dir), "--validate"]) == 0
    assert main(["emit-case", "--source", "mcp", "--all", "--target", "prec", "--data-dir", str(data_dir), "--validate"]) == 0
    assert main(["roundtrip", "--source", "mcp", "--all", "--data-dir", str(data_dir)]) == 0


def test_cli_fetch_and_fetch_case_mcp_mocked(tmp_path: Path):
    data_dir = tmp_path / "data"
    with (
        patch.object(
            LawMcpClient,
            "fetch_statute_bundle",
            return_value=SAMPLE_STATUTE_BUNDLE,
        ),
        patch.object(
            LawMcpClient,
            "get_precedent",
            return_value=SAMPLE_PRECEDENT,
        ),
    ):
        assert main([
            "fetch", "--source", "mcp", "--law-id", "001697",
            "--article", "84의2", "--data-dir", str(data_dir),
        ]) == 0
        assert main([
            "fetch-case", "--source", "mcp", "--case-no", "2018다248909",
            "--data-dir", str(data_dir),
        ]) == 0

    assert main(["emit", "--source", "mcp", "--law-id", "001697", "--data-dir", str(data_dir), "--validate"]) == 0
    assert main(["emit-case", "--source", "mcp", "--case-id", "205791", "--data-dir", str(data_dir), "--validate"]) == 0
