<!-- wiki-meta
title: 직접 확인하기
slug: reproduce
order: 10
-->

# 직접 확인하기

## 준비

```bash
cd kr2akn
python -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
```

## 법령 변환

```bash
# 1) 법제처 XML → 중간 모델
kr2akn parse --law-id 001706 --data-dir ../data --out-dir ../data/normalized

# 2) 중간 모델 → AKN + XSD 검증
kr2akn emit --law-id 001706 --data-dir ../data --out-dir ../data/normalized --validate

# 3) AKN → 중간 모델 (디코더)
kr2akn akn2kr --input ../data/akn/001706.akn.xml --output /tmp/001706.model.json

# 4) emit → decode → emit 왕복 검증
kr2akn roundtrip --law-id 001706 --data-dir ../data --strict-model
```

## 판례 변환

```bash
kr2akn emit-case --case-id 624945 --target prec --data-dir ../data \
  --out-dir ../data/normalized --validate

kr2akn roundtrip --case-id 624945 --target prec --data-dir ../data --strict-model
```

## 전체 코퍼스

```bash
kr2akn emit --all --data-dir ../data --out-dir ../data/normalized --validate
kr2akn emit-case --all --target prec --data-dir ../data \
  --out-dir ../data/normalized --validate
kr2akn emit-case --all --target detc --data-dir ../data \
  --out-dir ../data/normalized --validate

kr2akn roundtrip --all --data-dir ../data \
  --strict-model --preserve-source-text
```

## 테스트

```bash
python -m pytest -q
```

## OC 없이 OPEN LAW MCP로 시작하기

법제처 [OPEN LAW MCP](https://open.law.go.kr/LSO/mcp/mcpConnectGuide.do)(`https://www.law.go.kr/lawmcp`)는
별도 인증키(`LAWGO_OC`) 없이 사용할 수 있다.

```bash
# 법령 일부 조문 + 별표 가져오기 → AKN 변환 + XSD 검증
kr2akn fetch --source mcp --law-id 001706 --article 2 --data-dir ../data
kr2akn emit  --source mcp --law-id 001706 --data-dir ../data --validate

# 판례 가져오기 → AKN judgment 변환 + XSD 검증
kr2akn fetch-case --source mcp --case-no 2018다248909 --data-dir ../data
kr2akn emit-case  --source mcp --case-id 205791 --data-dir ../data --validate
```

## OC와 데이터

DRF Open Data API(`--source drf`)는 `LAWGO_OC` 환경변수가 필요하다. 이미 받아 둔
`data/raw`가 있으면 parse/emit/roundtrip은 네트워크·OC 없이 동작한다.

```text
data/
├── raw/eflaw/<law_id>/<ts>/response.xml + meta.json
├── raw/mcp_law/<law_id>/<ts>/response.json + meta.json
├── raw/prec|detc/<case_id>/<ts>/response.xml + meta.json
├── raw/mcp_prec/<case_id>/<ts>/response.json + meta.json
├── normalized/<law_id>.law.json
├── akn/<law_id>.akn.xml
└── akn/prec|detc/<case_id>.akn.xml
```

`data/`는 공개 레포 밖이고 `.gitignore`에 포함되어 있다.

## 관련 문서

- [OPEN LAW MCP 연동](../mcp.md)
- [코퍼스와 한계](09-limitations.md)
- [roundtrip 계약](../roundtrip.md)
- [README](../../README.md)
