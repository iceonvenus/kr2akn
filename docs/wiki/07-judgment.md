<!-- wiki-meta
title: 판례 — 사건번호에서 FRBR까지
slug: judgment
order: 7
-->

# 판례 — 사건번호에서 FRBR까지

판례 XML은 `사건번호`와 `판례정보일련번호`를 중심으로 평면적으로 구성된다.
AKN에서는 사건이 FRBR Work URI를 갖고, 참조판례/참조조문이 `references`로
분리된다.

<!-- compare:start -->
<!-- compare:left -->
### Before — 법제처 판례 XML

```xml
<PrecService>
  <판례정보일련번호>624945</판례정보일련번호>
  <사건명>손해배상(기)</사건명>
  <사건번호>2025다217842</사건번호>
  <선고일자>20260813</선고일자>
  <법원명>대법원</법원명>
  <사건종류명>민사</사건종류명>
  <판결유형>판결</판결유형>
  <판시사항>...</판시사항>
  <판결요지>...</판결요지>
  <참조조문>[1] 약관의 규제에 관한 법률 제5조 제1항 / ...</참조조문>
  <참조판례>[1] 대법원 2021. 10. 14. 선고 2018다279217 판결</참조판례>
  <판례내용>【원고, 상고인】 ...</판례내용>
</PrecService>
```

<!-- compare:right -->
### After — AKN

```xml
<judgment name="대법원 2025다217842">
  <meta>
    <identification source="kr2akn">
      <FRBRWork>
        <FRBRthis value="/akn/kr/judgment/3569123406"/>
        <FRBRuri value="/akn/kr/judgment/3569123406"/>
        <FRBRalias name="caseName" value="손해배상(기)"/>
        <FRBRalias name="caseNo" value="2025다217842"/>
        <FRBRdate name="decision" date="2026-08-13"/>
        <FRBRauthor href="#court" showAs="대법원"/>
        <FRBRcountry value="kr"/>
        <FRBRsubtype value="판결"/>
        <FRBRnumber value="2025다217842"/>
        <FRBRname value="손해배상(기)"/>
      </FRBRWork>
      <FRBRExpression>
        <FRBRthis value="/akn/kr/judgment/3569123406/kor@2026-08-13"/>
        <FRBRlanguage language="kor"/>
      </FRBRExpression>
      <!-- FRBRManifestation, classification, lifecycle, temporalData 생략 -->
    </identification>
    <references source="kr2akn">
      <passiveRef href="urn:kr:law-name:%EC%95%BD%EA%B4%80%EC%9D%98%20%EA%B7%9C%EC%A0%9C%EC%97%90%20%EA%B4%80%ED%95%9C%20%EB%B2%95%EB%A5%A0"
                  showAs="약관의 규제에 관한 법률 제5조 제1항" eId="ref_1"/>
      <jurisprudence href="urn:kr:case:2018%EB%8B%A4279217"
                     showAs="대법원 2021. 10. 14. 선고 2018다279217 판결" eId="ref_14"
                     kr:caseNo="2018다279217" kr:court="대법원"
                     kr:decisionDate="2021-10-14" kr:decisionKind="판결"/>
      <!-- 나머지 passiveRef 생략 -->
    </references>
    <proprietary source="kr2akn">
      <kr:caseHeader caseNo="2025다217842" court="대법원" courtId="0"
                     year="2025" caseCode="38" caseCodeRaw="다" serialNo="217842"
                     caseId="3569123406" sentenceCount="41" referenceCount="14"
                     registryVersion="courts.v1+case_codes.v1"
                     registryFrozen="true"/>
    </proprietary>
  </meta>
  <header>
    <court><p>대법원</p></court>
    <p>2025다217842</p>
    <p>손해배상(기)</p>
    <p>2026-08-13</p>
  </header>
  <judgmentBody period="#period_20260813">
    <arguments eId="arguments_1"><heading>판시사항</heading><p>...</p></arguments>
    <background eId="background_2"><heading>판결요지</heading><p>...</p></background>
    <decision eId="decision_6"><heading>주 문</heading><p>원심판결을 파기하고, 사건을 광주고등법원에 환송한다.</p></decision>
    <motivation eId="motivation_7"><heading>이 유</heading><p>...</p></motivation>
  </judgmentBody>
</judgment>
```
<!-- compare:end -->

## 읽는 법

- `판례정보일련번호`/`사건번호`는 `FRBRWork` URI와 `FRBRalias`로 승격된다.
  `caseId`는 `serial(24) | court_id(7) | year-1947(7)`을 pack한
  값이다.
- `참조조문`은 `passiveRef`, `참조판례`는 `jurisprudence`가 된다.
  `showAs`에는 사람이 읽는 원문이, `href`에는 안정적인 URN/URI가 들어간다.
- `판시사항`/`판결요지`/`주문`/`이유`는 `judgmentBody`의 section으로 매핑된다.
- `kr:caseHeader`에는 N/M 카운트, registry version, unknown fallback 여부가
  들어간다. AKN 표준만으로는 표현할 수 없는 한국 사건번호 메타데이터다.

## 관련 문서

- [별표 — box-drawing 표](06-annex-table.md)
- [왜 AKN인가](01-overview.md)
- [판례 매핑 상세](../case-mapping.md)
- [사건부호 registry](../case-codes.md)
