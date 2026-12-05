<!-- wiki-meta
title: 민법 제2조 — 기본 조문
slug: statute-basic
order: 3
-->

# 민법 제2조 — 기본 조문

가장 단순한 변환이다. `조문단위` 아래의 `항` 두 개가 AKN의 `article` 아래
`paragraph` 두 개가 된다.

<!-- compare:start -->
<!-- compare:left -->
### Before — 법제처 XML

```xml
<조문단위 조문키="0002001">
  <조문번호>2</조문번호>
  <조문여부>조문</조문여부>
  <조문제목>신의성실</조문제목>
  <조문내용>제2조(신의성실)</조문내용>
  <항>
    <항번호>①</항번호>
    <항내용>①권리의 행사와 의무의 이행은 신의에 좇아 성실히 하여야 한다.</항내용>
  </항>
  <항>
    <항번호>②</항번호>
    <항내용>②권리는 남용하지 못한다.</항내용>
  </항>
</조문단위>
```

<!-- compare:right -->
### After — AKN

```xml
<article eId="part_1__chp_1__art_2"
         kr:revisionType="일부개정"
         kr:changed="false"
         kr:effectiveDate="2026-03-17">
  <num>제2조</num>
  <heading>신의성실</heading>
  <paragraph eId="part_1__chp_1__art_2__para_1">
    <num>①</num>
    <content>
      <p eId="...__para_1__content__p_1">권리의 행사와 의무의 이행은 신의에 좇아 성실히 하여야 한다.</p>
    </content>
  </paragraph>
  <paragraph eId="part_1__chp_1__art_2__para_2">
    <num>②</num>
    <content>
      <p eId="...__para_2__content__p_1">권리는 남용하지 못한다.</p>
    </content>
  </paragraph>
</article>
```
<!-- compare:end -->

## 읽는 법

- `조문내용`의 `제2조(신의성실)`에서 번호와 제목을 분리해 `<num>`, `<heading>`에 넣는다.
- `<항>` 하나가 `<paragraph>` 하나가 된다.
- `항내용` 앞의 `①`은 `<num>`으로 빠지고, 본문에는 반복되지 않는다.
- `eId`는 부모 경로를 이어 붙여 만든다. 그래서 문서 전체에서 유일하다.
- `kr:effectiveDate`는 원문의 `조문시행일자`를 보존한다.

## 관련 문서

- [스키마 비교](02-schema.md)
- [부동산등기법 제84조의2 — 계층과 인용](04-statute-nested.md)
