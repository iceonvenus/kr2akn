# MOLEG OPEN LAW MCP Compatibility (`law.go.kr/lawmcp`)

`kr2akn` supports the Ministry of Government Legislation's **OPEN LAW MCP**
endpoint (`https://www.law.go.kr/lawmcp`), documented at
<https://open.law.go.kr/LSO/mcp/mcpConnectGuide.do>.

Unlike the legacy `law.go.kr/DRF` XML API, OPEN LAW MCP requires **no `LAWGO_OC`
key or login**, so anyone can fetch Korean statutes, articles, attached tables
(`별표`), and Supreme Court precedents and convert them to OASIS Akoma Ntoso XML.

## Quick start (no `LAWGO_OC` required)

```bash
# 1. Fetch selected articles (or omit --article to fetch all articles in TOC)
kr2akn fetch --source mcp --law-id 001706 --article 2 --data-dir ../data
kr2akn emit  --source mcp --law-id 001706 --data-dir ../data --validate

# 2. Fetch by Korean law name, including box-drawing 별표 tables
kr2akn fetch --source mcp --query "근로기준법 시행령" --article 60 --include-annexes --data-dir ../data
kr2akn emit  --source mcp --all --data-dir ../data --validate

# 3. Fetch and emit a precedent (auto-paginates long 판례내용)
kr2akn fetch-case --source mcp --case-no 2018다248909 --data-dir ../data
kr2akn emit-case  --source mcp --case-id 205791 --data-dir ../data --validate

# 4. Roundtrip verification
kr2akn roundtrip --source mcp --law-id 001706 --data-dir ../data --strict-model --preserve-source-text
```

## Converting saved MCP JSON payloads directly

If another MCP client or script already saved a raw JSON-RPC response or tool
output (e.g. from `get_article`, `get_precedent`, or a `kr2akn.mcp-law.v1`
bundle), convert it directly with `emit-mcp`:

```bash
kr2akn emit-mcp --input article.json --law-id 001706 --output 001706.akn.xml --validate
kr2akn emit-mcp --input precedent.json --output 205791.akn.xml --validate
```

## Input backend comparison

| Feature | DRF XML (`--source drf`) | OPEN LAW MCP (`--source mcp`) | `precedent-kr` Markdown (`emit-case-md`) |
|---|---|---|---|
| Authentication | `LAWGO_OC` required | **None required** | Local checkout |
| Statute full text + hierarchy | Yes (`편/장/절/관`, `조/항/호/목`) | Articles (`조/항/호/목`) + flat `structure` | — |
| `부칙` / `개정문` | Yes | Not exposed by current MCP tools | — |
| `별표` tables | Yes | Yes (`get_attached_form`) | — |
| Precedents (`prec`) | Yes (`PrecService` XML) | Yes (`get_precedent`, auto-paginated) | Yes (YAML frontmatter + Markdown) |
| Constitutional Court (`detc`) | Yes (`DetcService` XML) | Not exposed yet | — |

## Snapshot layout

MCP snapshots are stored alongside DRF snapshots under `--data-dir`:

```text
data/
├── raw/mcp_law/<law_id>/<YYYYMMDD_HHMMSSZ>/response.json + meta.json
└── raw/mcp_prec/<prec_id>/<YYYYMMDD_HHMMSSZ>/response.json + meta.json
```

When `--source auto` (the default for `parse`, `inspect`, `emit`, `emit-case`,
and `roundtrip`) is used, `kr2akn` checks DRF XML first and falls back to MCP
JSON snapshots automatically.

## Known scope & limitations of the MCP backend

1. **Article-only hierarchy**: `get_structure` returns heading strings without
   article boundaries, so `McpStatuteReader` keeps articles at the top level of
   `<body>` rather than guessing `part`/`chapter`/`section` nesting, and stores
   the structure list in `kr:extra[@name="mcpStructure"]`.
2. **No `부칙` or `개정문` text**: OPEN LAW MCP exposes `제개정이유` via
   `get_law_info` (mapped to the `제개정이유` component), but not full `부칙`
   or `개정문` XML blocks. Use `--source drf` when full `부칙`/`개정문`
   conversion is needed.
3. **Branch article arguments**: `get_article` rejects `"84-2"` in `no`; `kr2akn`
   automatically splits `"84-2"`, `"84의2"`, and `"제84조의2"` into
   `no=84, branch="2"`.
4. **Precedents only (`prec`)**: Constitutional Court decisions (`detc`) are
   not currently exposed by the MCP server.
