import xml.etree.ElementTree as ET

from kr2akn.citations.inline import tokenize
from kr2akn.citations.resolve import Chain, LawIndex
from kr2akn.model import LawMeta, RawLaw, Unit
from kr2akn.statute.emit import StatuteEmitter
from kr2akn.validate.xsd import validate_xml

AKN = "{http://docs.oasis-open.org/legaldocml/ns/akn/3.0}"


def _law() -> RawLaw:
    meta = LawMeta(
        law_id="999999",
        law_name="합성법",
        law_type="법률",
        promulgation_date="2026-01-01",
        effective_date="2026-01-01",
    )
    return RawLaw(
        meta=meta,
        units=[
            Unit(level="ARTICLE", path="art_1", num="제1조", heading="목적", text="목적"),
            Unit(
                level="ARTICLE",
                path="art_2",
                num="제2조",
                heading="정의",
                children=[
                    Unit(level="PARAGRAPH", path="art_2__para_1", num="①", text="첫째"),
                    Unit(
                        level="PARAGRAPH",
                        path="art_2__para_2",
                        num="②",
                        children=[
                            Unit(
                                level="POINT",
                                path="art_2__para_2__point_1",
                                num="1.",
                                children=[
                                    Unit(
                                        level="INDENT",
                                        path="art_2__para_2__point_1__indent_ga",
                                        num="가.",
                                        text="목적",
                                    )
                                ],
                            )
                        ],
                    ),
                ],
            ),
            Unit(
                level="ARTICLE",
                path="art_3",
                num="제3조",
                heading="적용",
                text=(
                    "「합성법」 제2조제2항제1호가목 및 「민법」 제3조, "
                    "같은 법 제2조, 이 법, 대법원 2023. 5. 18. 선고 2023다45678 판결에 따른다."
                ),
            ),
        ],
    )


def test_resolve_chain():
    index = LawIndex(_law())
    assert index.resolve_chain(Chain.parse("제2조")) == "art_2"
    assert index.resolve_chain(Chain.parse("제2조제2항")) == "art_2__para_2"
    assert (
        index.resolve_chain(Chain.parse("제2조제2항제1호"))
        == "art_2__para_2__point_1"
    )
    assert (
        index.resolve_chain(Chain.parse("제2조제2항제1호가목"))
        == "art_2__para_2__point_1__indent_ga"
    )


def test_tokenize_hrefs():
    law = _law()
    index = LawIndex(law)
    text = law.units[2].text or ""
    refs = [segment for segment in tokenize(text, index) if segment.kind == "ref"]
    hrefs = [ref.href for ref in refs]
    assert "#art_2__para_2__point_1__indent_ga" in hrefs
    assert "urn:kr:law-name:%EB%AF%BC%EB%B2%95" in hrefs
    assert "#art_2" in hrefs
    assert "/akn/kr/act/999999" in hrefs
    assert "urn:kr:case:2023%EB%8B%A445678" in hrefs


def test_emit_citations_validate():
    xml = StatuteEmitter().emit(_law())
    assert validate_xml(xml) == []
    root = ET.fromstring(xml)
    refs = root.findall(f".//{AKN}ref")
    assert len(refs) >= 5
    assert any(ref.attrib["href"].startswith("#art_2") for ref in refs)


def test_bylaw_and_amendment_citations_use_amendment_scope():
    from kr2akn.model import Bylaw
    from kr2akn.roundtrip import roundtrip_law

    law = RawLaw(
        meta=LawMeta(
            law_id="999999",
            law_name="합성법",
            law_type="법률",
            promulgation_date="2026-01-01",
            promulgation_no="12345",
            effective_date="2026-01-01",
        ),
        units=[
            Unit(level="ARTICLE", path="art_1", num="제1조", heading="목적", text="목적")
        ],
        bylaws=[
            Bylaw(
                text=(
                    "제1조 (시행일) 이 법은 공포한 날부터 시행한다.\n\n"
                    "제2조 (경과조치) 이 부칙 제1조에도 불구하고 제3조제7호는 "
                    "종전의 규정에 따른다."
                ),
                promulgation_no="12345",
                articles=[
                    Unit(
                        level="ARTICLE",
                        path="hcontainer_buchik_1__art_1",
                        num="제1조",
                        heading="시행일",
                        text="이 법은 공포한 날부터 시행한다.",
                    ),
                    Unit(
                        level="ARTICLE",
                        path="hcontainer_buchik_1__art_2",
                        num="제2조",
                        heading="경과조치",
                        text=(
                            "이 부칙 제1조에도 불구하고 제3조제7호는 종전의 규정에 "
                            "따른다."
                        ),
                    ),
                ],
            )
        ],
        amendment_text=(
            "이 법 일부를 다음과 같이 개정한다. 제1조 중 \"종전\"을 "
            "\"새로운\"으로 한다."
        ),
        amendment_reason="[일부개정] 제1조의 적용 범위를 명확히 한다.",
    )
    xml = StatuteEmitter().emit(law)
    assert validate_xml(xml) == []
    root = ET.fromstring(xml)

    bylaw_refs = root.findall(f".//{AKN}hcontainer//{AKN}ref")
    bylaw_hrefs = [ref.attrib["href"] for ref in bylaw_refs]
    assert "#hcontainer_buchik_1__art_1" in bylaw_hrefs
    assert any(
        href.startswith("urn:kr:amendment:999999:12345:hcontainer_buchik_1:")
        for href in bylaw_hrefs
    )
    assert any(ref.attrib["href"] == "/akn/kr/act/999999" for ref in bylaw_refs)
    assert all(
        ref.attrib.get("{urn:kr:akn:ext:1}refType") == "amendment"
        for ref in bylaw_refs
        if ref.attrib["href"].startswith("urn:kr:amendment:")
    )

    component_refs = root.findall(f".//{AKN}component//{AKN}ref")
    assert component_refs
    assert any(
        ref.attrib["href"] == "/akn/kr/act/999999" for ref in component_refs
    )
    assert any(
        ref.attrib["href"].startswith("urn:kr:amendment:999999:12345:")
        for ref in component_refs
    )
    assert all(
        ref.attrib.get("{urn:kr:akn:ext:1}refType") == "amendment"
        for ref in component_refs
        if ref.attrib["href"].startswith("urn:kr:amendment:")
    )

    result = roundtrip_law(law, strict_model=True, preserve_source_text=True)
    assert result.equal
    assert result.model_differences == ()
