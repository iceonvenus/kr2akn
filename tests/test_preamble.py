from __future__ import annotations

from kr2akn.statute.reader import StatuteReader

PREAMBLE_LAW = """<?xml version="1.0" encoding="utf-8"?>
<법령 법령키="9999982026010100000">
  <기본정보>
    <법령ID>999998</법령ID>
    <공포일자>20260101</공포일자>
    <공포번호>00002</공포번호>
    <언어>한글</언어>
    <법종구분 법종구분코드="A0001">헌법</법종구분>
    <법령명_한글>합성헌법</법령명_한글>
    <시행일자>20260101</시행일자>
  </기본정보>
  <조문>
    <조문단위>
      <조문번호>0</조문번호>
      <조문여부>전문</조문여부>
      <조문내용>전문</조문내용>
    </조문단위>
    <조문단위>
      <조문번호>0</조문번호>
      <조문여부>전문</조문여부>
      <조문내용>유구한 역사와 전통에 빛나는 우리 대한국민은</조문내용>
    </조문단위>
    <조문단위>
      <조문번호>1</조문번호>
      <조문여부>조문</조문여부>
      <조문제목>목적</조문제목>
      <조문내용>제1조(목적) 이 헌법은 합성 데이터의 변환을 검증한다.</조문내용>
    </조문단위>
  </조문>
</법령>
"""


def test_multiple_preamble_articles_get_unique_paths():
    law = StatuteReader(keep_raw=False).parse(
        PREAMBLE_LAW.encode("utf-8"),
        fallback_law_id="999998",
        raw_sha256="test",
    )
    paths = [unit.path for unit in law.units]
    assert paths == ["art_0b1", "art_0b2", "art_1"]
    assert [unit.num for unit in law.units[:2]] == ["전문", "전문"]
