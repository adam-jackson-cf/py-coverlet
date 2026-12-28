"""Cobertura XML, Enaible JSON, and Coverlet ASCII table serializers."""

from __future__ import annotations

import math
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from typing import Any

from py_coverlet.models import (
    ClassCoverage,
    CoverageReport,
    FileCoverage,
    MethodCoverage,
)


def _format_rate(rate: float) -> str:
    """Format a [0, 1] rate matching Coverlet's 4-decimal truncated style."""
    truncated = math.floor(rate * 10000.0 + 1e-9) / 10000.0
    if truncated == 0.0:
        return "0"
    if truncated == 1.0:
        return "1"
    return f"{truncated:.4f}".rstrip("0").rstrip(".")


def _line_branch_map(
    branches: list[Any],
    line_branch_totals: dict[int, tuple[int, int]],
) -> dict[int, tuple[int, int]]:
    if branches:
        counts: dict[int, list[int]] = {}
        for bp in branches:
            entry = counts.setdefault(bp.line, [0, 0])
            entry[1] += 1
            if bp.hits > 0:
                entry[0] += 1
        return {ln: (v[0], v[1]) for ln, v in counts.items()}
    return dict(line_branch_totals)


def _append_lines_element(
    parent: ET.Element,
    lines: dict[int, int],
    branches: list[Any],
    line_branch_totals: dict[int, tuple[int, int]],
) -> None:
    lines_el = ET.SubElement(parent, "lines")
    br_map = _line_branch_map(branches, line_branch_totals)
    for ln in sorted(lines):
        hits = lines[ln]
        attrs: dict[str, str] = {
            "number": str(ln),
            "hits": str(hits),
        }
        if ln in br_map and br_map[ln][1] > 0:
            cov, tot = br_map[ln]
            pct = math.floor((cov / tot) * 100.0 + 1e-9)
            attrs["branch"] = "True"
            attrs["condition-coverage"] = f"{pct}% ({cov}/{tot})"
        else:
            attrs["branch"] = "False"
        ET.SubElement(lines_el, "line", attrs)


def _build_class_element(
    parent: ET.Element,
    cls: ClassCoverage,
) -> None:
    cs = cls.summary()
    cls_el = ET.SubElement(
        parent,
        "class",
        {
            "name": cls.name,
            "filename": cls.filename,
            "line-rate": _format_rate(cs.line_rate),
            "branch-rate": _format_rate(cs.branch_rate),
            "complexity": str(cls.complexity),
        },
    )
    methods_el = ET.SubElement(cls_el, "methods")
    for m_key in sorted(cls.methods):
        meth: MethodCoverage = cls.methods[m_key]
        m_el = ET.SubElement(
            methods_el,
            "method",
            {
                "name": meth.name,
                "signature": meth.signature,
                "line-rate": _format_rate(meth.line_rate),
                "branch-rate": _format_rate(meth.branch_rate),
                "complexity": str(meth.complexity),
            },
        )
        _append_lines_element(
            m_el, meth.lines, meth.branches, meth.line_branch_totals
        )
    _append_lines_element(
        cls_el, cls.lines, cls.branches, cls.line_branch_totals
    )


def to_cobertura_xml(report: CoverageReport) -> str:
    """Serialize a `CoverageReport` to Coverlet-compatible Cobertura XML."""
    summary = report.summary
    ts = report.timestamp if report.timestamp is not None else int(time.time())
    root = ET.Element(
        "coverage",
        {
            "line-rate": _format_rate(summary.line_rate),
            "branch-rate": _format_rate(summary.branch_rate),
            "version": report.version or "1.9",
            "timestamp": str(ts),
            "lines-covered": str(summary.lines_covered),
            "lines-valid": str(summary.lines_valid),
            "branches-covered": str(summary.branches_covered),
            "branches-valid": str(summary.branches_valid),
        },
    )

    sources_el = ET.SubElement(root, "sources")
    for src in report.sources:
        src_el = ET.SubElement(sources_el, "source")
        src_el.text = src

    packages_el = ET.SubElement(root, "packages")
    for mod_name in sorted(report.modules):
        mod = report.modules[mod_name]
        ms = mod.summary()
        total_complexity = sum(
            cls.complexity
            for fcov in mod.files.values()
            for cls in fcov.classes.values()
        )
        pkg_el = ET.SubElement(
            packages_el,
            "package",
            {
                "name": mod_name,
                "line-rate": _format_rate(ms.line_rate),
                "branch-rate": _format_rate(ms.branch_rate),
                "complexity": str(total_complexity),
            },
        )
        classes_el = ET.SubElement(pkg_el, "classes")
        for fpath in sorted(mod.files):
            fcov: FileCoverage = mod.files[fpath]
            if fcov.classes:
                for cls_name in sorted(fcov.classes):
                    _build_class_element(classes_el, fcov.classes[cls_name])
            else:
                synthetic = ClassCoverage(
                    name=fpath,
                    filename=fpath,
                    lines=fcov.lines,
                    branches=fcov.branches,
                    line_branch_totals=fcov.line_branch_totals,
                    methods=fcov.methods,
                )
                _build_class_element(classes_el, synthetic)

    ET.indent(root, space="  ")
    body = ET.tostring(root, encoding="unicode")
    return f'<?xml version="1.0" encoding="utf-8"?>\n{body}\n'


def to_enaible_json(report: CoverageReport) -> dict[str, Any]:
    """Serialize a `CoverageReport` into the unified Enaible coverage JSON schema.

    Guarantees strict epistemic separation:
    - `summary.line_pct` / `branch_pct` / `method_pct` are `None` whenever `mode != "runtime"`.
    - Individual files without runtime coverage data are explicitly marked `status="unmeasured"`,
      never fabricated with fake static percentages.
    """
    is_runtime = report.mode in {"runtime", "hybrid"}
    summary = report.summary

    summary_payload: dict[str, Any] = {
        "mode": report.mode,
        "lines_covered": summary.lines_covered if is_runtime else None,
        "lines_valid": summary.lines_valid if is_runtime else None,
        "line_pct": summary.line_pct if is_runtime else None,
        "branches_covered": summary.branches_covered if is_runtime else None,
        "branches_valid": summary.branches_valid if is_runtime else None,
        "branch_pct": summary.branch_pct if is_runtime else None,
        "methods_covered": summary.methods_covered if is_runtime else None,
        "methods_valid": summary.methods_valid if is_runtime else None,
        "method_pct": summary.method_pct if is_runtime else None,
    }

    modules_payload: list[dict[str, Any]] = []
    if is_runtime:
        for mod_name, ms in report.module_summaries.items():
            modules_payload.append(
                {
                    "name": mod_name,
                    "lines_covered": ms.lines_covered,
                    "lines_valid": ms.lines_valid,
                    "line_pct": ms.line_pct,
                    "branches_covered": ms.branches_covered,
                    "branches_valid": ms.branches_valid,
                    "branch_pct": ms.branch_pct,
                    "methods_covered": ms.methods_covered,
                    "methods_valid": ms.methods_valid,
                    "method_pct": ms.method_pct,
                }
            )

    runtime_files = report.files if is_runtime else {}
    links_by_prod: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if report.repository_analysis is not None:
        for link in report.repository_analysis.links:
            links_by_prod[link.production_path].append(
                {
                    "test_path": link.test_path,
                    "reachability": link.reachability,
                    "reason": link.reason,
                    "matched_symbols": list(link.matched_symbols),
                }
            )

    files_payload: list[dict[str, Any]] = []
    seen_paths: set[str] = set()

    if report.repository_analysis is not None:
        for finfo in report.repository_analysis.files:
            seen_paths.add(finfo.path)
            fcov = runtime_files.get(finfo.path)
            linked = links_by_prod.get(finfo.path, [])
            reachability = (
                "direct"
                if any(item["reachability"] == "direct" for item in linked)
                else (
                    "namespace"
                    if any(item["reachability"] == "namespace" for item in linked)
                    else "unreached"
                )
            )
            if fcov is not None:
                fs = fcov.summary()
                files_payload.append(
                    {
                        "path": finfo.path,
                        "status": "measured",
                        "surface_kind": finfo.surface_kind,
                        "project": finfo.project_path,
                        "assembly": finfo.assembly_name,
                        "namespaces": list(finfo.namespaces),
                        "lines_covered": fs.lines_covered,
                        "lines_valid": fs.lines_valid,
                        "line_pct": fs.line_pct,
                        "branches_covered": fs.branches_covered,
                        "branches_valid": fs.branches_valid,
                        "branch_pct": fs.branch_pct,
                        "methods_covered": fs.methods_covered,
                        "methods_valid": fs.methods_valid,
                        "method_pct": fs.method_pct,
                        "reachability": reachability,
                        "linked_tests": linked,
                    }
                )
            else:
                files_payload.append(
                    {
                        "path": finfo.path,
                        "status": "unmeasured",
                        "surface_kind": finfo.surface_kind,
                        "project": finfo.project_path,
                        "assembly": finfo.assembly_name,
                        "namespaces": list(finfo.namespaces),
                        "lines_covered": None,
                        "lines_valid": None,
                        "line_pct": None,
                        "branches_covered": None,
                        "branches_valid": None,
                        "branch_pct": None,
                        "methods_covered": None,
                        "methods_valid": None,
                        "method_pct": None,
                        "reachability": reachability,
                        "linked_tests": linked,
                    }
                )

    for fpath in sorted(runtime_files):
        if fpath in seen_paths:
            continue
        fcov = runtime_files[fpath]
        fs = fcov.summary()
        files_payload.append(
            {
                "path": fpath,
                "status": "measured",
                "surface_kind": "executable",
                "project": None,
                "assembly": None,
                "namespaces": [],
                "lines_covered": fs.lines_covered,
                "lines_valid": fs.lines_valid,
                "line_pct": fs.line_pct,
                "branches_covered": fs.branches_covered,
                "branches_valid": fs.branches_valid,
                "branch_pct": fs.branch_pct,
                "methods_covered": fs.methods_covered,
                "methods_valid": fs.methods_valid,
                "method_pct": fs.method_pct,
                "reachability": "unreached",
                "linked_tests": [],
            }
        )

    threshold_payload: dict[str, Any] | None = None
    if report.threshold_result is not None:
        threshold_payload = {
            "passed": report.threshold_result.passed,
            "failures": [
                {
                    "module": f.module,
                    "metric": f.metric,
                    "stat": f.stat,
                    "actual_pct": f.actual_pct,
                    "threshold_pct": f.threshold_pct,
                }
                for f in report.threshold_result.failures
            ],
        }

    repo_payload: dict[str, Any] | None = None
    if report.repository_analysis is not None:
        ra = report.repository_analysis
        surface_counts: dict[str, int] = defaultdict(int)
        for f in ra.files:
            surface_counts[f.surface_kind] += 1
        exec_prod = [f for f in ra.files if f.surface_kind == "executable"]
        linked_prod_paths = {link.production_path for link in ra.links}
        linked_test_paths = {link.test_path for link in ra.links}
        test_files = [f for f in ra.files if f.surface_kind == "test"]
        repo_payload = {
            "repo_root": ra.repo_root,
            "solutions": list(ra.solutions),
            "project_count": len(ra.projects),
            "root_namespace_override_count": ra.root_namespace_override_count,
            "bom_file_count": ra.bom_file_count,
            "surface_counts": dict(sorted(surface_counts.items())),
            "executable_production_count": len(exec_prod),
            "linked_executable_production_count": sum(
                1 for f in exec_prod if f.path in linked_prod_paths
            ),
            "test_file_count": len(test_files),
            "linked_test_file_count": sum(
                1 for f in test_files if f.path in linked_test_paths
            ),
            "link_count": len(ra.links),
            "polyglot_test_files": list(ra.polyglot_test_files),
            "runsettings_files": list(ra.runsettings_files),
        }

    return {
        "schema_version": "1.0",
        "tool": "py-coverlet",
        "mode": report.mode,
        "source_format": report.source_format,
        "artifacts": list(report.artifacts),
        "warnings": list(report.warnings),
        "summary": summary_payload,
        "modules": modules_payload,
        "files": files_payload,
        "threshold_result": threshold_payload,
        "repository_analysis": repo_payload,
    }


def format_summary_table(report: CoverageReport) -> str:
    """Format a Coverlet-style ASCII summary table."""
    if report.mode not in {"runtime", "hybrid"}:
        lines = [
            f"Mode: {report.mode} (no runtime coverage artifacts found)",
        ]
        if report.warnings:
            lines.extend(f"Warning: {w}" for w in report.warnings)
        if report.repository_analysis is not None:
            ra = report.repository_analysis
            exec_prod = [f for f in ra.files if f.surface_kind == "executable"]
            linked_prod = {link.production_path for link in ra.links}
            test_files = [f for f in ra.files if f.surface_kind == "test"]
            linked_tests = {link.test_path for link in ra.links}
            lines.append(
                f"Projects: {len(ra.projects)} "
                f"(RootNamespace overrides: {ra.root_namespace_override_count})"
            )
            lines.append(
                f"C# files: {len(ra.files)} (UTF-8 BOM: {ra.bom_file_count}) | "
                f"Executable prod: {len(exec_prod)} "
                f"(linked: {sum(1 for f in exec_prod if f.path in linked_prod)}) | "
                f"Tests: {len(test_files)} "
                f"(linked: {sum(1 for f in test_files if f.path in linked_tests)})"
            )
        return "\n".join(lines)

    mod_summaries = report.module_summaries
    name_width = max([len("Module"), len("Total"), len("Average"), *(len(m) for m in mod_summaries)], default=12)

    sep = f"+{'-' * (name_width + 2)}+{'-' * 10}+{'-' * 10}+{'-' * 10}+"
    header = f"| {'Module':<{name_width}} | {'Line':>8} | {'Branch':>8} | {'Method':>8} |"
    rows = [sep, header, sep]

    for mod_name, ms in mod_summaries.items():
        rows.append(
            f"| {mod_name:<{name_width}} | {ms.line_pct:>7.2f}% | {ms.branch_pct:>7.2f}% | {ms.method_pct:>7.2f}% |"
        )

    rows.append(sep)
    total = report.summary
    rows.append(
        f"| {'Total':<{name_width}} | {total.line_pct:>7.2f}% | {total.branch_pct:>7.2f}% | {total.method_pct:>7.2f}% |"
    )

    if mod_summaries:
        avg_line = (
            math.floor(
                (sum(m.line_pct for m in mod_summaries.values()) / len(mod_summaries))
                * 100.0
                + 1e-9
            )
            / 100.0
        )
        avg_branch = (
            math.floor(
                (sum(m.branch_pct for m in mod_summaries.values()) / len(mod_summaries))
                * 100.0
                + 1e-9
            )
            / 100.0
        )
        avg_method = (
            math.floor(
                (sum(m.method_pct for m in mod_summaries.values()) / len(mod_summaries))
                * 100.0
                + 1e-9
            )
            / 100.0
        )
        rows.append(
            f"| {'Average':<{name_width}} | {avg_line:>7.2f}% | {avg_branch:>7.2f}% | {avg_method:>7.2f}% |"
        )
    rows.append(sep)
    return "\n".join(rows)
