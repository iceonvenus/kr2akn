from pathlib import Path

import xml.etree.ElementTree as ET

from kr2akn.model import LawMeta, RawLaw, Unit
from kr2akn.statute.emit import StatuteEmitter
from kr2akn.statute.reader import StatuteReader
from kr2akn.validate.xsd import validate_xml

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic_law.xml"
AKN = "{http://docs.oasis-open.org/legaldocml/ns/akn/3.0}"


def _emit_fixture() -> bytes:
    law = StatuteReader(keep_raw=False).parse(
        FIXTURE.read_bytes(),
        fallback_law_id="999999",
        raw_sha256="test",
    )
    return StatuteEmitter().emit(law)


def test_emit_validates_against_oasis_xsd():
    xml = _emit_fixture()
    assert validate_xml(xml) == []


def test_emit_structure():
    root = ET.fromstring(_emit_fixture())
    assert root.tag == f"{AKN}akomaNtoso"
    act = root.find(f"{AKN}act")
    assert act is not None
    assert act.attrib["name"] == "합성법"

    body = act.find(f"{AKN}body")
    assert body is not None
    assert len(body.findall(f".//{AKN}article")) == 6  # 4 main + 2 bylaw
    assert len(body.findall(f".//{AKN}paragraph")) == 2
    assert len(body.findall(f".//{AKN}point")) == 4
    assert len(body.findall(f".//{AKN}indent")) == 2

    bylaws = body.findall(f".//{AKN}hcontainer")
    assert len(bylaws) == 1
    assert bylaws[0].attrib["name"] == "부칙"
    assert len(bylaws[0].findall(f"{AKN}article")) == 2

    attachments = act.find(f"{AKN}attachments")
    assert attachments is not None
    assert len(attachments.findall(f"{AKN}attachment")) == 2
    assert len(attachments.findall(f".//{AKN}table")) == 2


def test_emit_frbr_name_is_law_name():
    root = ET.fromstring(_emit_fixture())
    act = root.find(f"{AKN}act")
    assert act is not None
    name = act.find(
        f"{AKN}meta/{AKN}identification/{AKN}FRBRWork/{AKN}FRBRname"
    )
    assert name is not None
    assert name.attrib["value"] == "합성법"


def test_emit_hcontainer_name():
    meta = LawMeta(
        law_id="999999",
        law_name="합성법",
        law_type="법률",
        promulgation_date="2026-01-01",
        effective_date="2026-01-01",
    )
    law = RawLaw(
        meta=meta,
        units=[
            Unit(
                level="HCONTAINER",
                path="hc_hang_1",
                num="제1항",
                heading="특례",
                children=[
                    Unit(
                        level="ARTICLE",
                        path="hc_hang_1__art_1",
                        num="제1조",
                        heading="목적",
                        text="이 법은 테스트를 목적으로 한다.",
                    )
                ],
            )
        ],
    )
    xml = StatuteEmitter().emit(law)
    assert validate_xml(xml) == []
    root = ET.fromstring(xml)
    container = root.find(f".//{AKN}hcontainer")
    assert container is not None
    assert container.attrib["name"] == "제1항 특례"
