"""Treaty model → OASIS Akoma Ntoso 3.0 ``<treaty>`` XML.

The Korean and English expressions share one FRBR Work IRI
(``/akn/kr/treaty/{treaty_id}``) and use identical article eIds
(``art_1``, ``art_2`` ...). When an English expression is present it is the
authoritative text; the Korean expression points back to it with
``FRBRtranslation``. A Korean-only treaty is emitted as authoritative.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Optional

from kr2akn.akn import AKN_NS, XSI_NS, add_text_blocks, el, kr_el, serialize
from kr2akn.errors import ParseError
from kr2akn.treaty.reader import TreatyContent, TreatyDocument, TreatyMeta

DEFAULT_DATE = "1970-01-01"


def _article_eid(num: str, ordinal: int) -> str:
    """Derive a language-neutral ``art_{N}`` eId from 제N조 / Article N."""
    numbers = re.findall(r"\d+", num or "")
    if not numbers:
        return f"art_{ordinal}"
    if len(numbers) >= 2:
        return f"art_{int(numbers[0])}_{int(numbers[1])}"
    return f"art_{int(numbers[0])}"


def _expression_date(meta: TreatyMeta) -> str:
    return (
        meta.effective_date
        or meta.signed_date
        or meta.gazette_date
        or DEFAULT_DATE
    )


def _work_date(meta: TreatyMeta) -> str:
    return (
        meta.signed_date
        or meta.effective_date
        or meta.gazette_date
        or DEFAULT_DATE
    )


class TreatyEmitter:
    def emit(
        self,
        treaty: TreatyDocument,
        language: str = "kor",
        *,
        lang: Optional[str] = None,
    ) -> bytes:
        """Emit one expression document for ``treaty``.

        ``language``/``lang`` accepts ``kor`` or ``eng``.
        """
        resolved = (lang or language or "kor").strip().lower()
        if resolved in {"ko", "kor", "korean"}:
            lang_code = "kor"
        elif resolved in {"en", "eng", "english"}:
            lang_code = "eng"
        else:
            raise ParseError(
                f"unsupported treaty language {language!r}",
                "Use kor or eng.",
            )

        if lang_code == "eng":
            if treaty.english is None:
                raise ParseError(
                    f"treaty {treaty.meta.treaty_id} has no English text",
                    "Use language='kor' or skip the eng document.",
                )
            content = treaty.english
            authoritative = True
            has_authoritative_english = True
        else:
            content = treaty.korean
            has_authoritative_english = treaty.english is not None
            authoritative = not has_authoritative_english

        return self._emit_document(
            treaty.meta,
            content,
            lang=lang_code,
            authoritative=authoritative,
            has_authoritative_english=has_authoritative_english,
        )

    def emit_korean(self, treaty: TreatyDocument) -> bytes:
        return self.emit(treaty, language="kor")

    def emit_english(self, treaty: TreatyDocument) -> bytes:
        return self.emit(treaty, language="eng")

    def emit_both(self, treaty: TreatyDocument) -> dict[str, bytes]:
        """Return every available expression keyed by ``kor``/``eng``."""
        documents: dict[str, bytes] = {"kor": self.emit_korean(treaty)}
        if treaty.english is not None:
            documents["eng"] = self.emit_english(treaty)
        return documents

    # ---------------------------------------------------------------- document
    def _emit_document(
        self,
        meta: TreatyMeta,
        content: TreatyContent,
        *,
        lang: str,
        authoritative: bool,
        has_authoritative_english: bool,
    ) -> bytes:
        date = _expression_date(meta)
        work_uri = f"/akn/kr/treaty/{meta.treaty_id}"
        expression_uri = f"{work_uri}/{lang}@{date}"
        english_uri = f"{work_uri}/eng@{date}"
        manifestation_uri = f"{expression_uri}/main.xml"

        root = ET.Element(
            f"{{{AKN_NS}}}akomaNtoso",
            {f"{{{XSI_NS}}}schemaLocation": f"{AKN_NS} akomantoso30.xsd"},
        )
        treaty_el = el(root, "treaty", name="treaty", lang=lang)
        meta_el = el(treaty_el, "meta")
        identification = el(meta_el, "identification", source="kr2akn")
        self._add_frbr(
            identification,
            meta,
            work_uri=work_uri,
            expression_uri=expression_uri,
            english_uri=english_uri,
            manifestation_uri=manifestation_uri,
            lang=lang,
            authoritative=authoritative,
            has_authoritative_english=has_authoritative_english,
        )

        if meta.treaty_type:
            classification = el(meta_el, "classification", source="kr2akn")
            el(
                classification,
                "keyword",
                dictionary="kr:treaty-type",
                value=meta.treaty_type,
            )

        proprietary = el(meta_el, "proprietary", source="kr2akn")
        kr_el(
            proprietary,
            "treatyMeta",
            treatyId=meta.treaty_id,
            treatyNo=meta.treaty_no,
            titleKo=meta.title_ko,
            titleEn=meta.title_en,
            treatyType=meta.treaty_type,
            effectiveDate=meta.effective_date,
            signedDate=meta.signed_date,
            gazetteDate=meta.gazette_date,
            counterparty=meta.counterparty,
            internationalAlias=meta.international_alias,
            language=lang,
            expressionUri=expression_uri,
        )

        if content.preamble:
            preamble = el(treaty_el, "preamble", eId="preamble")
            add_text_blocks(preamble, content.preamble, "preamble")

        body = el(treaty_el, "body", eId="body")
        used_eids: set[str] = set()
        for ordinal, article in enumerate(content.articles, start=1):
            eid = _article_eid(article.num, ordinal)
            if eid in used_eids:
                duplicate = 2
                while f"{eid}b{duplicate}" in used_eids:
                    duplicate += 1
                eid = f"{eid}b{duplicate}"
            used_eids.add(eid)
            article_el = el(body, "article", eId=eid)
            el(article_el, "num", article.num)
            if article.heading:
                el(article_el, "heading", article.heading)
            article_content = el(article_el, "content")
            if article.text:
                add_text_blocks(
                    article_content,
                    article.text,
                    f"{eid}__content",
                )
            if len(article_content) == 0:
                el(article_content, "p")

        if content.conclusions:
            conclusions = el(treaty_el, "conclusions", eId="conclusions")
            add_text_blocks(conclusions, content.conclusions, "conclusions")

        return serialize(root)

    # ------------------------------------------------------------------- FRBR
    def _add_frbr(
        self,
        identification: ET.Element,
        meta: TreatyMeta,
        *,
        work_uri: str,
        expression_uri: str,
        english_uri: str,
        manifestation_uri: str,
        lang: str,
        authoritative: bool,
        has_authoritative_english: bool,
    ) -> None:
        work = el(identification, "FRBRWork")
        el(work, "FRBRthis", value=work_uri)
        el(work, "FRBRuri", value=work_uri)
        aliases: list[tuple[str, Optional[str]]] = [
            ("koreanTitle", meta.title_ko),
            ("englishTitle", meta.title_en),
            ("treatyNumber", meta.treaty_no),
            ("internationalAlias", meta.international_alias),
        ]
        for name, value in aliases:
            if value:
                el(work, "FRBRalias", name=name, value=value)
        el(
            work,
            "FRBRdate",
            name="signature" if meta.signed_date else "generation",
            date=_work_date(meta),
        )
        el(work, "FRBRauthor", href="#government", showAs="대한민국")
        el(work, "FRBRcountry", value="kr")
        el(work, "FRBRsubtype", value=meta.treaty_type or "treaty")
        el(work, "FRBRnumber", value=meta.treaty_id)
        el(
            work,
            "FRBRname",
            value=meta.title_ko or meta.title_en or meta.treaty_id,
        )

        expression = el(identification, "FRBRExpression")
        el(expression, "FRBRthis", value=expression_uri)
        el(expression, "FRBRuri", value=expression_uri)
        el(
            expression,
            "FRBRdate",
            name="effective",
            date=_expression_date(meta),
        )
        el(expression, "FRBRauthor", href="#government", showAs="대한민국")
        el(
            expression,
            "FRBRauthoritative",
            value="true" if authoritative else "false",
        )
        el(expression, "FRBRlanguage", language=lang)
        if lang == "kor" and has_authoritative_english:
            el(
                expression,
                "FRBRtranslation",
                href=english_uri,
                fromLanguage="eng",
                authoritative="false",
            )

        manifestation = el(identification, "FRBRManifestation")
        el(manifestation, "FRBRthis", value=manifestation_uri)
        el(manifestation, "FRBRuri", value=manifestation_uri)
        el(
            manifestation,
            "FRBRdate",
            name="manifestation",
            date=_expression_date(meta),
        )
        el(manifestation, "FRBRauthor", href="#kr2akn", showAs="kr2akn")
        el(manifestation, "FRBRformat", value="application/xml")


def emit_treaty_akn(
    treaty: TreatyDocument,
    language: str = "kor",
    *,
    lang: Optional[str] = None,
) -> bytes:
    return TreatyEmitter().emit(treaty, language=language, lang=lang)


def emit_treaty(
    treaty: TreatyDocument,
    language: str = "kor",
    *,
    lang: Optional[str] = None,
) -> bytes:
    return emit_treaty_akn(treaty, language, lang=lang)


def emit_treaty_xml(
    treaty: TreatyDocument,
    language: str = "kor",
    *,
    lang: Optional[str] = None,
) -> bytes:
    return emit_treaty_akn(treaty, language, lang=lang)


def emit_treaty_documents(treaty: TreatyDocument) -> dict[str, bytes]:
    return TreatyEmitter().emit_both(treaty)


__all__ = [
    "TreatyEmitter",
    "emit_treaty",
    "emit_treaty_akn",
    "emit_treaty_documents",
    "emit_treaty_xml",
]
