"""Entity-safe `.runsettings` / `coverletArgs.runsettings` parser."""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import cast

from py_coverlet.models import (
    DEFAULT_EXCLUDE_BY_ATTRIBUTE,
    CoverletSettings,
    ThresholdMetric,
    ThresholdStat,
)
from py_coverlet.xml_safety import local_tag, parse_xml_file, parse_xml_string

_VALID_THRESHOLD_METRICS: frozenset[str] = frozenset({"line", "branch", "method"})
_VALID_THRESHOLD_STATS: frozenset[str] = frozenset({"minimum", "total", "average"})


def _split_list(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    items = [
        part.strip()
        for part in re.split(r"[,;\r\n]+", raw)
        if part.strip()
    ]
    return tuple(items)


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None:
        return default
    lowered = raw.strip().lower()
    if lowered in {"true", "1", "yes"}:
        return True
    if lowered in {"false", "0", "no"}:
        return False
    return default


def _normalize_attr_name(name: str) -> str:
    cleaned = name.strip()
    if cleaned.endswith("Attribute") and len(cleaned) > len("Attribute"):
        return cleaned[: -len("Attribute")]
    return cleaned


def _parse_finite_float(raw: str) -> float | None:
    try:
        val = float(raw)
    except (ValueError, OverflowError):
        return None
    return val if math.isfinite(val) else None


def _parse_threshold(raw: str | None) -> tuple[float | None, dict[str, float]]:
    if not raw or not raw.strip():
        return None, {}
    parts = _split_list(raw)
    if len(parts) == 1 and "=" not in parts[0]:
        return _parse_finite_float(parts[0]), {}
    by_type: dict[str, float] = {}
    scalar: float | None = None
    for part in parts:
        if "=" in part:
            k, v = part.split("=", 1)
            key = k.strip().lower()
            if key in _VALID_THRESHOLD_METRICS:
                parsed = _parse_finite_float(v.strip())
                if parsed is not None:
                    by_type[key] = parsed
        else:
            parsed = _parse_finite_float(part)
            if parsed is not None:
                scalar = parsed
    return scalar, by_type


def _find_coverlet_config(root: ET.Element) -> ET.Element | None:
    """Locate the `<Configuration>` node of the XPlat Code Coverage collector."""
    for elem in root.iter():
        if local_tag(elem.tag) != "DataCollector":
            continue
        friendly = elem.attrib.get("friendlyName", "").strip().lower()
        uri = elem.attrib.get("uri", "").strip().lower()
        if "xplat code coverage" in friendly or "coverlet" in uri or "coverlet" in friendly:
            for child in elem:
                if local_tag(child.tag) == "Configuration":
                    return child
    return None


def _parse_runsettings_root(
    root: ET.Element,
    *,
    source_name: str | None = None,
) -> CoverletSettings:
    if local_tag(root.tag) != "RunSettings":
        raise ValueError(
            f"Expected <RunSettings> root element in {source_name or '<memory>'}, got <{root.tag}>"
        )

    config_el = _find_coverlet_config(root)
    if config_el is None:
        return CoverletSettings(source_path=source_name)

    values: dict[str, str] = {}
    for child in config_el:
        key = local_tag(child.tag).lower()
        values[key] = (child.text or "").strip()

    formats = _split_list(values.get("format")) or ("cobertura",)
    formats = tuple(f.lower() for f in formats)
    exclude = _split_list(values.get("exclude"))
    include = _split_list(values.get("include"))
    exclude_by_file = _split_list(values.get("excludebyfile"))

    raw_attrs = _split_list(values.get("excludebyattribute"))
    if raw_attrs:
        # Coverlet always honors ExcludeFromCodeCoverage alongside configured attributes
        # unless explicitly absent; preserve user list + normalized forms without duplicates.
        seen: list[str] = []
        for attr in (*DEFAULT_EXCLUDE_BY_ATTRIBUTE, *raw_attrs):
            norm = _normalize_attr_name(attr)
            if norm not in seen:
                seen.append(norm)
        exclude_by_attribute = tuple(seen)
    else:
        exclude_by_attribute = DEFAULT_EXCLUDE_BY_ATTRIBUTE

    include_directory = _split_list(values.get("includedirectory"))
    does_not_return = _split_list(values.get("doesnotreturnattribute"))
    skip_auto_props = _parse_bool(values.get("skipautoprops"), False)
    single_hit = _parse_bool(values.get("singlehit"), False)
    use_source_link = _parse_bool(values.get("usesourcelink"), False)
    include_test_assembly = _parse_bool(values.get("includetestassembly"), False)
    deterministic_report = _parse_bool(values.get("deterministicreport"), False)

    threshold, threshold_by_type = _parse_threshold(values.get("threshold"))

    raw_types = _split_list(values.get("thresholdtype"))
    parsed_types: list[ThresholdMetric] = []
    for rt in raw_types:
        low = rt.lower()
        if low in _VALID_THRESHOLD_METRICS:
            parsed_types.append(cast(ThresholdMetric, low))
    threshold_types: tuple[ThresholdMetric, ...] = (
        tuple(parsed_types) if parsed_types else ("line", "branch", "method")
    )

    raw_stat = values.get("thresholdstat", "minimum").strip().lower()
    threshold_stat: ThresholdStat = (
        cast(ThresholdStat, raw_stat)
        if raw_stat in _VALID_THRESHOLD_STATS
        else "minimum"
    )

    return CoverletSettings(
        formats=formats,
        exclude=exclude,
        include=include,
        exclude_by_file=exclude_by_file,
        exclude_by_attribute=exclude_by_attribute,
        include_directory=include_directory,
        does_not_return_attribute=does_not_return,
        skip_auto_props=skip_auto_props,
        single_hit=single_hit,
        use_source_link=use_source_link,
        include_test_assembly=include_test_assembly,
        deterministic_report=deterministic_report,
        threshold=threshold,
        threshold_by_type=threshold_by_type,
        threshold_types=threshold_types,
        threshold_stat=threshold_stat,
        source_path=source_name,
    )


def parse_runsettings_xml(
    xml_text: str,
    *,
    source_name: str | None = None,
) -> CoverletSettings:
    """Parse `.runsettings` XML text into `CoverletSettings`."""
    root = parse_xml_string(xml_text, source=source_name or "<memory>")
    return _parse_runsettings_root(root, source_name=source_name)


def parse_runsettings(path: Path | str) -> CoverletSettings:
    """Parse a `.runsettings` / `coverletArgs.runsettings` file (UTF-8 or UTF-16) in one read."""
    file_path = Path(path)
    root = parse_xml_file(file_path)
    return _parse_runsettings_root(root, source_name=str(file_path))
