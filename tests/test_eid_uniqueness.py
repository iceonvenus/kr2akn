"""Regression tests: eIds must be unique within one act.

Raw eflaw documents repeat labels in practice, which used to produce colliding
eIds across nodes. The reader now
suffixes a repeated segment with the grammar-valid ``bN`` form, keeping the
first occurrence untouched.
"""

from __future__ import annotations

import re

from kr2akn.statute.emit import StatuteEmitter
from kr2akn.statute.reader import StatuteReader

_LAW_HEAD = """<?xml version="1.0" encoding="utf-8"?>
<법령 법령키="9999972026010100000">
  <기본정보>
    <법령ID>999997</법령ID>
    <공포일자>20260101</공포일자>
    <공포번호>00003</공포번호>
    <언어>한글</언어>
    <법종구분 법종구분코드="A0001">대통령령</법종구분>
    <법령명_한글>합성선서령</법령명_한글>
    <시행일자>20260101</시행일자>
  </기본정보>
  <조문>
"""

_LAW_TAIL = """  </조문>
</법령>
"""

# Five items all labelled "1." (as in 군무원인사법 시행령 제48조 선서): the
# raw 호번호 carries no sequence, so every 호 used to become point_1.
REPEATED_POINT_LAW = _LAW_HEAD + """    <조문단위>
      <조문번호>48</조문번호>
      <조문여부>전문</조문여부>
      <조문내용>제4장 복무</조문내용>
    </조문단위>
    <조문단위>
      <조문번호>48</조문번호>
      <조문여부>조문</조문여부>
      <조문제목>선서</조문제목>
      <조문내용>제48조(선서) 군무원은 취임할 때에 다음의 선서를 하여야 한다.</조문내용>
      <항>
        <호><호번호>1.</호번호><호내용>1. 나는 법령을 준수한다.</호내용></호>
        <호><호번호>1.</호번호><호내용>1. 나는 국민의 편에 선다.</호내용></호>
        <호><호번호>1.</호번호><호내용>1. 나는 창의적으로 일한다.</호내용></호>
        <호><호번호>1.</호번호><호내용>1. 나는 정의를 실천한다.</호내용></호>
        <호><호번호>1.</호번호><호내용>1. 나는 비밀을 지킨다.</호내용></호>
      </항>
    </조문단위>
""" + _LAW_TAIL

# A heading node carries the number of the article below it (as in 산업안전보건
# 기준에 관한 규칙 제338조, where 제2절/제1관/제1속 and 제338조 all use 338).
HEADING_SHARES_ARTICLE_NUMBER_LAW = _LAW_HEAD + """    <조문단위>
      <조문번호>2</조문번호>
      <조문여부>전문</조문여부>
      <조문내용>제3장 인사관리</조문내용>
    </조문단위>
    <조문단위>
      <조문번호>2</조문번호>
      <조문여부>전문</조문여부>
      <조문내용>제3장 신규채용</조문내용>
    </조문단위>
    <조문단위>
      <조문번호>2</조문번호>
      <조문여부>조문</조문여부>
      <조문제목>목적</조문제목>
      <조문내용>제2조(목적) 이 영의 목적을 정한다.</조문내용>
    </조문단위>
""" + _LAW_TAIL

# The same paragraph number twice, and 호번호 "0." produced by "0.5밀리그램".
REPEATED_PARAGRAPH_AND_POINT_LAW = _LAW_HEAD + """    <조문단위>
      <조문번호>9</조문번호>
      <조문가지번호>6</조문가지번호>
      <조문여부>조문</조문여부>
      <조문제목>허용오차</조문제목>
      <조문내용>제9조의6(허용오차)</조문내용>
      <항>
        <항번호>②</항번호>
        <항내용>② 허용오차는 다음 각 호와 같다.</항내용>
        <호><호번호>0.</호번호><호내용>0.5밀리그램 이상인 경우</호내용></호>
        <호><호번호>0.</호번호><호내용>0.5밀리그램 미만인 경우</호내용></호>
      </항>
      <항>
        <항번호>②</항번호>
        <항내용>② 측정값은 산술평균으로 정한다.</항내용>
      </항>
    </조문단위>
""" + _LAW_TAIL


def _parse(xml: str):
    return StatuteReader(keep_raw=False).parse(
        xml.encode("utf-8"),
        fallback_law_id="999997",
        raw_sha256="test",
    )


def _walk(units):
    for unit in units:
        yield unit
        yield from _walk(unit.children)


def _paths(law):
    return [unit.path for unit in _walk(law.units)]


def _emit(law) -> bytes:
    return StatuteEmitter().emit(law)


def _eids(xml_bytes: bytes) -> list[str]:
    return re.findall(r'eId="([^"]+)"', xml_bytes.decode("utf-8"))


def test_repeated_point_labels_get_unique_paths():
    law = _parse(REPEATED_POINT_LAW)
    article = law.units[0].children[0]
    assert article.path == "chp_4__art_48"
    points = [unit for unit in article.children if unit.level == "POINT"]
    assert [unit.path for unit in points] == [
        "chp_4__art_48__point_1",
        "chp_4__art_48__point_1b2",
        "chp_4__art_48__point_1b3",
        "chp_4__art_48__point_1b4",
        "chp_4__art_48__point_1b5",
    ]
    # <num> keeps the Korean label the source repeated.
    assert {unit.num for unit in points} == {"1."}


def test_heading_colliding_with_article_number_stays_unique():
    law = _parse(HEADING_SHARES_ARTICLE_NUMBER_LAW)
    assert [unit.path for unit in law.units] == ["chp_3", "chp_3b2"]
    assert [unit.path for unit in law.units[1].children] == ["chp_3b2__art_2"]


def test_repeated_paragraph_and_point_labels_get_unique_paths():
    law = _parse(REPEATED_PARAGRAPH_AND_POINT_LAW)
    article = law.units[0]
    assert [unit.path for unit in article.children] == [
        "art_9-6__para_2",
        "art_9-6__para_2b2",
    ]
    assert [unit.path for unit in article.children[0].children] == [
        "art_9-6__para_2__point_0",
        "art_9-6__para_2__point_0b2",
    ]


def test_unique_source_labels_are_not_rewritten():
    # The regression guard: ordinary documents must keep their eIds verbatim.
    xml = REPEATED_POINT_LAW
    for replacement in ("1.", "2.", "3.", "4.", "5."):
        xml = xml.replace("<호번호>1.</호번호>", f"<호번호>{replacement}</호번호>", 1)
    law = _parse(xml)
    paths = [unit.path for unit in law.units[0].children[0].children]
    assert len(paths) == 5
    assert not [path for path in paths if "b" in path.rsplit("__", 1)[-1]]


def test_emitted_act_has_no_duplicate_eids():
    for xml in (
        REPEATED_POINT_LAW,
        HEADING_SHARES_ARTICLE_NUMBER_LAW,
        REPEATED_PARAGRAPH_AND_POINT_LAW,
    ):
        eids = _eids(_emit(_parse(xml)))
        duplicates = {eid for eid in eids if eids.count(eid) > 1}
        assert duplicates == set(), duplicates
