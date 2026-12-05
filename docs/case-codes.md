# Case-code registry

`src/kr2akn/registries/case_codes.v1.json` is the frozen case-number code
(사건부호) registry (`v1.1` provides additive entries used at runtime) validated
for the 64-bit case header.

## Source

- Seoul Central District Court, 사건부호 안내:
  <https://seoul.scourt.go.kr/common/util/sagubun_all.jsp>
- Fetched: 2026-10-29 (324 rows, EUC-KR)
- Registry entries: 345 (the extra 21 are 헌법재판소 and older codes that are
  not on the Seoul page but are retained for compatibility)

Only the **Korean 사건부호** (`가단`, `가합`, `카합`, `헌마`, ...) is stored.
The court's three-digit code and the law.go.kr six-digit case-type codes are
deliberately **not** stored:

- the three-digit code does not cover Constitutional Court cases and does not
  fit the 9-bit header field;
- the law.go.kr code is a case-level type, not a prefix code.

## Schema

```json
{
  "version": "case_codes.v1",
  "frozen": true,
  "source": {
    "url": "https://seoul.scourt.go.kr/common/util/sagubun_all.jsp",
    "fetched": "2026-10-29",
    "row_count": 324
  },
  "codes": [
    {
      "id": 0,
      "code": "가단",
      "name": "민사1심단독사건",
      "searchable": true
    }
  ]
}
```

- `id` — dense 9-bit ordinal (0–344 in `v1`, extended append-only in `v1.1`).
  This is the opaque registry ID validated for each case code.
- `code` — the Korean 사건부호. This is the authoritative key.
- `name` — the court's 사건명 (human-readable metadata).
- `searchable` — whether the court exposes the case in its search (`○`/`X`).

## ID allocation

The initial 345 codes receive dense IDs `0..344` in the published list order.
The 21 codes not on the Seoul page (헌법 and older codes) are appended at the
end.

After the freeze:

1. Existing IDs are never renumbered.
2. A new code receives the next unused ID (`345`, `346`, ...).
3. A code removed from the source list keeps its ID but may be marked
   `"retired": true`; IDs are never reused.
4. Do not derive meaning from the numeric value. `caseCode` is an opaque wire
   key; the Korean `code` is the meaning.

`CaseCodeRegistry.resolve(code)` looks up the Korean code directly. The
registry is a flat map, not a category/index composition.

## AKN representation

At the AKN level the full case number is a string:

```xml
<FRBRnumber value="2025다217842"/>
<FRBRalias name="caseNo" value="2025다217842"/>
<header><p>2025다217842</p></header>
```

The Korean prefix (`다`) is embedded in that string. It is also exposed for
convenience in the Korean extension:

```xml
<kr:caseHeader caseNo="2025다217842"
               caseCode="38"
               caseCodeRaw="다"
               .../>
```

- `caseCode` — the registry ID of the Korean case-number prefix. It is
  **not packed** into the 64-bit header (the canonical case number is the
  pointer id), but it is still resolved through the frozen registry so an
  unknown prefix remains an error.
- `caseCodeRaw` — the Korean prefix from the case number.
- `caseId` — `serial(24) | court_id(7) | year-1947(7)`, i.e. `header >> 26`.

There is no AKN-standard element for the prefix; `FRBRnumber` is the
authoritative identity.

## Refreshing

1. Fetch the Seoul page as EUC-KR.
2. Parse the `table.tblGray` rows
   (`코드, 사건부호, 사건유형, 사건명, 사건검색제공`).
3. For each row:
   - if the Korean code exists, keep its `id` and update `name`/`searchable`;
   - otherwise assign the next unused ID and append it.
4. Update `source.fetched` and `source.row_count`.
5. Run `validate_registry_data()` and the test suite.

The registry is frozen, so a refresh may only append new codes and correct
metadata; existing IDs must not move.

`case_codes.v1.1.json` is an additive overlay: it carries the frozen v1 list
(ids `0..344` unchanged) plus codes measured in precedent-kr and tribunal
decisions that v1 omits (`다카`, `민상`, `지`, `민`, `중해심`, …). `code_data()`
prefers it when present, so the frozen file stays byte-identical.
