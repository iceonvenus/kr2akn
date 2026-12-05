# kr2akn

대한민국 법령·판례를 OASIS Akoma Ntoso(AKN 3.0 / 3.1) XML로 변환하는 도구입니다.

Korean statute and case-law → OASIS Akoma Ntoso (AKN 3.0 / 3.1) converter.

```text
Korean law / precedent data (DRF XML · OPEN LAW MCP · Markdown) → kr2akn → OASIS AKN XML
```

`kr2akn`은 대한민국 법령과 판례·결정례를 결정론적이며 XSD 검증을 통과하는 OASIS Akoma Ntoso XML(`act` 및 `judgment`)로 변환합니다. 또한 생성된 AKN 문서를 다시 한국어 중간 모델로 복원(`akn2kr`)해 정규화 기반 왕복 검증(canonical roundtrip)까지 수행할 수 있습니다. PostgreSQL이나 별도 서버 런타임이 필요 없는 데이터베이스 비의존(database-free) 구조로 설계되었습니다.

`kr2akn` converts Korean statutes and court decisions into deterministic, XSD-validated OASIS Akoma Ntoso XML (`act` and `judgment`), and decodes emitted AKN back into Korean intermediate models (`akn2kr`) with canonical roundtrip verification. It is intentionally database-free: no PostgreSQL, no server runtime.

## 주요 기능 / Features

`kr2akn`이 제공하는 핵심 기능은 다음과 같습니다.

- **다양한 입력 소스 지원**:
  - 국가법령정보 공동활용 OPEN API (`law.go.kr/DRF`, `LAWGO_OC` 인증키 필요)
  - **법제처 OPEN LAW MCP** (`https://www.law.go.kr/lawmcp`, **무인증 — API 키 불필요**)
  - `precedent-kr` Markdown 말뭉치 (`emit-case-md` 중단 재개 가능한 병렬 일괄 변환)
- **법령 → AKN `act`**: `편/장/절/관/조/항/호/목` 계층 구조 매핑, 빈 `<항>` 래퍼 승격, 중복 없는 고유 `eId` 식별자 부여, 본문 인라인 인용(`<ref>`) 파싱, `부칙`·`개정문` 내 개정 범위 한정 참조(`kr:refType="amendment"`), `temporalData`/`period` 시행기간 표현, 괘선(box-drawing) 문자 기반 `별표` 표 구조(`rowspan` / `colspan`) 복원
- **판례·결정례 → AKN `judgment`**: `PrecService` / `DetcService` XML, OPEN LAW MCP `get_precedent` JSON 및 Markdown 판례 지원; 64비트 패킹 사건 헤더(`serial 24b | court_id 7b | year 7b | N 12b | M 12b | reserved 2b`); 동결된(frozen) `v1`과 추가 전용(append-only) `v1.1` 법원·사건부호 레지스트리(기본 엄격 검증 및 `--allow-unknown` 폴백); 참조판례의 FRBR Work URI 해석
- **양방향 왕복 검증 (Roundtrip)**: `kr2akn akn2kr` 역변환 및 `kr2akn roundtrip` 일괄 왕복 검증(`--strict-model`, `--preserve-source-text`)
- **OASIS XSD 검증**: 내장된 `akomantoso30.xsd` 및 `xml.xsd` 기반 스키마 검증

Key capabilities of `kr2akn`:

- **Multiple input sources**:
  - Korean Law Open Data API (`law.go.kr/DRF`, requires `LAWGO_OC`)
  - **MOLEG OPEN LAW MCP** (`https://www.law.go.kr/lawmcp`, **no API key required**)
  - `precedent-kr` Markdown corpus (`emit-case-md` resumable parallel batch)
- **Statutes → AKN `act`**: `편/장/절/관/조/항/호/목`, empty `<항>` wrapper promotion, unique `eId` disambiguation, inline citations (`<ref>`), amendment-scoped references in `부칙`/`개정문` (`kr:refType="amendment"`), `temporalData`/`period` intervals, and box-drawing `별표` table reconstruction (`rowspan` / `colspan`)
- **Cases → AKN `judgment`**: `PrecService` / `DetcService` XML, OPEN LAW MCP `get_precedent` JSON, and Markdown judgments; 64-bit packed case header (`serial 24b | court_id 7b | year 7b | N 12b | M 12b | reserved 2b`); frozen `v1` + append-only `v1.1` court/case-code registries with strict default and `--allow-unknown` fallback; case-reference resolution to FRBR Work URIs
- **Bidirectional roundtrip**: `kr2akn akn2kr` and `kr2akn roundtrip` (`--strict-model`, `--preserve-source-text`)
- **OASIS XSD validation**: bundled `akomantoso30.xsd` and `xml.xsd`

## 빠른 시작 / Quick Start

### 설치 / Installation

가상환경을 생성한 뒤 개발용 의존성을 포함해 편집 가능 모드로 설치합니다.

Create a virtual environment and install `kr2akn` in editable mode with development dependencies:

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
```

### 방법 A — OPEN LAW MCP (무인증 · `LAWGO_OC` 키 불필요) / Option A — OPEN LAW MCP (no `LAWGO_OC` key required)

별도 API 키 없이 법제처 OPEN LAW MCP(`https://www.law.go.kr/lawmcp`)에서 법령·조문·판례를 수집하고 XSD 검증을 거쳐 AKN XML로 변환합니다. 이미 저장된 MCP JSON 응답 파일이 있다면 `emit-mcp`로 바로 변환할 수 있습니다.

Fetch statutes, articles, and precedents directly from MOLEG OPEN LAW MCP (`https://www.law.go.kr/lawmcp`) with no API key required and emit XSD-validated AKN XML—or convert an already-saved MCP JSON payload directly with `emit-mcp`:

```bash
# 특정 조문 수집 및 AKN act XML 생성 (--article 생략 시 전체 목차 수집)
# Fetch selected articles (or omit --article for full TOC) and emit AKN act XML
kr2akn fetch --source mcp --law-id 001706 --article 2 --data-dir ../data
kr2akn emit  --source mcp --law-id 001706 --data-dir ../data --validate

# 사건번호로 판례 수집(자동 페이지네이션) 및 AKN judgment XML 생성
# Fetch a precedent by case number (auto-paginated) and emit AKN judgment XML
kr2akn fetch-case --source mcp --case-no 2018다248909 --data-dir ../data
kr2akn emit-case  --source mcp --case-id 205791 --data-dir ../data --validate

# 저장된 MCP JSON 응답 직접 변환
# Convert a saved MCP JSON payload directly
kr2akn emit-mcp --input response.json --output out.akn.xml --validate
```

### 방법 B — 국가법령정보 공동활용 API (`LAWGO_OC`) / Option B — Korean Law Open Data API (`LAWGO_OC`)

`law.go.kr/DRF` API를 사용하려면 `LAWGO_OC` 환경변수를 설정한 뒤 법령·판례 원천 XML을 수집·파싱·변환합니다. 생성된 AKN 문서는 `akn2kr`로 복원하거나 `roundtrip`으로 왕복 검증을 실행할 수 있습니다.

To use the `law.go.kr/DRF` API, export `LAWGO_OC`, fetch and inspect raw XML snapshots, emit validated AKN XML, decode back with `akn2kr`, or verify canonical equality with `roundtrip`:

```bash
export LAWGO_OC='...'
kr2akn fetch --law-id 001706 --data-dir ../data
kr2akn parse --law-id 001706 --data-dir ../data --out-dir ../data/normalized
kr2akn inspect --law-id 001706 --data-dir ../data
kr2akn emit --law-id 001706 --data-dir ../data --out-dir ../data/normalized --validate

kr2akn fetch-case --case-id 624945 --target prec --data-dir ../data
kr2akn emit-case  --case-id 624945 --target prec --data-dir ../data --out-dir ../data/normalized --validate

# AKN → 한국어 중간 모델 복원 및 emit → decode → emit 왕복 검증
# AKN → Korean intermediate model, and the emit → decode → emit check
kr2akn akn2kr --input ../data/akn/001706.akn.xml --output /tmp/001706.model.json
kr2akn roundtrip --all --data-dir ../data
```

주요 법령 표본 말뭉치를 일괄 수집하려면 아래 스크립트를 실행합니다.

Batch fetch (sample corpus):

```bash
export LAWGO_OC='...'
./scripts/fetch_major_laws.sh ../data
```

`--oc` 옵션은 `LAWGO_OC` 환경변수를 재정의합니다. 원천 응답 데이터는 기본적으로 저장소 바깥 경로에 기록되며, `data/` 디렉터리는 Git 추적에서 제외(`.gitignore`)되어 있습니다. 표본 법령 목록은 `fixtures/major_laws.txt`에 정의되어 있습니다.

`--oc` overrides `LAWGO_OC`. Raw responses are written outside the repository by default; `data/` is git-ignored. The sample law list lives in `fixtures/major_laws.txt`.

## 법제처 XML → AKN / MOLEG XML → AKN

법제처 XML의 표시용 문자열은 AKN에서 명확한 계층 구조가 됩니다.

Display strings in MOLEG XML become explicit structural elements in AKN:

```text
법제처 XML                              AKN
제2조(신의성실)                         <article eId="...__art_2">
①권리의 행사와 의무의 이행은 ...          <num>제2조</num>
②권리는 남용하지 못한다.                 <heading>신의성실</heading>
                                        <paragraph><num>①</num>...
```

실제 민법·부동산등기법·산업재해보상보험법 시행령·판례 XML 발췌와 스키마 비교, 변환 이유는 [`docs/xml-to-akn.md`](docs/xml-to-akn.md)에 정리했습니다. 페이지별 위키 원본과 2단 레이아웃 규약은 [`docs/wiki/README.md`](docs/wiki/README.md)에 있습니다.

Real XML excerpts from the Civil Act, Registration of Real Estate Act, Enforcement Decree of the Industrial Accident Compensation Insurance Act, and court precedents—along with schema comparisons and conversion rationale—are compiled in [`docs/xml-to-akn.md`](docs/xml-to-akn.md). Per-page wiki sources and two-column layout conventions live in [`docs/wiki/README.md`](docs/wiki/README.md).

## 문서 / Documentation

상세 설계 문서와 스키마 명세는 아래에서 확인할 수 있습니다.

- [`docs/mcp.md`](docs/mcp.md) — 법제처 OPEN LAW MCP(`law.go.kr/lawmcp`) 연동 안내
- [`docs/xml-to-akn.md`](docs/xml-to-akn.md) — 법제처 XML → AKN 단일 페이지 진입점
- [`docs/wiki/README.md`](docs/wiki/README.md) — 위키 페이지 맵, 2단 레이아웃 마커, 발행 규약
- [`docs/raw-law-schema.md`](docs/raw-law-schema.md) — 원천 XML 구조 및 `kr2akn.raw-law.v1` 스키마
- [`docs/akn-mapping.md`](docs/akn-mapping.md) — 법령 계층 → AKN 매핑, FRBR, 인용 규칙
- [`docs/case-mapping.md`](docs/case-mapping.md) — 판례·헌법재판소 결정례 → AKN `judgment` 및 64비트 사건 헤더
- [`docs/case-codes.md`](docs/case-codes.md) — 사건부호 레지스트리, 조밀 ID 할당 및 AKN 표현
- [`docs/roundtrip.md`](docs/roundtrip.md) — `akn2kr` 디코딩 및 정규화 왕복 검증(roundtrip) 계약

Detailed specifications and mapping contracts:

- [`docs/mcp.md`](docs/mcp.md) — MOLEG OPEN LAW MCP (`law.go.kr/lawmcp`) integration
- [`docs/xml-to-akn.md`](docs/xml-to-akn.md) — Single-page entry point for MOLEG XML → AKN
- [`docs/wiki/README.md`](docs/wiki/README.md) — Wiki page map, two-column layout markers, and publishing conventions
- [`docs/raw-law-schema.md`](docs/raw-law-schema.md) — Raw XML shape and `kr2akn.raw-law.v1`
- [`docs/akn-mapping.md`](docs/akn-mapping.md) — Korean statute hierarchy → AKN mapping, FRBR, citations
- [`docs/case-mapping.md`](docs/case-mapping.md) — Precedent / Constitutional Court → AKN `judgment`, 64-bit header
- [`docs/case-codes.md`](docs/case-codes.md) — Case-code registry, dense ID allocation, and AKN representation
- [`docs/roundtrip.md`](docs/roundtrip.md) — `akn2kr` decoding and the canonical roundtrip contract

## 라이선스 / License

이 프로젝트는 Apache-2.0 라이선스를 따릅니다. 함께 배포(vendored)되는 경우 OASIS AKN 스키마에는 CC-BY-4.0 라이선스가 적용되며, 저작자 표시는 `NOTICE`에 수록되어 있습니다.

Apache-2.0. OASIS AKN schemas, when vendored, are CC-BY-4.0 with attribution in `NOTICE`.
