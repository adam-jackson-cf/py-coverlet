"""Entity-safe XML parsing helpers using only the Python standard library."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import NoReturn
from xml.parsers import expat

DEFAULT_MAX_FILE_BYTES: int = 10 * 1024 * 1024  # 10 MiB safety cap for text/XML reads

_FORBIDDEN_XML_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_XML_ENCODING_DECL_RE = re.compile(
    r'^(<\?xml\b[^>]*?\bencoding\s*=\s*)(["\'])([^"\']+)\2',
    re.IGNORECASE,
)


class UnsafeXmlError(ValueError):
    """Raised when an XML payload contains forbidden DTD or ENTITY declarations."""


class FileSizeLimitError(ValueError):
    """Raised when a file exceeds its configured maximum byte read limit."""

    def __init__(
        self,
        path: Path | str,
        *,
        max_bytes: int,
        actual_bytes: int | None = None,
    ) -> None:
        self.path = str(path)
        self.max_bytes = max_bytes
        self.actual_bytes = actual_bytes
        detail = f" ({actual_bytes} bytes)" if actual_bytes is not None else ""
        super().__init__(
            f"File exceeds maximum read limit of {max_bytes} bytes{detail}: {path}"
        )


def decode_xml_bytes(raw: bytes) -> str:
    """Decode XML bytes cleanly, supporting UTF-16 LE/BE (with or without BOM) and UTF-8."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    # BOM-less UTF-16 heuristic (e.g. .NET XmlWriter emitting UTF-16LE/BE XML)
    if len(raw) >= 4:
        if raw[:2] in {b"<\x00", b"\r\x00", b"\n\x00", b" \x00"} and raw[1] == 0:
            return raw.decode("utf-16-le", errors="replace")
        if raw[:2] in {b"\x00<", b"\x00\r", b"\x00\n", b"\x00 "} and raw[0] == 0:
            return raw.decode("utf-16-be", errors="replace")
    return raw.decode("utf-8-sig", errors="replace")


def read_prefix_bytes(path: Path, max_bytes: int) -> bytes:
    """Read up to `max_bytes` prefix bytes for intentional format sniffing (never for full parsing)."""
    if max_bytes <= 0:
        return b""
    with path.open("rb") as fh:
        return fh.read(max_bytes)


def read_bounded_bytes(path: Path, max_bytes: int = DEFAULT_MAX_FILE_BYTES) -> bytes:
    """Read all bytes from `path`, raising `FileSizeLimitError` if it exceeds `max_bytes`.

    Reads at most `max_bytes + 1` bytes so oversized inputs cannot exhaust memory and are
    never silently truncated mid-file.
    """
    if max_bytes < 0:
        raise ValueError(f"max_bytes must be non-negative, got {max_bytes}")
    with path.open("rb") as fh:
        data = fh.read(max_bytes + 1)
    if len(data) > max_bytes:
        try:
            actual_bytes: int | None = path.stat().st_size
        except OSError:
            actual_bytes = None
        raise FileSizeLimitError(path, max_bytes=max_bytes, actual_bytes=actual_bytes)
    return data


def read_text_utf8_sig(path: Path, *, max_bytes: int = DEFAULT_MAX_FILE_BYTES) -> str:
    """Read a text file with UTF-8 BOM handling (`utf-8-sig`), failing closed above `max_bytes`."""
    return read_bounded_bytes(path, max_bytes=max_bytes).decode(
        "utf-8-sig", errors="replace"
    )


def read_xml_text(path: Path, *, max_bytes: int = DEFAULT_MAX_FILE_BYTES) -> str:
    """Read an XML file as text, decoding UTF-16 LE/BE or UTF-8 and failing closed above `max_bytes`."""
    return decode_xml_bytes(read_bounded_bytes(path, max_bytes=max_bytes))


def _parse_with_hardened_expat(payload: bytes | str, *, source: str) -> ET.Element:
    """Parse XML bytes or str via expat with DTD/ENTITY/ExternalEntity blockers installed."""
    builder = ET.TreeBuilder()
    parser = expat.ParserCreate(namespace_separator="}")
    parser.buffer_text = True

    def _forbid_dtd(*_args: object, **_kwargs: object) -> NoReturn:
        raise UnsafeXmlError(
            f"Refusing to parse XML with DTD/ENTITY declaration in {source}"
        )

    parser.StartDoctypeDeclHandler = _forbid_dtd
    parser.EntityDeclHandler = _forbid_dtd
    parser.UnparsedEntityDeclHandler = _forbid_dtd
    parser.ExternalEntityRefHandler = _forbid_dtd

    def _clark(name: str) -> str:
        if "}" in name:
            ns, local = name.rsplit("}", 1)
            return f"{{{ns}}}{local}"
        return name

    def _start(tag: str, attrs: dict[str, str]) -> None:
        clean_attrs = {_clark(k): v for k, v in attrs.items()}
        builder.start(_clark(tag), clean_attrs)

    def _end(tag: str) -> None:
        builder.end(_clark(tag))

    parser.StartElementHandler = _start
    parser.EndElementHandler = _end
    parser.CharacterDataHandler = builder.data

    try:
        parser.Parse(payload, True)
    except UnsafeXmlError:
        raise
    except expat.ExpatError as exc:
        raise ValueError(f"Malformed XML in {source}: {exc}") from exc

    return builder.close()


def parse_xml_bytes(raw: bytes, *, source: str = "<memory>") -> ET.Element:
    """Parse XML bytes safely (UTF-8, UTF-16 LE/BE) with expat DTD/ENTITY rejection."""
    decoded_preview = decode_xml_bytes(raw)
    if _FORBIDDEN_XML_RE.search(decoded_preview):
        raise UnsafeXmlError(
            f"Refusing to parse XML with DTD/ENTITY declaration in {source}"
        )
    # Feed raw bytes directly to expat so UTF-16/UTF-8 BOMs and encoding declarations match natively.
    return _parse_with_hardened_expat(raw, source=source)


def parse_xml_string(xml_text: str, *, source: str = "<memory>") -> ET.Element:
    """Parse an XML string safely, rejecting DTD and ENTITY declarations at the expat layer."""
    cleaned = xml_text.lstrip("\ufeff")
    if _FORBIDDEN_XML_RE.search(cleaned):
        raise UnsafeXmlError(
            f"Refusing to parse XML with DTD/ENTITY declaration in {source}"
        )
    # When callers pass an already-decoded Python str that still declares `encoding="utf-16"`,
    # expat encodes Python str inputs as UTF-8 internally; normalize the declaration to utf-8.
    stripped = cleaned.lstrip()
    if stripped.startswith("<?xml"):
        m = _XML_ENCODING_DECL_RE.match(stripped)
        if m and m.group(3).lower().startswith("utf-16"):
            cleaned = _XML_ENCODING_DECL_RE.sub(r'\1"utf-8"', stripped, count=1)
    return _parse_with_hardened_expat(cleaned, source=source)


def parse_xml_file(path: Path) -> ET.Element:
    """Read an XML file once and parse safely (UTF-8 and UTF-16 LE/BE) with expat DTD blocking."""
    return parse_xml_bytes(path.read_bytes(), source=str(path))


def local_tag(tag: str) -> str:
    """Return an XML tag name without its Clark-notation namespace prefix."""
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag
