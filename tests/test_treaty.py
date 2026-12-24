from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from kr2akn.cli import main
from kr2akn.errors import ParseError
from kr2akn.lawgo.client import LawGoClient, SEARCH_URL, SERVICE_URL
from kr2akn.treaty import (
    TreatyArticle,
    TreatyContent,
    TreatyDocument,
    TreatyEmitter,
    TreatyMeta,
    TreatyReader,
    parse_treaty,
)

FIXTURES = Path(__file__).parent / "fixtures"
BILINGUAL = FIXTURES / "treaty_cisg_bilingual.xml"
KOREAN_ONLY = FIXTURES / "treaty_korean_only.xml"

AKN = "{http://docs.oasis-open.org/legaldocml/ns/akn/3.0}"


def _treaty(root: ET.Element) -> ET.Element:
    treaty = root.find(f"{AKN}treaty")
    assert treaty is not None
    return treaty


def _frbr(root: ET.Element, level: str, tag: str) -> ET.Element:
    node = root.find(
        f".//{AKN}{level}/{AKN}{tag}"
    )
    assert node is not None, f"missing {level}/{tag}"
    return node


def test_parse_bilingual_cisg_fixture():
    doc = parse_treaty(BILINGUAL.read_bytes())

    assert doc.meta.treaty_id == "123456"
    assert doc.meta.treaty_no == "제1000호"
    assert doc.meta.title_ko == "국제물품매매계약에 관한 국제연합 협약"
    assert doc.meta.title_en == (
        "United Nations Convention on Contracts for the International Sale of Goods"
    )
    assert doc.meta.treaty_type == "multilateral"
    assert doc.meta.effective_date == "1988-01-01"
    assert doc.meta.signed_date == "1980-04-11"
    assert doc.meta.gazette_date == "1988-02-01"
    assert doc.meta.counterparty == "체약국"
    assert doc.meta.international_alias == "CISG"

    assert doc.korean.articles == [
        TreatyArticle(
            num="제1조",
            heading="목적",
            text="이 협약은 국제물품매매계약에 적용한다.",
        ),
        TreatyArticle(
            num="제2조",
            heading="정의",
            text='이 협약의 목적상 "매도인"이란 물품을 공급하는 자를 말한다.',
        ),
    ]
    assert "체약국들은" in (doc.korean.preamble or "")
    assert "정본" in (doc.korean.conclusions or "")

    assert doc.english is not None
    assert doc.english.articles == [
        TreatyArticle(
            num="Article 1",
            heading="Purpose",
            text=(
                "This Convention applies to contracts of sale of goods between "
                "parties whose places of business are in different States."
            ),
        ),
        TreatyArticle(
            num="Article 2",
            heading="Definitions",
            text=(
                'For the purposes of this Convention, "seller" means the person '
                "who supplies the goods."
            ),
        ),
    ]
    assert "States Parties" in (doc.english.preamble or "")
    assert "IN WITNESS WHEREOF" in (doc.english.conclusions or "")


def test_parse_korean_only_fixture():
    doc = parse_treaty(KOREAN_ONLY.read_bytes())

    assert doc.meta.treaty_id == "654321"
    assert doc.meta.treaty_type == "bilateral"
    assert doc.meta.title_en is None
    assert doc.meta.signed_date == "2015-05-01"
    assert doc.meta.effective_date == "2016-01-01"
    assert doc.meta.gazette_date == "2016-02-01"
    assert doc.english is None
    assert [article.num for article in doc.korean.articles] == ["제1조", "제2조"]
    assert "문화교류" in (doc.korean.preamble or "")
    assert "정본" in (doc.korean.conclusions or "")


def test_emit_bilingual_expressions_share_work_and_article_eids():
    doc = parse_treaty(BILINGUAL.read_bytes())
    emitter = TreatyEmitter()
    kor_xml = emitter.emit(doc, language="kor")
    eng_xml = emitter.emit(doc, language="eng")

    kor_root = ET.fromstring(kor_xml)
    eng_root = ET.fromstring(eng_xml)
    assert kor_root.tag == f"{AKN}akomaNtoso"
    assert eng_root.tag == f"{AKN}akomaNtoso"

    kor_treaty = _treaty(kor_root)
    eng_treaty = _treaty(eng_root)
    assert kor_treaty.attrib["name"] == "treaty"
    assert eng_treaty.attrib["name"] == "treaty"
    assert kor_treaty.attrib["lang"] == "kor"
    assert eng_treaty.attrib["lang"] == "eng"

    # Shared FRBR Work IRI and number.
    for root in (kor_root, eng_root):
        assert _frbr(root, "FRBRWork", "FRBRthis").attrib["value"] == (
            "/akn/kr/treaty/123456"
        )
        assert _frbr(root, "FRBRWork", "FRBRuri").attrib["value"] == (
            "/akn/kr/treaty/123456"
        )
        assert _frbr(root, "FRBRWork", "FRBRnumber").attrib["value"] == "123456"
        assert _frbr(root, "FRBRWork", "FRBRalias") is not None

    # English expression: authoritative English text.
    assert _frbr(eng_root, "FRBRExpression", "FRBRthis").attrib["value"] == (
        "/akn/kr/treaty/123456/eng@1988-01-01"
    )
    assert _frbr(eng_root, "FRBRExpression", "FRBRlanguage").attrib["language"] == "eng"
    assert _frbr(eng_root, "FRBRExpression", "FRBRauthoritative").attrib["value"] == "true"
    assert eng_root.find(f".//{AKN}FRBRtranslation") is None

    # Korean expression: translation pointing back to English, not authoritative.
    assert _frbr(kor_root, "FRBRExpression", "FRBRthis").attrib["value"] == (
        "/akn/kr/treaty/123456/kor@1988-01-01"
    )
    assert _frbr(kor_root, "FRBRExpression", "FRBRlanguage").attrib["language"] == "kor"
    assert _frbr(kor_root, "FRBRExpression", "FRBRauthoritative").attrib["value"] == "false"
    translation = _frbr(kor_root, "FRBRExpression", "FRBRtranslation")
    assert translation.attrib["href"] == "/akn/kr/treaty/123456/eng@1988-01-01"
    assert translation.attrib["fromLanguage"] == "eng"
    assert translation.attrib["authoritative"] == "false"

    # Aligned article eIds across both languages.
    kor_eids = [
        node.attrib["eId"]
        for node in kor_treaty.findall(f".//{AKN}article")
    ]
    eng_eids = [
        node.attrib["eId"]
        for node in eng_treaty.findall(f".//{AKN}article")
    ]
    assert kor_eids == ["art_1", "art_2"]
    assert eng_eids == ["art_1", "art_2"]
    assert kor_treaty.find(f"{AKN}preamble") is not None
    assert eng_treaty.find(f"{AKN}preamble") is not None
    assert kor_treaty.find(f"{AKN}body") is not None
    assert eng_treaty.find(f"{AKN}body") is not None
    assert kor_treaty.find(f"{AKN}conclusions") is not None
    assert eng_treaty.find(f"{AKN}conclusions") is not None
    assert "정본" in "".join(kor_treaty.find(f"{AKN}conclusions").itertext())
    assert "IN WITNESS WHEREOF" in "".join(eng_treaty.find(f"{AKN}conclusions").itertext())


def test_emit_korean_only_is_authoritative_without_translation():
    doc = parse_treaty(KOREAN_ONLY.read_bytes())
    emitter = TreatyEmitter()
    xml_bytes = emitter.emit(doc, language="kor")
    root = ET.fromstring(xml_bytes)
    treaty = _treaty(root)
    assert treaty.attrib["lang"] == "kor"

    assert _frbr(root, "FRBRWork", "FRBRthis").attrib["value"] == (
        "/akn/kr/treaty/654321"
    )
    assert _frbr(root, "FRBRWork", "FRBRnumber").attrib["value"] == "654321"
    assert _frbr(root, "FRBRExpression", "FRBRthis").attrib["value"] == (
        "/akn/kr/treaty/654321/kor@2016-01-01"
    )
    assert _frbr(root, "FRBRExpression", "FRBRauthoritative").attrib["value"] == "true"
    assert _frbr(root, "FRBRExpression", "FRBRlanguage").attrib["language"] == "kor"
    assert root.find(f".//{AKN}FRBRtranslation") is None
    assert [
        node.attrib["eId"] for node in treaty.findall(f".//{AKN}article")
    ] == ["art_1", "art_2"]

    # Only the Korean expression exists.
    assert set(emitter.emit_both(doc)) == {"kor"}
    with pytest.raises(ParseError):
        emitter.emit(doc, language="eng")


def test_cli_treaty_writes_kor_and_eng_documents(tmp_path, capsys):
    code = main(["treaty", str(BILINGUAL), "--output-dir", str(tmp_path)])
    assert code == 0

    kor_path = tmp_path / "123456.kor.akn.xml"
    eng_path = tmp_path / "123456.eng.akn.xml"
    assert kor_path.exists()
    assert eng_path.exists()

    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["treaty_id"] == "123456"
    assert payload[0]["korean"] == str(kor_path)
    assert payload[0]["english"] == str(eng_path)

    kor_root = ET.parse(kor_path).getroot()
    eng_root = ET.parse(eng_path).getroot()
    assert kor_root.tag == f"{AKN}akomaNtoso"
    assert _frbr(kor_root, "FRBRWork", "FRBRthis").attrib["value"] == (
        _frbr(eng_root, "FRBRWork", "FRBRthis").attrib["value"]
    )


def test_cli_treaty_korean_only(tmp_path, capsys):
    code = main(["treaty", "--input", str(KOREAN_ONLY), "--out-dir", str(tmp_path)])
    assert code == 0
    assert (tmp_path / "654321.kor.akn.xml").exists()
    assert not (tmp_path / "654321.eng.akn.xml").exists()
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["treaty_id"] == "654321"
    assert payload[0]["english"] is None


def test_client_search_treaties_and_get_treaty(monkeypatch):
    calls = []
    responses = {
        SEARCH_URL: """<?xml version="1.0" encoding="utf-8"?>
<TrtySearch>
  <totalCnt>1</totalCnt>
  <trty>
    <조약일련번호>123456</조약일련번호>
    <조약명한글>CISG</조약명한글>
    <조약명영문>CISG English</조약명영문>
    <조약번호>제1000호</조약번호>
    <조약구분>다자조약</조약구분>
    <발효일자>19880101</발효일자>
  </trty>
</TrtySearch>""".encode("utf-8"),
        SERVICE_URL: (
            "<조약><조약기본정보>"
            "<조약일련번호>123456</조약일련번호>"
            "</조약기본정보></조약>"
        ).encode("utf-8"),
    }

    def fake_get(self, url, params):
        calls.append((url, dict(params)))
        return responses[url], url + "?OC=secret"

    monkeypatch.setattr(LawGoClient, "_get", fake_get)
    client = LawGoClient("secret", delay=0.0)

    items = client.search_treaties("CISG", page=1, display=20)
    assert calls[0][0] == SEARCH_URL
    assert calls[0][1]["target"] == "trty"
    assert calls[0][1]["query"] == "CISG"
    assert calls[0][1]["page"] == 1
    assert calls[0][1]["display"] == 20
    assert len(items) == 1
    assert items[0].treaty_id == "123456"
    assert items[0]["treaty_id"] == "123456"
    assert items[0].title_ko == "CISG"
    assert items[0].treaty_type == "multilateral"
    assert items[0].effective_date == "1988-01-01"

    xml = client.get_treaty("123456")
    assert calls[1][0] == SERVICE_URL
    assert calls[1][1]["target"] == "trty"
    assert calls[1][1]["ID"] == "123456"
    assert xml.startswith("<조약>".encode("utf-8"))
    # The OC key must not leak through the sanitized URL helper.
    _, final_url = client.fetch_treaty_xml("123456")
    assert "secret" not in final_url
    assert calls[2][1]["target"] == "trty"
    assert calls[2][1]["ID"] == "123456"


def test_emit_duplicate_article_eids_use_hyphen_suffix():
    meta = TreatyMeta(treaty_id="777", title_ko="중복 조문")
    korean = TreatyContent(
        preamble=None,
        articles=[
            TreatyArticle(num="제1조", heading="목적", text="첫 번째 조문"),
            TreatyArticle(num="제1조", heading="정의", text="두 번째 조문"),
            TreatyArticle(num="제1조", heading="범위", text="세 번째 조문"),
        ],
        conclusions=None,
    )
    doc = TreatyDocument(meta=meta, korean=korean)

    root = ET.fromstring(TreatyEmitter().emit(doc, language="kor"))
    treaty = _treaty(root)
    eids = [
        node.attrib["eId"] for node in treaty.findall(f".//{AKN}article")
    ]
    assert eids == ["art_1", "art_1-2", "art_1-3"]
    assert not any("art_1b2" in eid for eid in eids)


def test_reader_decodes_html_entities_in_body_and_metadata():
    raw_xml = """<?xml version="1.0" encoding="utf-8"?>
<조약>
  <조약기본정보>
    <조약일련번호>888</조약일련번호>
    <조약명_한글>가&amp;nbsp;나&#160;다</조약명_한글>
    <조약명_영문>Alpha&amp;nbsp;Beta&#160;Gamma</조약명_영문>
    <상대국>국가&amp;nbsp;A&#160;국가B</상대국>
  </조약기본정보>
  <조약내용>
    <조약전문>당사국은&amp;nbsp;협약을&#160;체결한다.</조약전문>
    <조약본문>제1조(목적)&#160;이 협약은&amp;nbsp;테스트이다.</조약본문>
  </조약내용>
</조약>
""".encode("utf-8")

    doc = TreatyReader().parse(raw_xml)

    assert doc.meta.title_ko == "가 나 다"
    assert doc.meta.title_en == "Alpha Beta Gamma"
    assert doc.meta.counterparty == "국가 A 국가B"
    assert doc.english is None

    assert doc.korean.preamble == "당사국은 협약을 체결한다."
    assert doc.korean.articles == [
        TreatyArticle(
            num="제1조",
            heading="목적",
            text="이 협약은 테스트이다.",
        )
    ]

    emitted = TreatyEmitter().emit(doc, language="kor").decode("utf-8")
    assert "&amp;nbsp;" not in emitted
    assert "&nbsp;" not in emitted
    assert "&#160;" not in emitted
    assert "\u00a0" not in emitted
