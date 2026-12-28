"""Coverage artifact and `.runsettings` parsers for py-coverlet."""

from __future__ import annotations

from pathlib import Path

from py_coverlet.models import CoverageReport
from py_coverlet.parsers.cobertura import parse_cobertura, parse_cobertura_xml
from py_coverlet.parsers.coverlet_json import (
    parse_coverlet_json,
    parse_coverlet_json_text,
)
from py_coverlet.parsers.lcov import parse_lcov, parse_lcov_text
from py_coverlet.parsers.opencover import parse_opencover, parse_opencover_xml
from py_coverlet.parsers.runsettings import parse_runsettings, parse_runsettings_xml
from py_coverlet.xml_safety import decode_xml_bytes, read_prefix_bytes


def detect_coverage_format(path: Path) -> str:
    """Detect whether a coverage artifact is Cobertura, OpenCover, Coverlet JSON, or LCOV."""
    name = path.name.lower()
    if name.endswith(".json"):
        return "coverlet-json"
    if name.endswith((".info", ".lcov")):
        return "lcov"

    head = decode_xml_bytes(read_prefix_bytes(path, 8192))[:4096].lstrip()
    if head.startswith("{"):
        return "coverlet-json"
    if "<CoverageSession" in head or "<coveragesession" in head.lower():
        return "opencover"
    if "<coverage" in head.lower():
        return "cobertura"
    if "SF:" in head and ("DA:" in head or "end_of_record" in head):
        return "lcov"
    raise ValueError(f"Unrecognized Coverlet coverage artifact format: {path}")


def parse_coverage_file(
    path: Path | str,
    *,
    repo_root: Path | None = None,
    known_files: set[str] | None = None,
) -> CoverageReport:
    """Auto-detect and parse any supported Coverlet artifact file."""
    file_path = Path(path)
    fmt = detect_coverage_format(file_path)
    if fmt == "cobertura":
        return parse_cobertura(file_path, repo_root=repo_root, known_files=known_files)
    if fmt == "opencover":
        return parse_opencover(file_path, repo_root=repo_root, known_files=known_files)
    if fmt == "coverlet-json":
        return parse_coverlet_json(
            file_path, repo_root=repo_root, known_files=known_files
        )
    if fmt == "lcov":
        return parse_lcov(file_path, repo_root=repo_root, known_files=known_files)
    raise ValueError(f"Unsupported coverage format {fmt!r} for {file_path}")


__all__ = [
    "detect_coverage_format",
    "parse_cobertura",
    "parse_cobertura_xml",
    "parse_coverage_file",
    "parse_coverlet_json",
    "parse_coverlet_json_text",
    "parse_lcov",
    "parse_lcov_text",
    "parse_opencover",
    "parse_opencover_xml",
    "parse_runsettings",
    "parse_runsettings_xml",
]
