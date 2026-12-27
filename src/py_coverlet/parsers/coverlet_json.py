"""Coverlet native JSON (`coverage.json`) parser."""

from __future__ import annotations

import json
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
                            try:
                                ln_int = int(ln_str)
                                hits_int = int(hits_val)
                            except (TypeError, ValueError):
                                continue
                            m_lines[ln_int] = m_lines.get(ln_int, 0) + hits_int

                    m_branches: list[BranchPoint] = []
                    if isinstance(branches_raw, list):
                        for b_item in branches_raw:
                            if not isinstance(b_item, dict):
                                continue
                            try:
                                b_line = int(b_item.get("Line", -1))
                                if b_line < 0:
                                    continue
                                m_branches.append(
                                    BranchPoint(
                                        line=b_line,
                                        offset=int(b_item.get("Offset", 0)),
                                        end_offset=int(b_item.get("EndOffset", 0)),
                                        path=int(b_item.get("Path", 0)),
                                        ordinal=int(b_item.get("Ordinal", 0)),
                                        hits=int(b_item.get("Hits", 0)),
                                    )
                                )
                            except (TypeError, ValueError):
                                continue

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
