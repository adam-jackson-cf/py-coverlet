"""Coverlet native JSON (`coverage.json`) parser."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from py_coverlet.models import (
    BranchPoint,
    ClassCoverage,
    CoverageReport,
    FileCoverage,
    MethodCoverage,
    ModuleCoverage,
)
from py_coverlet.paths import normalize_coverage_path


def _normalize_assembly_name(name: str) -> str:
    cleaned = name.strip()
    for suffix in (".dll", ".exe", ".DLL", ".EXE"):
        if cleaned.endswith(suffix):
            return cleaned[: -len(suffix)]
    return cleaned or "default"


def _is_auto_prop_name(method_name: str, line_count: int) -> bool:
    if line_count > 1:
        return False
    # Coverlet JSON method names look like: "System.String SampleLib.Calculator::get_Name()"
    short = method_name.rsplit("::", 1)[-1]
    return short.startswith(("get_", "set_"))


def _parse_strict_int(value: Any, *, allow_string: bool = False) -> int | None:
    """Parse an integer strictly, rejecting booleans, NaN/Infinity, and non-integral floats."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return None
        try:
            return int(value)
        except (ValueError, OverflowError):
            return None
    if allow_string and isinstance(value, str):
        try:
            return int(value.strip())
        except (ValueError, OverflowError):
            return None
    return None


def parse_coverlet_json_text(
    json_text: str,
    *,
    source_name: str = "<memory>",
    repo_root: Path | None = None,
    known_files: set[str] | None = None,
) -> CoverageReport:
    """Parse Coverlet native JSON text into a `CoverageReport`."""
    raw: Any = json.loads(json_text.lstrip("\ufeff"))
    if not isinstance(raw, dict):
        raise ValueError(
            f"Expected JSON object at root of Coverlet JSON ({source_name})"
        )

    modules: dict[str, ModuleCoverage] = {}
    for raw_mod_name, docs in raw.items():
        if not isinstance(raw_mod_name, str) or not isinstance(docs, dict):
            continue
        mod_name = _normalize_assembly_name(raw_mod_name)
        module = modules.setdefault(mod_name, ModuleCoverage(name=mod_name))

        for raw_file_path, classes in docs.items():
            if not isinstance(raw_file_path, str) or not isinstance(classes, dict):
                continue
            norm_path = normalize_coverage_path(
                raw_file_path,
                repo_root=repo_root,
                known_files=known_files,
            )
            if not norm_path:
                norm_path = raw_file_path

            file_cov = module.files.setdefault(
                norm_path,
                FileCoverage(path=norm_path, original_path=raw_file_path),
            )

            for cls_name, methods in classes.items():
                if not isinstance(cls_name, str) or not isinstance(methods, dict):
                    continue
                cls_cov = file_cov.classes.setdefault(
                    cls_name,
                    ClassCoverage(name=cls_name, filename=norm_path),
                )

                for meth_name, meth_body in methods.items():
                    if not isinstance(meth_name, str) or not isinstance(meth_body, dict):
                        continue
                    lines_raw = meth_body.get("Lines", {})
                    branches_raw = meth_body.get("Branches", [])

                    m_lines: dict[int, int] = {}
                    if isinstance(lines_raw, dict):
                        for ln_str, hits_val in lines_raw.items():
                            ln_int = _parse_strict_int(ln_str, allow_string=True)
                            hits_int = _parse_strict_int(hits_val)
                            if (
                                ln_int is None
                                or ln_int < 1
                                or hits_int is None
                                or hits_int < 0
                            ):
                                continue
                            m_lines[ln_int] = m_lines.get(ln_int, 0) + hits_int

                    m_branches: list[BranchPoint] = []
                    if isinstance(branches_raw, list):
                        for b_item in branches_raw:
                            if not isinstance(b_item, dict):
                                continue
                            b_line = _parse_strict_int(b_item.get("Line"))
                            b_hits = _parse_strict_int(b_item.get("Hits", 0))
                            b_offset = _parse_strict_int(b_item.get("Offset", 0))
                            b_end_offset = _parse_strict_int(b_item.get("EndOffset", 0))
                            b_path = _parse_strict_int(b_item.get("Path", 0))
                            b_ordinal = _parse_strict_int(b_item.get("Ordinal", 0))
                            if (
                                b_line is None
                                or b_line < 1
                                or b_hits is None
                                or b_hits < 0
                                or b_offset is None
                                or b_end_offset is None
                                or b_path is None
                                or b_ordinal is None
                            ):
                                continue
                            m_branches.append(
                                BranchPoint(
                                    line=b_line,
                                    offset=b_offset,
                                    end_offset=b_end_offset,
                                    path=b_path,
                                    ordinal=b_ordinal,
                                    hits=b_hits,
                                )
                            )

                    meth_obj = MethodCoverage(
                        name=meth_name,
                        lines=m_lines,
                        branches=m_branches,
                        is_auto_property=_is_auto_prop_name(meth_name, len(m_lines)),
                    )
                    if meth_name in cls_cov.methods:
                        prev = cls_cov.methods[meth_name]
                        for ln, hits in m_lines.items():
                            prev.lines[ln] = prev.lines.get(ln, 0) + hits
                        prev.branches.extend(m_branches)
                    else:
                        cls_cov.methods[meth_name] = meth_obj

                    for ln, hits in m_lines.items():
                        cls_cov.lines[ln] = cls_cov.lines.get(ln, 0) + hits
                        file_cov.lines[ln] = file_cov.lines.get(ln, 0) + hits
                    cls_cov.branches.extend(m_branches)
                    file_cov.branches.extend(m_branches)
                    file_cov.methods[f"{cls_name}::{meth_name}"] = meth_obj

    return CoverageReport(
        mode="runtime",
        source_format="coverlet-json",
        modules=modules,
        artifacts=(source_name,) if source_name != "<memory>" else (),
    )


def parse_coverlet_json(
    path: Path | str,
    *,
    repo_root: Path | None = None,
    known_files: set[str] | None = None,
) -> CoverageReport:
    """Parse a Coverlet native JSON file (`coverage.json`) into a `CoverageReport`."""
    file_path = Path(path)
    text = file_path.read_text(encoding="utf-8-sig", errors="replace")
    return parse_coverlet_json_text(
        text,
        source_name=str(file_path),
        repo_root=repo_root,
        known_files=known_files,
    )
