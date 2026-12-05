"""Guards for documentation layout, relative links, and public-repo hygiene."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
DOCS = ROOT / "docs"
WIKI = DOCS / "wiki"
PAGES = sorted(WIKI.glob("0*.md"))

# Build forbidden internal/workspace markers dynamically so this test file itself
# never embeds literal private paths or project names.
_FORBIDDEN_TOKENS = (
    "/Users" + "/",
    "/home" + "/",
    "kr2akn" + "_ws",
    "beop" + "_ws",
    "beop" + "mang",
    "beop" + "tong",
    "akn" + "c",
    "bi" + "sem",
    "HAND" + "OFF",
    "다음 " + "에이전트",
    "whitepaper " + "Amendment",
    "m2" + "@",
)

_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_OC_RE = re.compile(r"LAWGO_" + r"OC=(?!['\"]?\.\.\.)")


def test_wiki_pages_have_metadata_and_balanced_compare_blocks():
    assert PAGES
    for page in PAGES:
        text = page.read_text(encoding="utf-8")
        assert text.startswith("<!-- wiki-meta"), page
        for key in ("title:", "slug:", "order:"):
            assert key in text, page
        assert text.count("<!-- compare:start -->") == text.count(
            "<!-- compare:end -->"
        ), page
        assert text.count("<!-- compare:left -->") == text.count(
            "<!-- compare:right -->"
        ), page
        assert text.count("```") % 2 == 0, page


def test_landing_page_links_every_wiki_page():
    landing = (DOCS / "xml-to-akn.md").read_text(encoding="utf-8")
    for page in PAGES:
        assert f"wiki/{page.name}" in landing, page


def test_public_repo_has_no_internal_references_or_secrets():
    files: list[Path] = [ROOT / "README.md", ROOT / "pyproject.toml"]
    for folder in (DOCS, ROOT / "src" / "kr2akn", ROOT / "tests", ROOT / "scripts"):
        for path in folder.rglob("*"):
            if path.is_file() and path.suffix in {".md", ".py", ".sh", ".json", ".txt"}:
                files.append(path)

    for path in files:
        text = path.read_text(encoding="utf-8")
        for token in _FORBIDDEN_TOKENS:
            assert token.lower() not in text.lower(), f"{path}: found forbidden token {token!r}"
        # A placeholder such as LAWGO_OC='...' is fine; a real-looking value is not.
        assert not _OC_RE.search(text), path


def test_markdown_relative_links_exist():
    md_files = [ROOT / "README.md", *DOCS.rglob("*.md")]
    for md_path in md_files:
        text = md_path.read_text(encoding="utf-8")
        for match in _LINK_RE.finditer(text):
            target = match.group(1)
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            rel = target.split("#", 1)[0]
            if not rel:
                continue
            resolved = (md_path.parent / rel).resolve()
            assert resolved.exists(), f"{md_path}: broken link {target!r}"
