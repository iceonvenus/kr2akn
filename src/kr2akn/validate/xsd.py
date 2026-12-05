"""OASIS AKN XSD validation."""

from __future__ import annotations

from pathlib import Path

from lxml import etree


def default_xsd_path() -> Path:
    # src/kr2akn/validate/xsd.py → src/kr2akn/schemas
    return Path(__file__).resolve().parents[1] / "schemas" / "akomantoso30.xsd"


def validate_xml(xml_bytes: bytes, xsd_path: Path | None = None) -> list[str]:
    """Return a list of validation error strings (empty means valid)."""
    schema_path = Path(xsd_path) if xsd_path else default_xsd_path()
    if not schema_path.exists():
        return [f"schema_not_found: {schema_path}"]
    schema_doc = etree.parse(str(schema_path))
    schema = etree.XMLSchema(schema_doc)
    try:
        document = etree.fromstring(xml_bytes)
    except etree.XMLSyntaxError as exc:
        return [f"xml_syntax: {exc}"]
    if schema.validate(document):
        return []
    return [f"line {error.line}: {error.message}" for error in schema.error_log]
