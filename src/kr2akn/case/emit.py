"""CaseDocument → OASIS Akoma Ntoso ``judgment`` XML."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from kr2akn.akn import AKN_NS, XSI_NS, add_text_blocks, el, kr_attrs, kr_el, serialize
from kr2akn.case.caseno import build_document_identity
from kr2akn.case.index import CaseIndex, resolve_case_href
from kr2akn.model import CaseDocument, CaseSection

_ALLOWED_SECTION_TAGS = {
    "introduction",
    "court",
    "background",
    "arguments",
    "remedies",
    "motivation",
    "decision",
}


class CaseEmitter:
    def __init__(self, case_index: CaseIndex | None = None) -> None:
        self.case_index = case_index

    def emit(
        self,
        case: CaseDocument,
        *,
        case_index: CaseIndex | None = None,
        preserve_source_text: bool = False,
    ) -> bytes:
        index = case_index if case_index is not None else self.case_index
        root = ET.Element(
            f"{{{AKN_NS}}}akomaNtoso",
            {f"{{{XSI_NS}}}schemaLocation": f"{AKN_NS} akomantoso30.xsd"},
        )
        name = " ".join(part for part in (case.meta.court, case.meta.case_no) if part)
        judgment = el(root, "judgment", name=name)
        self._add_meta(
            judgment,
            case,
            index,
            preserve_source_text=preserve_source_text,
        )
        self._add_header(judgment, case)
        self._add_body(judgment, case)
        return serialize(root)

    def _add_meta(
        self,
        judgment: ET.Element,
        case: CaseDocument,
        case_index: CaseIndex | None = None,
        *,
        preserve_source_text: bool = False,
    ) -> None:
        meta = el(judgment, "meta")
        identification = el(meta, "identification", source="kr2akn")
        # `caseId` is the 64-bit header identity (serial|court|year). The
        # legacy `caseId43` key is still accepted for older callers. When the
        # source has a duplicate identity, `CaseMeta.extra["identitySuffix"]`
        # qualifies it so the FRBR Work URI stays unique per document.
        header = case.case_header or {}
        case_id = build_document_identity(header, case)
        date = case.meta.decision_date or "1970-01-01"
        self._add_frbr(
            identification,
            work_uri=f"/akn/kr/judgment/{case_id}",
            expression_uri=f"/akn/kr/judgment/{case_id}/kor@{date}",
            manifestation_uri=f"/akn/kr/judgment/{case_id}/kor@{date}/main.xml",
            date=date,
            author_href="#court",
            author_name=case.meta.court or "대한민국",
            subtype=case.meta.decision_type or "judgment",
            number=case.meta.case_no,
            name=case.meta.case_name or case.meta.case_no,
            names=[
                ("caseName", case.meta.case_name),
                ("caseNo", case.meta.case_no),
            ],
        )

        keywords = []
        if case.meta.case_type:
            keywords.append(("kr:case-type", case.meta.case_type))
        if case.meta.decision_type:
            keywords.append(("kr:decision-type", case.meta.decision_type))
        if keywords:
            classification = el(meta, "classification", source="kr2akn")
            for dictionary, value in keywords:
                el(classification, "keyword", dictionary=dictionary, value=value)

        if case.meta.decision_date:
            compact = case.meta.decision_date.replace("-", "")
            lifecycle = el(meta, "lifecycle", source="kr2akn")
            el(
                lifecycle,
                "eventRef",
                eId=f"event_{compact}",
                date=case.meta.decision_date,
                type="generation",
                source="#kr2akn",
            )
            temporal = el(meta, "temporalData", source="kr2akn")
            group = el(temporal, "temporalGroup", eId=f"period_{compact}")
            el(group, "timeInterval", start=f"#event_{compact}")

        if case.refs:
            references = el(meta, "references", source="kr2akn")
            for index, ref in enumerate(case.refs, start=1):
                tag = "passiveRef" if ref.kind == "article" else "jurisprudence"
                href = ref.href
                if ref.kind == "case":
                    href = resolve_case_href(href, ref.case_no, case_index)
                el(
                    references,
                    tag,
                    href=href,
                    showAs=ref.raw,
                    eId=f"ref_{index}",
                    **kr_attrs(
                        caseNo=ref.case_no,
                        court=ref.court,
                        decisionDate=ref.decision_date,
                        decisionKind=ref.decision_kind,
                        lawName=ref.law_name,
                        articleChain=ref.article_chain,
                    ),
                )

        proprietary = el(meta, "proprietary", source="kr2akn")
        kr_el(
            proprietary,
            "caseMeta",
            caseId=case.meta.case_id,
            caseNo=case.meta.case_no,
            caseName=case.meta.case_name,
            court=case.meta.court,
            decisionDate=case.meta.decision_date,
            caseType=case.meta.case_type,
            decisionType=case.meta.decision_type,
            target=case.meta.target,
            source=case.meta.source,
            sourceUrl=case.meta.source_url,
            rawPath=case.meta.raw_path,
            rawSha256=case.meta.raw_sha256,
            fetchedAt=case.meta.fetched_at,
            schemaVersion=case.schema_version,
        )
        header_attrs = {
            key: (str(value).lower() if isinstance(value, bool) else str(value))
            for key, value in case.case_header.items()
            if value is not None
        }
        # Keep the document identity used by FRBR URIs and CaseIndex in sync
        # when a duplicate case identity was disambiguated. Legacy models that
        # only carry `caseId43` are left untouched.
        if "caseId" in header_attrs:
            header_attrs["caseId"] = case_id
        kr_el(proprietary, "caseHeader", **header_attrs)
        for key, value in sorted(case.meta.extra.items()):
            kr_el(proprietary, "extra", value, name=key)

        if preserve_source_text:
            source_text = kr_el(proprietary, "sourceText")
            for tag, value in (
                ("issues", case.issues),
                ("summary", case.summary),
                ("fullText", case.full_text),
                ("refArticles", case.ref_articles),
                ("refCases", case.ref_cases),
                ("targetArticles", case.target_articles),
            ):
                if value is not None:
                    kr_el(source_text, tag, value)

    def _add_frbr(
        self,
        identification: ET.Element,
        *,
        work_uri: str,
        expression_uri: str,
        manifestation_uri: str,
        date: str,
        author_href: str,
        author_name: str,
        subtype: str,
        number: str,
        name: str,
        names,
    ) -> None:
        work = el(identification, "FRBRWork")
        el(work, "FRBRthis", value=work_uri)
        el(work, "FRBRuri", value=work_uri)
        for alias_name, alias_value in names:
            if alias_value:
                el(work, "FRBRalias", name=alias_name, value=alias_value)
        el(work, "FRBRdate", name="decision", date=date)
        el(work, "FRBRauthor", href=author_href, showAs=author_name)
        el(work, "FRBRcountry", value="kr")
        el(work, "FRBRsubtype", value=subtype)
        el(work, "FRBRnumber", value=number)
        el(work, "FRBRname", value=name)

        expression = el(identification, "FRBRExpression")
        el(expression, "FRBRthis", value=expression_uri)
        el(expression, "FRBRuri", value=expression_uri)
        el(expression, "FRBRdate", name="decision", date=date)
        el(expression, "FRBRauthor", href=author_href, showAs=author_name)
        el(expression, "FRBRlanguage", language="kor")

        manifestation = el(identification, "FRBRManifestation")
        el(manifestation, "FRBRthis", value=manifestation_uri)
        el(manifestation, "FRBRuri", value=manifestation_uri)
        el(manifestation, "FRBRdate", name="manifestation", date=date)
        el(manifestation, "FRBRauthor", href="#kr2akn", showAs="kr2akn")
        el(manifestation, "FRBRformat", value="application/xml")

    def _add_header(self, judgment: ET.Element, case: CaseDocument) -> None:
        header = el(judgment, "header")
        court = el(header, "court")
        paragraph = el(court, "p")
        paragraph.text = case.meta.court or "법원"
        for value in (case.meta.case_no, case.meta.case_name, case.meta.decision_date):
            if value:
                paragraph = el(header, "p")
                paragraph.text = value

    def _add_body(self, judgment: ET.Element, case: CaseDocument) -> None:
        period = (
            f"#period_{case.meta.decision_date.replace('-', '')}"
            if case.meta.decision_date
            else None
        )
        body = el(judgment, "judgmentBody", period=period)
        fallback = not case.sections
        sections = case.sections or [
            CaseSection(kind="motivation", heading=None, text=case.full_text or "")
        ]
        for index, section in enumerate(sections, start=1):
            tag = section.kind if section.kind in _ALLOWED_SECTION_TAGS else "background"
            attrs = {"eId": f"{tag}_{index}"}
            if fallback:
                attrs.update(kr_attrs(synthetic="true"))
            element = el(body, tag, **attrs)
            if section.heading:
                el(element, "heading", section.heading)
            add_text_blocks(element, section.text, f"{tag}_{index}")
            if len(element) == 0:
                el(element, "p")
