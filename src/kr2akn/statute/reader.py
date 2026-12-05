"""Raw Korean statute XML → typed intermediate model.

The reader is deliberately schema-first: it keeps the raw field values in
``Unit.raw`` so the normalized JSON can be inspected before AKN emission.

Supported raw shape (법제처 eflaw):

    <법령 법령키="...">
      <기본정보>...</기본정보>
      <조문>
        <조문단위>  <!-- heading: 조문여부=전문 -->
        <조문단위>  <!-- article: 조문여부=조문 -->
          <항><호><목/></호></항>
        </조문단위>
      </조문>
      <부칙><부칙단위>...</부칙단위></부칙>
      <개정문>...</개정문>
      <제개정이유>...</제개정이유>
    </법령>

The parser does not depend on PostgreSQL, JSONL, or any legacy loader.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Optional

from kr2akn.errors import ParseError
from kr2akn.model import Annex, Bylaw, LawMeta, RawLaw, Unit
from kr2akn.normalize import (
    ascii_label,
    clean_text,
    extract_article_title,
    extract_heading_lines,
    parse_article_label,
    parse_circled,
    parse_date,
    parse_int,
    split_revision_notes,
    strip_article_lead,
    strip_leading_marker,
)

_HEADING_LEVEL = {
    "편": ("PART", "part"),
    "장": ("CHAPTER", "chp"),
    "절": ("SECTION", "sec"),
    "관": ("SUBSECTION", "subsec"),
    # Some eflaw documents use "제1항 협의상 파양" as a heading below a 관.
    # It is not an article paragraph; it is a generic hierarchy container.
    "항": ("HCONTAINER", "hc_hang"),
}

_HEADING_PARENT = {
    "PART": None,
    "CHAPTER": ("PART",),
    "SECTION": ("CHAPTER", "PART"),
    "SUBSECTION": ("SECTION", "CHAPTER", "PART"),
    "HCONTAINER": ("SUBSECTION", "SECTION", "CHAPTER", "PART"),
}


def strip_ns(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def element_text(element: Optional[ET.Element]) -> str:
    if element is None:
        return ""
    return "".join(element.itertext())


def direct_children(element: ET.Element, tag: str) -> list[ET.Element]:
    return [child for child in list(element) if strip_ns(child.tag) == tag]


def first_child(element: ET.Element, tag: str) -> Optional[ET.Element]:
    for child in list(element):
        if strip_ns(child.tag) == tag:
            return child
    return None


def child_text(element: ET.Element, tag: str) -> str:
    child = first_child(element, tag)
    return clean_text(element_text(child)) or "" if child is not None else ""


def child_date(element: ET.Element, *tags: str) -> Optional[str]:
    for tag in tags:
        value = child_text(element, tag)
        if value:
            return parse_date(value)
    return None


def preserve_text(element: Optional[ET.Element]) -> str:
    """Return text with internal spacing intact.

    별표 box-drawing tables use runs of spaces as column geometry, so the
    whitespace-collapsing ``clean_text`` must not be applied to them.
    """
    if element is None:
        return ""
    text = element_text(element)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
    return text.strip("\n")


def _first_date(values: dict[str, str], *keys: str) -> Optional[str]:
    for key in keys:
        value = values.get(key)
        if value:
            return parse_date(value)
    return None


def raw_fields(element: ET.Element) -> dict[str, str]:
    fields: dict[str, str] = {}
    for child in list(element):
        tag = strip_ns(child.tag)
        value = clean_text(element_text(child))
        if value:
            fields[tag] = value
    return fields


_BYLAW_ARTICLE_RE = re.compile(
    r"^제\s*(\d+)\s*조(?:\s*의\s*(\d+))?\s*(?:\(([^)]*)\))?\s*(.*)$",
    re.DOTALL,
)


def parse_bylaw_articles(text: str, index: int) -> tuple[Optional[str], list[Unit]]:
    """Split a 부칙 text blob into article-level units.

    The raw eflaw shape stores 부칙 as one text blob. We only split at
    ``제N조(제목)`` boundaries; paragraph/point parsing inside a bylaw is left
    as text for now.
    """
    blocks = [block.strip() for block in re.split(r"\n\s*\n", text) if block.strip()]
    preamble_parts: list[str] = []
    articles: list[Unit] = []
    current: Optional[Unit] = None

    for block in blocks:
        match = _BYLAW_ARTICLE_RE.match(block)
        if match:
            jo_no = int(match.group(1))
            branch = int(match.group(2) or 0)
            title = clean_text(match.group(3)) or None
            body = clean_text(match.group(4)) or None
            num = f"제{jo_no}조" + (f"의{branch}" if branch else "")
            # Bylaw text can repeat article numbers inside amendment clauses
            # (e.g. 제6조 ... 제7조 ... 제7조 생략). Use the ordinal for the
            # structural path so eIds stay unique; <num> keeps the Korean number.
            seq = len(articles) + 1
            path = f"hcontainer_buchik_{index}__art_{seq}"
            current = Unit(
                level="ARTICLE",
                path=path,
                num=num,
                heading=title,
                text=body,
            )
            articles.append(current)
            continue

        if current is not None:
            current.text = clean_text(
                "\n\n".join(part for part in (current.text, block) if part)
            )
        else:
            preamble_parts.append(block)

    preamble = clean_text("\n\n".join(preamble_parts)) if preamble_parts else None
    return preamble, articles


class StatuteReader:
    def __init__(self, *, keep_raw: bool = True) -> None:
        self._preamble_seq = 0
        # Every eId path segment already handed out in this document. Raw eflaw
        # repeats labels in practice (two "제3장", five "호번호 1." in a 선서,
        # "호번호 0." cut from "0.5밀리그램", a heading that carries the number
        # of the article below it), and AKN requires eIds to be unique.
        self._used_paths: set[str] = set()
        self.keep_raw = keep_raw

    def _claim_path(self, parent: Optional[str], segment: str) -> str:
        """Return ``parent__segment``, suffixing repeats with ``bN``.

        The first occurrence keeps the plain path, so documents whose source
        labels are already unique are unaffected. Later duplicates get the
        grammar-valid ``<segment>b2``, ``<segment>b3``, ... form, in document
        order. ``<num>`` still shows the Korean label.
        """
        path = self._join_path(parent, segment)
        if path not in self._used_paths:
            self._used_paths.add(path)
            return path
        duplicate = 2
        while self._join_path(parent, f"{segment}b{duplicate}") in self._used_paths:
            duplicate += 1
        path = self._join_path(parent, f"{segment}b{duplicate}")
        self._used_paths.add(path)
        return path

    # ------------------------------------------------------------------ meta
    def parse_meta(
        self,
        root: ET.Element,
        *,
        fallback_law_id: str | None = None,
        source_url: str | None = None,
        raw_path: str | None = None,
        raw_sha256: str | None = None,
        fetched_at: str | None = None,
    ) -> LawMeta:
        basic = first_child(root, "기본정보")
        if basic is None:
            raise ParseError("기본정보 element not found", "Is this an eflaw XML document?")

        values: dict[str, str] = {}
        attrs: dict[str, dict[str, str]] = {}
        for child in list(basic):
            tag = strip_ns(child.tag)
            values[tag] = clean_text(element_text(child)) or ""
            attrs[tag] = dict(child.attrib)

        law_id = values.get("법령ID") or fallback_law_id
        law_name = values.get("법령명_한글") or values.get("법령명")
        if not law_id:
            raise ParseError("법령ID not found", "Pass --law-id or use a complete eflaw response.")
        if not law_name:
            raise ParseError("법령명_한글 not found", "The eflaw response is missing the law name.")

        known = {
            "법령ID", "법령명_한글", "법령명", "법령명_한자", "법령명_영어", "법령명약칭",
            "법종구분", "소관부처", "공포일자", "공포번호", "시행일자", "제개정구분",
            "언어", "공포법령여부", "연락부서", "전화번호", "편장절관", "공동부령정보",
            "부서단위",
        }
        extra = {key: value for key, value in values.items() if key not in known and value}

        departments: list[dict[str, str]] = []
        # eflaw nests departments under <연락부서>, not directly under <기본정보>.
        for department in basic.iter():
            if strip_ns(department.tag) != "부서단위":
                continue
            name = child_text(department, "부서명")
            if not name:
                continue
            departments.append({
                "key": department.attrib.get("부서키") or "",
                "name": name,
                "ministry": child_text(department, "소관부처명"),
                "ministry_code": child_text(department, "소관부처코드"),
                "contact": child_text(department, "부서연락처"),
            })

        law_type = values.get("법종구분") or None
        law_type_code = attrs.get("법종구분", {}).get("법종구분코드") or None
        ministry = values.get("소관부처") or None
        ministry_code = attrs.get("소관부처", {}).get("소관부처코드") or None

        return LawMeta(
            law_id=law_id,
            law_key=root.attrib.get("법령키") or None,
            law_name=law_name,
            law_name_hanja=values.get("법령명_한자") or None,
            law_name_english=values.get("법령명_영어") or None,
            short_name=values.get("법령명약칭") or None,
            law_type=law_type,
            law_type_code=law_type_code,
            ministry=ministry,
            ministry_code=ministry_code,
            promulgation_date=parse_date(values.get("공포일자")),
            promulgation_no=values.get("공포번호") or None,
            effective_date=parse_date(values.get("시행일자")),
            effective_end_date=_first_date(
                values,
                "시행종료일자",
                "효력종료일자",
                "폐지일자",
                "폐지일",
                "종료일자",
            ),
            revision_type=values.get("제개정구분") or None,
            language=values.get("언어") or None,
            source_url=source_url,
            raw_path=raw_path,
            raw_sha256=raw_sha256,
            fetched_at=fetched_at,
            departments=departments,
            contact_department_raw=values.get("연락부서") or None,
            extra=extra,
        )

    # ----------------------------------------------------------------- units
    def parse(self, xml_bytes: bytes, **meta_kwargs) -> RawLaw:
        try:
            root = ET.fromstring(xml_bytes)
        except ET.ParseError as exc:
            raise ParseError(f"raw XML parse failed: {exc}") from exc
        if strip_ns(root.tag) != "법령":
            raise ParseError(
                f"unexpected root element: {strip_ns(root.tag)}",
                "Expected the eflaw <법령> root.",
            )

        meta = self.parse_meta(root, **meta_kwargs)
        units = self._parse_units(root)
        bylaws = self._parse_bylaws(root)
        annexes = self._parse_annexes(root)
        amendment_text = self._parse_amendment_text(root)
        amendment_reason = self._parse_amendment_reason(root)

        return RawLaw(
            meta=meta,
            units=units,
            bylaws=bylaws,
            annexes=annexes,
            amendment_text=amendment_text,
            amendment_reason=amendment_reason,
        )

    def _parse_units(self, root: ET.Element) -> list[Unit]:
        article_container = first_child(root, "조문")
        if article_container is not None:
            nodes = direct_children(article_container, "조문단위")
        else:
            nodes = [node for node in root.iter() if strip_ns(node.tag) == "조문단위"]

        roots: list[Unit] = []
        ctx: dict[str, Optional[Unit]] = {
            "PART": None, "CHAPTER": None, "SECTION": None, "SUBSECTION": None,
        }

        for node in nodes:
            flag = child_text(node, "조문여부")
            body = child_text(node, "조문내용")
            label = child_text(node, "조문번호")
            # Only "전문" nodes are headings. An article body may legitimately
            # start with a quoted "제1항 ..." phrase; it must not become a
            # heading.
            headings = []
            if flag in ("전문", ""):
                headings = extract_heading_lines(body)
                if not headings:
                    headings = extract_heading_lines(label)

            if headings:
                for kind, number, branch, num_text, title in headings:
                    level, prefix = _HEADING_LEVEL[kind]
                    self._reset_lower_context(ctx, level)
                    parent = self._deepest_parent(ctx, level)
                    segment = f"{prefix}_{number}" + (f"-{branch}" if branch else "")
                    path = self._claim_path(parent.path if parent else None, segment)
                    unit = Unit(
                        level=level,
                        path=path,
                        num=num_text,
                        heading=title or None,
                        source_key=child_text(node, "조문키") or None,
                        effective_date=parse_date(child_text(node, "조문시행일자")),
                        effective_end_date=child_date(
                            node,
                            "조문시행종료일자",
                            "조문효력종료일자",
                            "조문폐지일자",
                        ),
                        revision_type=child_text(node, "조문제개정유형") or None,
                        changed=self._yes_no(child_text(node, "조문변경여부")),
                        moved_from=child_text(node, "조문이동이전") or None,
                        moved_to=child_text(node, "조문이동이후") or None,
                        notes=self._notes(node),
                        raw=raw_fields(node) if self.keep_raw else {},
                    )
                    (parent.children if parent else roots).append(unit)
                    ctx[level] = unit
                continue

            article = self._parse_article(node, ctx)
            if article is None:
                continue
            parent = self._deepest_parent(ctx, "ARTICLE")
            (parent.children if parent else roots).append(article)

        return roots

    def _parse_article(self, node: ET.Element, ctx: dict[str, Optional[Unit]]) -> Optional[Unit]:
        body = child_text(node, "조문내용")
        label = child_text(node, "조문번호")
        branch_text = child_text(node, "조문가지번호")
        flag = child_text(node, "조문여부")

        parsed = parse_article_label(f"제{label}조" + (f"의{branch_text}" if branch_text else ""))
        if parsed is None:
            parsed = parse_article_label(body)
        if parsed is None:
            if flag == "전문" or label == "0":
                article_no, branch = 0, 0
            else:
                return None
        else:
            article_no, branch = parsed

        heading = child_text(node, "조문제목") or extract_article_title(body)
        title_from_body = extract_article_title(body)
        if title_from_body and not heading:
            heading = title_from_body
        text = strip_article_lead(body)
        text, notes = split_revision_notes(text)
        notes = notes + self._notes(node)

        num_text = f"제{article_no}조" if branch == 0 else f"제{article_no}조의{branch}"
        if article_no == 0:
            num_text = "전문"

        parent = self._deepest_parent(ctx, "ARTICLE")
        if article_no == 0:
            # Several "전문" nodes can occur in one act (e.g. the Constitution:
            # preamble, enactment date, promulgation date). art_0 alone is not
            # unique, so use the grammar-valid art_0bN form.
            self._preamble_seq += 1
            segment = f"art_0b{self._preamble_seq}"
        else:
            segment = f"art_{article_no}" if branch == 0 else f"art_{article_no}-{branch}"
        article_path = self._claim_path(parent.path if parent else None, segment)
        article = Unit(
            level="ARTICLE",
            path=article_path,
            num=num_text,
            heading=heading or None,
            text=text or None,
            source_key=child_text(node, "조문키") or None,
            effective_date=parse_date(child_text(node, "조문시행일자")),
            effective_end_date=child_date(
                node,
                "조문시행종료일자",
                "조문효력종료일자",
                "조문폐지일자",
            ),
            revision_type=child_text(node, "조문제개정유형") or None,
            changed=self._yes_no(child_text(node, "조문변경여부")),
            moved_from=child_text(node, "조문이동이전") or None,
            moved_to=child_text(node, "조문이동이후") or None,
            notes=notes,
            raw=raw_fields(node) if self.keep_raw else {},
        )

        # Children: 항, then direct 호, then direct 목.
        hang_nodes = direct_children(node, "항")
        ho_nodes = direct_children(node, "호")
        mok_nodes = direct_children(node, "목")

        for index, hang in enumerate(hang_nodes, start=1):
            article.children.extend(self._parse_hang(hang, article_path, index))

        for index, ho in enumerate(ho_nodes, start=1):
            article.children.append(self._parse_point(ho, article_path, index))

        for index, mok in enumerate(mok_nodes, start=1):
            article.children.append(self._parse_indent(mok, article_path, index))

        return article

    def _parse_hang(self, node: ET.Element, parent_path: str, index: int) -> list[Unit]:
        raw_no = child_text(node, "항번호")
        body = child_text(node, "항내용")
        ho_nodes = direct_children(node, "호")
        mok_nodes = direct_children(node, "목")

        # Raw eflaw sometimes wraps direct 호 in an empty 항 element. Do not
        # create an empty paragraph in that case.
        if not clean_text(raw_no) and not clean_text(body) and (ho_nodes or mok_nodes):
            promoted: list[Unit] = []
            for ho_index, ho in enumerate(ho_nodes, start=1):
                promoted.append(self._parse_point(ho, parent_path, ho_index))
            for mok_index, mok in enumerate(mok_nodes, start=1):
                promoted.append(self._parse_indent(mok, parent_path, mok_index))
            return promoted

        label = self._paragraph_label(raw_no, body, index)
        num_text = raw_no or label
        text = strip_leading_marker(body, "PARAGRAPH", label)
        text, notes = split_revision_notes(text)
        unit = Unit(
            level="PARAGRAPH",
            path=self._claim_path(parent_path, f"para_{label}"),
            num=num_text,
            text=text or None,
            source_key=child_text(node, "항키") or None,
            notes=notes + self._notes(node),
            raw=raw_fields(node) if self.keep_raw else {},
        )
        for ho_index, ho in enumerate(ho_nodes, start=1):
            unit.children.append(self._parse_point(ho, unit.path, ho_index))
        for mok_index, mok in enumerate(mok_nodes, start=1):
            unit.children.append(self._parse_indent(mok, unit.path, mok_index))
        return [unit]

    def _parse_point(self, node: ET.Element, parent_path: str, index: int) -> Unit:
        raw_no = child_text(node, "호번호")
        body = child_text(node, "호내용")
        label = self._point_label(raw_no, body, index)
        num_text = raw_no or label
        text = strip_leading_marker(body, "POINT", label)
        text, notes = split_revision_notes(text)
        unit = Unit(
            level="POINT",
            path=self._claim_path(parent_path, f"point_{label}"),
            num=num_text,
            text=text or None,
            source_key=child_text(node, "호키") or None,
            notes=notes + self._notes(node),
            raw=raw_fields(node) if self.keep_raw else {},
        )
        for mok_index, mok in enumerate(direct_children(node, "목"), start=1):
            unit.children.append(self._parse_indent(mok, unit.path, mok_index))
        return unit

    def _parse_indent(self, node: ET.Element, parent_path: str, index: int) -> Unit:
        raw_no = child_text(node, "목번호")
        body = child_text(node, "목내용")
        label = self._indent_label(raw_no, body, index)
        num_text = raw_no or label
        text = strip_leading_marker(body, "INDENT", label)
        text, notes = split_revision_notes(text)
        return Unit(
            level="INDENT",
            path=self._claim_path(parent_path, f"indent_{ascii_label(label)}"),
            num=num_text,
            text=text or None,
            source_key=child_text(node, "목키") or None,
            notes=notes + self._notes(node),
            raw=raw_fields(node) if self.keep_raw else {},
        )

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _join_path(parent: Optional[str], segment: str) -> str:
        return f"{parent}__{segment}" if parent else segment

    def _reset_lower_context(self, ctx: dict[str, Optional[Unit]], level: str) -> None:
        order = ["PART", "CHAPTER", "SECTION", "SUBSECTION", "HCONTAINER"]
        index = order.index(level)
        for lower in order[index + 1:]:
            ctx[lower] = None

    def _deepest_parent(self, ctx: dict[str, Optional[Unit]], level: str) -> Optional[Unit]:
        if level == "PART":
            return None
        parents = _HEADING_PARENT.get(level)
        if parents is None:
            parents = ("HCONTAINER", "SUBSECTION", "SECTION", "CHAPTER", "PART")
        elif isinstance(parents, str):
            parents = (parents,)
        for candidate in parents:
            if ctx.get(candidate) is not None:
                return ctx[candidate]
        return None

    @staticmethod
    def _yes_no(value: str) -> Optional[bool]:
        value = (value or "").strip().upper()
        if value in {"Y", "YES", "TRUE", "1"}:
            return True
        if value in {"N", "NO", "FALSE", "0"}:
            return False
        return None

    @staticmethod
    def _notes(node: ET.Element) -> list[str]:
        text = child_text(node, "조문참고자료")
        if not text:
            return []
        return [line.strip() for line in text.splitlines() if line.strip()]

    @staticmethod
    def _paragraph_label(raw_no: str, body: str, index: int) -> str:
        circled = parse_circled(raw_no) or parse_circled(body)
        if circled is not None:
            return str(circled)
        number = parse_int(raw_no)
        if number is not None:
            return str(number)
        return str(index)

    @staticmethod
    def _point_label(raw_no: str, body: str, index: int) -> str:
        for candidate in (raw_no, body[:8] if body else ""):
            match = re.match(r"^\s*(\d+)(?:\s*의\s*(\d+))?", candidate or "")
            if match:
                return f"{match.group(1)}-{match.group(2)}" if match.group(2) else match.group(1)
        return str(index)

    @staticmethod
    def _indent_label(raw_no: str, body: str, index: int) -> str:
        for candidate in (raw_no, body[:8] if body else ""):
            if not candidate:
                continue
            match = re.match(r"^\s*([가-하])(?:\s*의\s*(\d+))?", candidate)
            if match:
                return f"{match.group(1)}-{match.group(2)}" if match.group(2) else match.group(1)
            match = re.match(r"^\s*(\d+)", candidate)
            if match:
                return match.group(1)
        return str(index)

    # ---------------------------------------------------------------- extras
    def _parse_bylaws(self, root: ET.Element) -> list[Bylaw]:
        out: list[Bylaw] = []
        for index, node in enumerate(
            (node for node in root.iter() if strip_ns(node.tag) == "부칙단위"),
            start=1,
        ):
            text = child_text(node, "부칙내용")
            if not text:
                continue
            preamble, articles = parse_bylaw_articles(text, index)
            out.append(
                Bylaw(
                    text=text,
                    key=node.attrib.get("부칙키") or child_text(node, "부칙키") or None,
                    promulgation_date=parse_date(child_text(node, "부칙공포일자")),
                    promulgation_no=child_text(node, "부칙공포번호") or None,
                    preamble=preamble,
                    articles=articles,
                    raw=raw_fields(node) if self.keep_raw else {},
                )
            )
        return out

    def _parse_annexes(self, root: ET.Element) -> list[Annex]:
        out: list[Annex] = []
        for node in root.iter():
            if strip_ns(node.tag) != "별표단위":
                continue
            kind = child_text(node, "별표구분")
            if kind and kind != "별표":
                continue
            number = parse_int(child_text(node, "별표번호"))
            branch = parse_int(child_text(node, "별표가지번호"))
            # eflaw uses "0000"/"00" for a single unnumbered annex.
            if number == 0:
                number = None
            if branch == 0:
                branch = None
            label = f"별표 {number}" if number is not None else "별표"
            if branch:
                label = f"{label}의{branch}"
            text = preserve_text(first_child(node, "별표내용"))
            links = {
                "form": child_text(node, "별표서식파일링크"),
                "form_image": child_text(node, "별표서식이미지파일링크"),
                "form_pdf": child_text(node, "별표서식PDF파일링크"),
            }
            names = {
                "hwp": child_text(node, "별표HWP파일명"),
                "pdf": child_text(node, "별표PDF파일명"),
                "image": child_text(node, "별표이미지파일명"),
            }
            out.append(
                Annex(
                    label=label,
                    text=text,
                    number=number,
                    branch=branch,
                    title=child_text(node, "별표제목") or None,
                    kind=child_text(node, "별표구분") or None,
                    key=node.attrib.get("별표키") or None,
                    effective_date=parse_date(child_text(node, "별표시행일자")),
                    title_raw=child_text(node, "별표제목문자열") or None,
                    file_links={key: value for key, value in links.items() if value},
                    file_names={key: value for key, value in names.items() if value},
                    raw=raw_fields(node) if self.keep_raw else {},
                )
            )
        return out

    @staticmethod
    def _parse_amendment_text(root: ET.Element) -> Optional[str]:
        node = first_child(root, "개정문")
        if node is None:
            return None
        return child_text(node, "개정문내용") or None

    @staticmethod
    def _parse_amendment_reason(root: ET.Element) -> Optional[str]:
        node = first_child(root, "제개정이유")
        if node is None:
            return None
        return child_text(node, "제개정이유내용") or None
