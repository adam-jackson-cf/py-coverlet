"""Entity-safe XML parsing helpers using only the Python standard library."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

_FORBIDDEN_XML_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


class UnsafeXmlError(ValueError):
    """Raised when an XML payload contains forbidden DTD or ENTITY declarations."""


def read_text_utf8_sig(path: Path) -> str:
    """Read a text file with UTF-8 BOM handling (`utf-8-sig`)."""
    return path.read_text(encoding="utf-8-sig", errors="replace")


def parse_xml_string(xml_text: str, *, source: str = "<memory>") -> ET.Element:
    """Parse XML safely, rejecting DOCTYPE and ENTITY declarations."""
    cleaned = xml_text.lstrip("\ufeff")
    if _FORBIDDEN_XML_RE.search(cleaned):
        raise UnsafeXmlError(
            f"Refusing to parse XML with DTD/ENTITY declaration in {source}"
        )
    try:
        return ET.fromstring(cleaned)
    except ET.ParseError as exc:
        raise ValueError(f"Malformed XML in {source}: {exc}") from exc


def parse_xml_file(path: Path) -> ET.Element:
    """Read and safely parse an XML file using `utf-8-sig`."""
    return parse_xml_string(read_text_utf8_sig(path), source=str(path))


def local_tag(tag: str) -> str:
    """Return an XML tag name without its Clark-notation namespace prefix."""
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag
