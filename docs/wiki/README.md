# kr2akn Wiki — 법제처 XML → AKN

이 디렉터리는 `https://kr2akn.akn.kr/` 문서 사이트로 발행되는 **원본 Markdown**을
모아 둔다. 정적 사이트 빌더가 이 파일들을 읽어
정적 사이트를 만들고, `compare:*` 마커를 2단 레이아웃으로 렌더링한다.
`wiki-meta`의 `title`/`slug`/`order`가 페이지 제목, URL, 사이드바 순서가 된다.

## 페이지 맵

| order | file | title | slug | 내용 |
|---:|---|---|---|---|
| 1 | [`01-overview.md`](01-overview.md) | 왜 AKN인가 | `overview` | 왜 바꾸는가, 5분 요약, 설계 근거 |
| 2 | [`02-schema.md`](02-schema.md) | 스키마 비교 | `schema` | 필드 대응, 트리, `kr:` 확장 |
| 3 | [`03-statute-basic.md`](03-statute-basic.md) | 민법 제2조 — 기본 조문 | `statute-basic` | `조문단위/항` → `article/paragraph` |
| 4 | [`04-statute-nested.md`](04-statute-nested.md) | 부동산등기법 제84조의2 — 계층과 인용 | `statute-nested` | 빈 `<항>`, `호/목`, `ref` |
| 5 | [`05-bylaw.md`](05-bylaw.md) | 부칙 — amendment-scoped citation | `bylaw` | `hcontainer`, `kr:refType` |
| 6 | [`06-annex-table.md`](06-annex-table.md) | 별표 — box-drawing 표 | `annex-table` | `rowspan`/`colspan`, `table` |
| 7 | [`07-judgment.md`](07-judgment.md) | 판례 — 사건번호에서 FRBR까지 | `judgment` | `judgment`, `caseHeader`, `references` |
| 8 | [`09-limitations.md`](09-limitations.md) | 코퍼스와 한계 | `limitations` | 현재 범위, 알려진 한계 |
| 9 | [`10-reproduce.md`](10-reproduce.md) | 직접 확인하기 | `reproduce` | CLI, 테스트, 데이터 위치 |

단일 페이지 요약은 [`../xml-to-akn.md`](../xml-to-akn.md)에 있다.
위키 첫 페이지는 `01-overview.md`를 사용한다. 새 페이지는
[`_template.md`](_template.md)를 복사해서 시작한다. `_template.md`는
발행 대상이 아니다.

## 2단 레이아웃 규약

Before/After 예시는 아래 마커를 사용한다. 위키 빌더는
`compare:start`/`compare:end` 사이를 2단 그리드로 렌더링하고,
`compare:left`/`compare:right`를 각 열의 시작점으로 삼으면 된다.

````markdown
<!-- compare:start -->
<!-- compare:left -->
### Before — 법제처 XML

```xml
...
```

<!-- compare:right -->
### After — AKN

```xml
...
```
<!-- compare:end -->
````

- GitHub Markdown에서는 주석이 보이지 않으므로 Before/After가 세로로
  이어져도 읽을 수 있다.
- 위키 빌더는 마커를 제거하고 2단으로 배치한다.
- 코드 블록은 반드시 펜스 코드 블록을 사용한다. 들여쓰기 코드 블록은 쓰지 않는다.
- 한 compare 블록에는 Before 1개, After 1개만 둔다.
- 긴 코드는 `...`로 줄이고, 줄인 위치를 본문에서 설명한다.

## 메타데이터 규약

각 페이지는 파일 맨 위에 아래 주석을 둔다. GitHub에서는 보이지 않고,
위키 빌더가 title/slug/order를 읽을 수 있다.

```html
<!-- wiki-meta
title: 민법 제2조 — 기본 조문
slug: statute-basic
order: 3
-->
```

- `slug`는 URL 경로로 쓸 수 있는 ASCII 소문자/하이픈만 사용한다.
- `order`는 위키 네비게이션 순서다.
- 제목은 본문 첫 `#` 제목과 같게 유지한다.

## 콘텐츠 규칙

- **공개 가능한 발췌만** 넣는다. 전체 raw XML, HWP, OC 키, 내부 절대경로,
  `rawPath`/`rawSha256`/`fetchedAt` 값은 넣지 않는다.
- 법령 ID(`001706`, `001697`, `003793`)와 사건번호는 공개 정보이므로 사용 가능하다.
- 코드 블록의 AKN은 루트 namespace 선언을 생략하고, 일부 `eId`는 `...`로
  줄인다. 실제 출력과의 차이는 본문에서 밝힌다.
- 링크는 상대 경로를 사용한다. 위키 빌더가 사이트 경로로 치환한다.
- 수치/검증 상태를 쓸 때는 `pytest`, XSD, roundtrip 결과를 함께 적는다.
- 법률 자문처럼 읽히는 단정은 피하고, “현재 구현 기준”임을 명시한다.

## 발행 절차

1. `docs/wiki/`의 페이지를 수정한다.
2. `docs/xml-to-akn.md`의 링크와 페이지 맵을 확인한다.
3. `python -m pytest -q`와 `git diff --check`를 실행한다.
4. 공개 레포에 커밋/푸시한다.
5. 위키 빌더가 `wiki-meta`와 `compare:*` 마커를 읽어
   `kr2akn.akn.kr` 페이지를 생성한다.

## 발행 전 체크리스트

- [ ] `docs/wiki/README.md`의 페이지 맵과 실제 파일이 일치하는가?
- [ ] 모든 페이지에 `wiki-meta`가 있는가?
- [ ] Before/After가 `compare:start`/`compare:end`로 감싸져 있는가?
- [ ] `docs/xml-to-akn.md`에서 모든 페이지로 링크가 되는가?
- [ ] 내부 데이터/OC/절대경로가 없는가?
- [ ] `pytest`와 `git diff --check`가 통과하는가?
