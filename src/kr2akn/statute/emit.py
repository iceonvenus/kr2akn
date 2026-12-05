"""RawLaw → OASIS Akoma Ntoso ``act`` XML.

The emitter maps the Korean hierarchy 1:1:

    PART → part, CHAPTER → chapter, SECTION → section,
    SUBSECTION → subsection, HCONTAINER → hcontainer,
    ARTICLE → article, PARAGRAPH → paragraph, POINT → point, INDENT → indent

Bylaws and annexes are emitted as ``hcontainer`` and
``attachments/attachment/doc/mainBody`` respectively. Every emitted unit keeps
the raw Korean display number in ``<num>`` and the structural path in ``eId``.
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Iterable, Optional

import xml.etree.ElementTree as ET

from kr2akn.akn import (
    AKN_NS,
    XSI_NS,
    add_authorial_notes,
    add_rich_text_blocks,
    add_text_blocks,
    el,
    kr_attrs,
    kr_el,
    serialize,
)
from kr2akn.citations.inline import AmendmentContext
from kr2akn.citations.resolve import Chain, LawIndex
from kr2akn.model import Annex, Bylaw, LawMeta, RawLaw, Unit
from kr2akn.statute.table import parse_annex_blocks

if TYPE_CHECKING:
    from kr2akn.case.index import CaseIndex

_TAG_BY_LEVEL = {
    "PART": "part",
    "CHAPTER": "chapter",
    "SECTION": "section",
    "SUBSECTION": "subsection",
    "HCONTAINER": "hcontainer",
    "ARTICLE": "article",
    "PARAGRAPH": "paragraph",
    "POINT": "point",
    "INDENT": "indent",
}


def _bylaw_article_paths(articles: Iterable[Unit]) -> dict[tuple[int, int], str]:
    """Map a bylaw's Korean article number to its ordinal ``eId`` path."""
    paths: dict[tuple[int, int], str] = {}
    for article in articles:
        chain = Chain.parse(article.num)
        if chain is None:
            continue
        if chain.hang is not None or chain.ho is not None or chain.mok is not None:
            continue
        paths[(chain.jo, chain.branch)] = article.path
    return paths


class StatuteEmitter:
    def __init__(self, case_index: "CaseIndex | None" = None) -> None:
        self.case_index = case_index
        self._wid_by_path: dict[str, str] = {}
        self._index: LawIndex | None = None
        self._law_date: str | None = None
        self._law_meta: LawMeta | None = None
        self._periods: list[tuple[str, str | None]] = []
        self._proprietary: ET.Element | None = None
        self._preserve_source_text = False

    def emit(
        self,
        law: RawLaw,
        *,
        case_index: "CaseIndex | None" = None,
        preserve_source_text: bool = False,
    ) -> bytes:
        self._wid_by_path = self._build_wid_map(law)
        index = case_index if case_index is not None else self.case_index
        self._index = LawIndex(law, case_index=index)
        self._law_meta = law.meta
        self._law_date = law.meta.effective_date or law.meta.promulgation_date
        self._periods = self._collect_periods(law)
        self._preserve_source_text = preserve_source_text
        root = ET.Element(
            f"{{{AKN_NS}}}akomaNtoso",
            {
                f"{{{XSI_NS}}}schemaLocation": f"{AKN_NS} akomantoso30.xsd",
            },
        )
        act = el(root, "act", name=law.meta.law_name)
        self._add_meta(act, law.meta)
        if self._preserve_source_text:
            self._add_source_texts(law)
        body = el(
            act,
            "body",
            eId="body",
            period=self._period_ref(
                law.meta.effective_date or law.meta.promulgation_date,
                law.meta.effective_end_date,
            ),
        )
        self._add_units(body, law.units)
        self._add_bylaws(body, law.bylaws)
        self._add_attachments(act, law)
        self._add_components(act, law)
        return serialize(root)

    # ------------------------------------------------------------------ meta
    def _add_meta(self, act: ET.Element, meta: LawMeta) -> None:
        meta_el = el(act, "meta")
        identification = el(meta_el, "identification", source="kr2akn")
        self._add_frbr(
            identification,
            work_uri=f"/akn/kr/act/{meta.law_id}",
            expression_uri=f"/akn/kr/act/{meta.law_id}/kor@{meta.effective_date or meta.promulgation_date or '1970-01-01'}",
            manifestation_uri=f"/akn/kr/act/{meta.law_id}/kor@{meta.effective_date or meta.promulgation_date or '1970-01-01'}/main.xml",
            work_date=meta.promulgation_date or meta.effective_date or "1970-01-01",
            expression_date=meta.effective_date or meta.promulgation_date or "1970-01-01",
            manifestation_date=meta.effective_date or meta.promulgation_date or "1970-01-01",
            author_href="#ministry",
            author_name=meta.ministry or "대한민국",
            country="kr",
            subtype=meta.law_type or "법률",
            number=meta.law_id,
            name=meta.law_name,
            names=[
                ("kor", meta.law_name),
                ("shortTitle", meta.short_name),
                ("englishTitle", meta.law_name_english),
                ("hanjaTitle", meta.law_name_hanja),
            ],
            language="kor",
        )

        classification = el(meta_el, "classification", source="kr2akn")
        el(
            classification,
            "keyword",
            dictionary="kr:law-type",
            value=meta.law_type or "법률",
        )

        self._add_temporal(meta_el, meta)

        proprietary = el(meta_el, "proprietary", source="kr2akn")
        self._proprietary = proprietary
        kr_el(
            proprietary,
            "lawMeta",
            lawId=meta.law_id,
            lawKey=meta.law_key,
            lawName=meta.law_name,
            lawType=meta.law_type,
            lawTypeCode=meta.law_type_code,
            ministry=meta.ministry,
            ministryCode=meta.ministry_code,
            promulgationDate=meta.promulgation_date,
            promulgationNo=meta.promulgation_no,
            effectiveDate=meta.effective_date,
            effectiveEndDate=meta.effective_end_date,
            revisionType=meta.revision_type,
            language=meta.language,
            sourceUrl=meta.source_url,
            rawPath=meta.raw_path,
            rawSha256=meta.raw_sha256,
            fetchedAt=meta.fetched_at,
            schemaVersion="kr2akn.raw-law.v1",
        )
        if meta.departments:
            departments = kr_el(proprietary, "departments")
            for department in meta.departments:
                kr_el(
                    departments,
                    "department",
                    key=department.get("key"),
                    name=department.get("name"),
                    ministry=department.get("ministry"),
                    ministryCode=department.get("ministry_code"),
                    contact=department.get("contact"),
                )
        if meta.contact_department_raw:
            kr_el(proprietary, "contactDepartment").text = meta.contact_department_raw
        for key, value in sorted(meta.extra.items()):
            kr_el(proprietary, "extra", value, name=key)

    def _add_source_texts(self, law: RawLaw) -> None:
        if self._proprietary is None:
            return
        source_texts = kr_el(self._proprietary, "sourceTexts")
        for index, bylaw in enumerate(law.bylaws, start=1):
            eid = f"hcontainer_buchik_{index}"
            if bylaw.text is not None:
                kr_el(source_texts, "bylawText", bylaw.text, eId=eid)
            if bylaw.preamble is not None:
                kr_el(source_texts, "bylawPreamble", bylaw.preamble, eId=eid)
        for index, annex in enumerate(law.annexes, start=1):
            if annex.text is not None:
                kr_el(source_texts, "annexText", annex.text, index=str(index))
        if law.amendment_text is not None:
            kr_el(source_texts, "amendmentText", law.amendment_text)
        if law.amendment_reason is not None:
            kr_el(source_texts, "amendmentReason", law.amendment_reason)

    # ------------------------------------------------------------- temporal
    @staticmethod
    def _period_id(date: str, end: str | None = None) -> str:
        base = f"period_{date.replace('-', '')}"
        return f"{base}_{end.replace('-', '')}" if end else base

    def _period_ref(self, date: str | None, end: str | None = None) -> str | None:
        return f"#{self._period_id(date, end)}" if date else None

    @staticmethod
    def _collect_periods(law: RawLaw) -> list[tuple[str, str | None]]:
        periods: set[tuple[str, str | None]] = set()

        def add(start: str | None, end: str | None) -> None:
            if not start:
                return
            periods.add((start, end if end and end >= start else None))

        add(law.meta.promulgation_date, None)
        if (
            law.meta.effective_date
            and law.meta.effective_date == law.meta.promulgation_date
        ):
            periods.discard((law.meta.effective_date, None))
        add(law.meta.effective_date, law.meta.effective_end_date)
        for unit in law.iter_units():
            add(unit.effective_date, unit.effective_end_date)
        return sorted(periods, key=lambda item: (item[0], item[1] or ""))

    def _add_temporal(self, meta_el: ET.Element, meta: LawMeta) -> None:
        if not self._periods:
            return
        lifecycle = el(meta_el, "lifecycle", source="kr2akn")
        document_dates = {meta.promulgation_date, meta.effective_date}
        starts = sorted({start for start, _end in self._periods})
        ends = sorted({end for _start, end in self._periods if end})
        for date in starts:
            compact = date.replace("-", "")
            el(
                lifecycle,
                "eventRef",
                eId=f"event_{compact}",
                date=date,
                type="generation" if date in document_dates else "amendment",
                source="#kr2akn",
            )
        for date in ends:
            compact = date.replace("-", "")
            el(
                lifecycle,
                "eventRef",
                eId=f"event_{compact}",
                date=date,
                type="repeal",
                source="#kr2akn",
            )
        temporal = el(meta_el, "temporalData", source="kr2akn")
        for start, end in self._periods:
            group = el(temporal, "temporalGroup", eId=self._period_id(start, end))
            attrs = {"start": f"#event_{start.replace('-', '')}"}
            if end:
                attrs["end"] = f"#event_{end.replace('-', '')}"
            el(group, "timeInterval", **attrs)

    def _add_frbr(
        self,
        identification: ET.Element,
        *,
        work_uri: str,
        expression_uri: str,
        manifestation_uri: str,
        work_date: str,
        expression_date: str,
        manifestation_date: str,
        author_href: str,
        author_name: str,
        country: str,
        subtype: str,
        number: str,
        name: str,
        names: Iterable[tuple[str, Optional[str]]],
        language: str,
    ) -> None:
        work = el(identification, "FRBRWork")
        el(work, "FRBRthis", value=work_uri)
        el(work, "FRBRuri", value=work_uri)
        for alias_name, alias_value in names:
            if alias_value:
                el(work, "FRBRalias", name=alias_name, value=alias_value)
        el(work, "FRBRdate", name="promulgation", date=work_date)
        el(work, "FRBRauthor", href=author_href, showAs=author_name)
        el(work, "FRBRcountry", value=country)
        el(work, "FRBRsubtype", value=subtype)
        el(work, "FRBRnumber", value=number)
        el(work, "FRBRname", value=name)

        expression = el(identification, "FRBRExpression")
        el(expression, "FRBRthis", value=expression_uri)
        el(expression, "FRBRuri", value=expression_uri)
        el(expression, "FRBRdate", name="effective", date=expression_date)
        el(expression, "FRBRauthor", href=author_href, showAs=author_name)
        el(expression, "FRBRlanguage", language=language)

        manifestation = el(identification, "FRBRManifestation")
        el(manifestation, "FRBRthis", value=manifestation_uri)
        el(manifestation, "FRBRuri", value=manifestation_uri)
        el(manifestation, "FRBRdate", name="manifestation", date=manifestation_date)
        el(manifestation, "FRBRauthor", href="#kr2akn", showAs="kr2akn")
        el(manifestation, "FRBRformat", value="application/xml")

    # ----------------------------------------------------------------- units
    def _build_wid_map(self, law: RawLaw) -> dict[str, str]:
        keys = Counter(unit.source_key for unit in law.iter_units() if unit.source_key)
        return {
            unit.path: f"{unit.level.lower()}_{unit.source_key}"
            for unit in law.iter_units()
            if unit.source_key and keys[unit.source_key] == 1
        }

    def _add_units(
        self,
        parent: ET.Element,
        units: Iterable[Unit],
        *,
        rich: bool = True,
        scope: str = "main",
        amendment: AmendmentContext | None = None,
    ) -> None:
        for unit in units:
            tag = _TAG_BY_LEVEL.get(unit.level)
            if tag is None:
                continue
            attrs = {"eId": unit.path}
            if unit.path in self._wid_by_path:
                attrs["wId"] = self._wid_by_path[unit.path]
            if unit.effective_date and unit.effective_date != self._law_date:
                attrs["period"] = self._period_ref(
                    unit.effective_date, unit.effective_end_date
                )
            attrs.update(kr_attrs(
                sourceKey=unit.source_key,
                revisionType=unit.revision_type,
                changed=(
                    "true" if unit.changed is True
                    else "false" if unit.changed is False
                    else None
                ),
                movedFrom=unit.moved_from,
                movedTo=unit.moved_to,
                effectiveDate=(
                    unit.effective_date
                    if unit.effective_date and unit.effective_date == self._law_date
                    else None
                ),
                effectiveEndDate=unit.effective_end_date,
            ))
            if unit.level == "HCONTAINER":
                display = " ".join(part for part in (unit.num, unit.heading) if part)
                attrs["name"] = display or unit.path

            element = el(parent, tag, **attrs)
            if unit.num:
                el(element, "num", unit.num)
            if unit.heading:
                el(element, "heading", unit.heading)

            if unit.children:
                if unit.text or unit.notes:
                    intro = el(element, "intro")
                    if rich:
                        add_rich_text_blocks(
                            intro,
                            unit.text,
                            f"{unit.path}__intro",
                            self._index,
                            unit,
                            scope=scope,
                            amendment=amendment,
                        )
                    else:
                        add_text_blocks(intro, unit.text, f"{unit.path}__intro")
                    add_authorial_notes(intro, unit.notes, f"{unit.path}__intro")
                self._add_units(
                    element,
                    unit.children,
                    rich=rich,
                    scope=scope,
                    amendment=amendment,
                )
            else:
                content = el(element, "content")
                if rich:
                    add_rich_text_blocks(
                        content,
                        unit.text,
                        f"{unit.path}__content",
                        self._index,
                        unit,
                        scope=scope,
                        amendment=amendment,
                    )
                else:
                    add_text_blocks(content, unit.text, f"{unit.path}__content")
                add_authorial_notes(content, unit.notes, f"{unit.path}__content")
                if len(content) == 0:
                    el(content, "p")

    # --------------------------------------------------------------- bylaws
    def _add_bylaws(self, body: ET.Element, bylaws: Iterable[Bylaw]) -> None:
        law_meta = self._law_meta
        for index, bylaw in enumerate(bylaws, start=1):
            eid = f"hcontainer_buchik_{index}"
            container = el(
                body,
                "hcontainer",
                name="부칙",
                eId=eid,
                **kr_attrs(
                    key=bylaw.key,
                    promulgationDate=bylaw.promulgation_date,
                    promulgationNo=bylaw.promulgation_no,
                ),
            )
            el(container, "heading", "부칙")
            amendment = AmendmentContext(
                law_id=law_meta.law_id if law_meta else "",
                promulgation_no=(
                    bylaw.promulgation_no
                    or (law_meta.promulgation_no if law_meta else None)
                ),
                bylaw_eid=eid,
                bylaw_articles=_bylaw_article_paths(bylaw.articles),
            )
            if bylaw.articles:
                if bylaw.preamble:
                    intro = el(container, "intro")
                    add_rich_text_blocks(
                        intro,
                        bylaw.preamble,
                        f"{eid}__intro",
                        self._index,
                        scope="bylaw",
                        amendment=amendment,
                    )
                self._add_units(
                    container,
                    bylaw.articles,
                    scope="bylaw",
                    amendment=amendment,
                )
                continue
            content = el(container, "content")
            add_rich_text_blocks(
                content,
                bylaw.text,
                f"{eid}__content",
                self._index,
                scope="bylaw",
                amendment=amendment,
            )
            if len(content) == 0:
                el(content, "p")

    # ------------------------------------------------------------ attachments
    def _add_attachments(self, act: ET.Element, law: RawLaw) -> None:
        if not law.annexes:
            return
        attachments = el(act, "attachments")
        for index, annex in enumerate(law.annexes, start=1):
            attachment = el(attachments, "attachment", GUID=f"att_byulpyo_{index}")
            doc = el(attachment, "doc", name=annex.label)
            meta = el(doc, "meta")
            identification = el(meta, "identification", source="kr2akn")
            self._add_annex_frbr(identification, law.meta, annex, index)
            proprietary = el(meta, "proprietary", source="kr2akn")
            kr_el(
                proprietary,
                "annexMeta",
                label=annex.label,
                number=str(annex.number) if annex.number is not None else None,
                branch=str(annex.branch) if annex.branch is not None else None,
                title=annex.title,
                titleRaw=annex.title_raw,
                kind=annex.kind,
                key=annex.key,
                effectiveDate=annex.effective_date,
            )
            if annex.file_links:
                links = kr_el(proprietary, "fileLinks")
                for key, value in sorted(annex.file_links.items()):
                    kr_el(links, "link", value, name=key)
            if annex.file_names:
                names = kr_el(proprietary, "fileNames")
                for key, value in sorted(annex.file_names.items()):
                    kr_el(names, "fileName", value, name=key)

            main_body = el(doc, "mainBody", eId=f"mainBody_byulpyo_{index}")
            if annex.title:
                el(main_body, "heading", annex.title)
            self._add_annex_blocks(main_body, annex, index)

    def _add_annex_frbr(
        self,
        identification: ET.Element,
        law_meta: LawMeta,
        annex: Annex,
        index: int,
    ) -> None:
        base = f"/akn/kr/act/{law_meta.law_id}/annex/{index}"
        date = annex.effective_date or law_meta.effective_date or law_meta.promulgation_date or "1970-01-01"
        self._add_frbr(
            identification,
            work_uri=base,
            expression_uri=f"{base}/kor@{date}",
            manifestation_uri=f"{base}/kor@{date}/main.xml",
            work_date=date,
            expression_date=date,
            manifestation_date=date,
            author_href="#ministry",
            author_name=law_meta.ministry or "대한민국",
            country="kr",
            subtype="annex",
            number=annex.key or str(index),
            name=annex.title or annex.label,
            names=[("label", annex.label), ("title", annex.title)],
            language="kor",
        )

    def _add_annex_blocks(self, main_body: ET.Element, annex: Annex, index: int) -> None:
        prefix = f"byulpyo_{index}"
        blocks = parse_annex_blocks(annex.text)
        if not blocks:
            el(main_body, "p")
            return
        table_index = 0
        paragraph_index = 0
        for block in blocks:
            if block["type"] == "p":
                paragraph_index += 1
                paragraph = el(main_body, "p", eId=f"{prefix}__p_{paragraph_index}")
                paragraph.text = block["text"]
            elif block["type"] == "table":
                table_index += 1
                table_eid = f"{prefix}__table_{table_index}"
                table = el(main_body, "table", eId=table_eid)
                for row_index, row in enumerate(block["rows"], start=1):
                    tr_eid = f"{table_eid}__tr_{row_index}"
                    tr = el(table, "tr", eId=tr_eid)
                    cell_tag = "th" if row.get("header") else "td"
                    for cell_index, cell_data in enumerate(row["cells"], start=1):
                        attrs = {"eId": f"{tr_eid}__{cell_tag}_{cell_index}"}
                        if int(cell_data.get("colspan", 1)) > 1:
                            attrs["colspan"] = str(cell_data["colspan"])
                        if int(cell_data.get("rowspan", 1)) > 1:
                            attrs["rowspan"] = str(cell_data["rowspan"])
                        cell = el(tr, cell_tag, **attrs)
                        paragraph = el(cell, "p")
                        paragraph.text = cell_data.get("text", "")

    # ------------------------------------------------------------- components
    def _add_components(self, act: ET.Element, law: RawLaw) -> None:
        documents = []
        if law.amendment_text:
            documents.append(("개정문", law.amendment_text))
        if law.amendment_reason:
            documents.append(("제개정이유", law.amendment_reason))
        if not documents:
            return
        components = el(act, "components", eId="components")
        for index, (name, text) in enumerate(documents, start=1):
            slug = f"component_{index}"
            component = el(components, "component", GUID=f"cmp_{slug}")
            el(component, "heading", name)
            doc = el(component, "doc", name=name)
            meta = el(doc, "meta")
            identification = el(meta, "identification", source="kr2akn")
            base = f"/akn/kr/act/{law.meta.law_id}/component/{slug}"
            date = law.meta.effective_date or law.meta.promulgation_date or "1970-01-01"
            self._add_frbr(
                identification,
                work_uri=base,
                expression_uri=f"{base}/kor@{date}",
                manifestation_uri=f"{base}/kor@{date}/main.xml",
                work_date=date,
                expression_date=date,
                manifestation_date=date,
                author_href="#ministry",
                author_name=law.meta.ministry or "대한민국",
                country="kr",
                subtype="component",
                number=slug,
                name=name,
                names=[("name", name)],
                language="kor",
            )
            main_body = el(doc, "mainBody", eId=f"mainBody_{slug}")
            amendment = AmendmentContext(
                law_id=law.meta.law_id,
                promulgation_no=law.meta.promulgation_no,
            )
            add_rich_text_blocks(
                main_body,
                text,
                f"mainBody_{slug}",
                self._index,
                scope="amendment",
                amendment=amendment,
            )
            if len(main_body) == 0:
                el(main_body, "p")
