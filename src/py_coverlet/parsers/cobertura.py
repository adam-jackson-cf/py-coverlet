"""Entity-safe Cobertura XML parser matching Coverlet's schema and counters."""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from py_coverlet.models import (
    BranchPoint,
    ClassCoverage,
    CoverageReport,
    FileCoverage,
    MethodCoverage,
    ModuleCoverage,
)
from py_coverlet.paths import normalize_coverage_path
from py_coverlet.xml_safety import local_tag, parse_xml_file, parse_xml_string

_CONDITION_COV_RE = re.compile(r"\((\d+)\s*/\s*(\d+)\)")
_PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)%")


def _parse_int(value: str | None, default: int = 0) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except (ValueError, OverflowError, TypeError):
        try:
            fval = float(value)
        except (ValueError, OverflowError, TypeError):
            return default
        if not math.isfinite(fval):
            return default
        try:
            return int(fval)
        except (ValueError, OverflowError):
            return default


def _parse_line_elements(
    lines_el: ET.Element,
) -> tuple[dict[int, int], list[BranchPoint], dict[int, tuple[int, int]]]:
    lines: dict[int, int] = {}
    branches: list[BranchPoint] = []
    line_branch_totals: dict[int, tuple[int, int]] = {}

    for child in lines_el:
        if local_tag(child.tag) != "line":
            continue
        number = _parse_int(child.attrib.get("number"), 0)
        if number < 1:
            continue
        hits = _parse_int(child.attrib.get("hits"), -1)
        if hits < 0:
            continue
        lines[number] = lines.get(number, 0) + hits

        is_branch = child.attrib.get("branch", "false").strip().lower() == "true"
        cond_cov = child.attrib.get("condition-coverage", "")
        if is_branch or cond_cov:
            match = _CONDITION_COV_RE.search(cond_cov)
            if match:
                cov = int(match.group(1))
                tot = int(match.group(2))
                if number in line_branch_totals:
                    ec, et = line_branch_totals[number]
                    line_branch_totals[number] = (
                        min(max(ec, cov), max(et, tot)),
                        max(et, tot),
                    )
                else:
                    line_branch_totals[number] = (cov, tot)

            # Parse optional <conditions><condition number="..." type="..." coverage="..."/></conditions>
            # We store exact line_branch_totals from condition-coverage for 0.00pp parity with Coverlet,
            # while keeping branches empty unless explicit per-path points are parsed from OpenCover/JSON/LCOV.
            if not match:
                conds_el = next(
                    (c for c in child if local_tag(c.tag) == "conditions"), None
                )
                if conds_el is not None:
                    cond_elems = [
                        c for c in conds_el if local_tag(c.tag) == "condition"
                    ]
                    if cond_elems:
                        tot_c = len(cond_elems)
                        cov_c = 0
                        for ce in cond_elems:
                            pm = _PERCENT_RE.search(ce.attrib.get("coverage", ""))
                            if pm and float(pm.group(1)) > 0.0:
                                cov_c += 1
                        line_branch_totals[number] = (cov_c, tot_c)

    return lines, branches, line_branch_totals


def _merge_dict_int(dst: dict[int, int], src: dict[int, int]) -> None:
    for ln, hits in src.items():
        dst[ln] = dst.get(ln, 0) + hits


def _merge_line_branch_totals(
    dst: dict[int, tuple[int, int]], src: dict[int, tuple[int, int]]
) -> None:
    for ln, (cov, tot) in src.items():
        if ln in dst:
            ec, et = dst[ln]
            dst[ln] = (min(max(ec, cov), max(et, tot)), max(et, tot))
        else:
            dst[ln] = (cov, tot)


def _parse_cobertura_root(
    root: ET.Element,
    *,
    source_name: str = "<memory>",
    repo_root: Path | None = None,
    known_files: set[str] | None = None,
) -> CoverageReport:
    if local_tag(root.tag) != "coverage":
        raise ValueError(
            f"Expected <coverage> root element in Cobertura XML ({source_name}), got <{root.tag}>"
        )

    sources: list[str] = []
    for child in root:
        if local_tag(child.tag) == "sources":
            for src_el in child:
                if local_tag(src_el.tag) == "source" and src_el.text:
                    sources.append(src_el.text.strip())

    modules: dict[str, ModuleCoverage] = {}
    for child in root:
        if local_tag(child.tag) != "packages":
            continue
        for pkg_el in child:
            if local_tag(pkg_el.tag) != "package":
                continue
            pkg_name = pkg_el.attrib.get("name", "default").strip() or "default"
            module = modules.setdefault(pkg_name, ModuleCoverage(name=pkg_name))

            for pkg_child in pkg_el:
                if local_tag(pkg_child.tag) != "classes":
                    continue
                for cls_el in pkg_child:
                    if local_tag(cls_el.tag) != "class":
                        continue
                    cls_name = cls_el.attrib.get("name", "").strip()
                    raw_filename = cls_el.attrib.get("filename", "").strip()
                    norm_path = normalize_coverage_path(
                        raw_filename,
                        sources=sources,
                        repo_root=repo_root,
                        known_files=known_files,
                    )
                    if not norm_path:
                        norm_path = raw_filename or f"{pkg_name}/{cls_name}"

                    file_cov = module.files.setdefault(
                        norm_path,
                        FileCoverage(path=norm_path, original_path=raw_filename),
                    )
                    cls_complexity = _parse_int(cls_el.attrib.get("complexity"), 0)

                    methods: dict[str, MethodCoverage] = {}
                    cls_lines: dict[int, int] = {}
                    cls_branches: list[BranchPoint] = []
                    cls_lbt: dict[int, tuple[int, int]] = {}

                    for cls_child in cls_el:
                        ctag = local_tag(cls_child.tag)
                        if ctag == "methods":
                            for meth_el in cls_child:
                                if local_tag(meth_el.tag) != "method":
                                    continue
                                m_name = meth_el.attrib.get("name", "").strip()
                                m_sig = meth_el.attrib.get("signature", "").strip()
                                base_key = f"{m_name}{m_sig}" if m_sig else m_name
                                m_comp = _parse_int(meth_el.attrib.get("complexity"), 0)
                                m_lines: dict[int, int] = {}
                                m_branches: list[BranchPoint] = []
                                m_lbt: dict[int, tuple[int, int]] = {}
                                for mc in meth_el:
                                    if local_tag(mc.tag) == "lines":
                                        ml, mb, mlbt = _parse_line_elements(mc)
                                        _merge_dict_int(m_lines, ml)
                                        m_branches.extend(mb)
                                        _merge_line_branch_totals(m_lbt, mlbt)
                                # Cobertura omits return types from `signature`, so distinct
                                # C# conversion operators (e.g. `op_Explicit(JToken)` -> int/string/bool)
                                # share `(name, signature)` across separate `<method>` elements.
                                # Disambiguate colliding keys deterministically by first line / ordinal.
                                m_key = base_key
                                if m_key in methods:
                                    first_ln = min(m_lines) if m_lines else 0
                                    candidate = f"{base_key}@{first_ln}"
                                    suffix = 1
                                    while candidate in methods:
                                        suffix += 1
                                        candidate = f"{base_key}@{first_ln}#{suffix}"
                                    m_key = candidate
                                methods[m_key] = MethodCoverage(
                                    name=m_name,
                                    signature=m_sig,
                                    lines=m_lines,
                                    branches=m_branches,
                                    line_branch_totals=m_lbt,
                                    complexity=m_comp,
                                    is_auto_property=(
                                        m_name.startswith(("get_", "set_"))
                                        and len(m_lines) <= 1
                                    ),
                                )
                        elif ctag == "lines":
                            cl, cb, clbt = _parse_line_elements(cls_child)
                            _merge_dict_int(cls_lines, cl)
                            cls_branches.extend(cb)
                            _merge_line_branch_totals(cls_lbt, clbt)

                    if not cls_lines and methods:
                        for m in methods.values():
                            _merge_dict_int(cls_lines, m.lines)
                            _merge_line_branch_totals(cls_lbt, m.line_branch_totals)

                    if cls_name in file_cov.classes:
                        existing_cls = file_cov.classes[cls_name]
                        _merge_dict_int(existing_cls.lines, cls_lines)
                        existing_cls.branches.extend(cls_branches)
                        _merge_line_branch_totals(
                            existing_cls.line_branch_totals, cls_lbt
                        )
                        for mk, mv in methods.items():
                            if mk in existing_cls.methods:
                                pm = existing_cls.methods[mk]
                                _merge_dict_int(pm.lines, mv.lines)
                                pm.branches.extend(mv.branches)
                                _merge_line_branch_totals(
                                    pm.line_branch_totals, mv.line_branch_totals
                                )
                            else:
                                existing_cls.methods[mk] = mv
                    else:
                        file_cov.classes[cls_name] = ClassCoverage(
                            name=cls_name,
                            filename=norm_path,
                            lines=cls_lines,
                            branches=cls_branches,
                            line_branch_totals=cls_lbt,
                            methods=methods,
                            complexity=cls_complexity,
                        )

                    _merge_dict_int(file_cov.lines, cls_lines)
                    file_cov.branches.extend(cls_branches)
                    _merge_line_branch_totals(file_cov.line_branch_totals, cls_lbt)
                    for mk, mv in methods.items():
                        file_cov.methods[f"{cls_name}::{mk}"] = mv

    ts_raw = root.attrib.get("timestamp")
    timestamp = _parse_int(ts_raw, 0) if ts_raw else None
    version = root.attrib.get("version", "")

    return CoverageReport(
        mode="runtime",
        source_format="cobertura",
        sources=tuple(sources),
        modules=modules,
        artifacts=(source_name,) if source_name != "<memory>" else (),
        timestamp=timestamp,
        version=version,
    )


def parse_cobertura_xml(
    xml_text: str,
    *,
    source_name: str = "<memory>",
    repo_root: Path | None = None,
    known_files: set[str] | None = None,
) -> CoverageReport:
    """Parse a Cobertura XML string into a `CoverageReport`."""
    root = parse_xml_string(xml_text, source=source_name)
    return _parse_cobertura_root(
        root,
        source_name=source_name,
        repo_root=repo_root,
        known_files=known_files,
    )


def parse_cobertura(
    path: Path | str,
    *,
    repo_root: Path | None = None,
    known_files: set[str] | None = None,
) -> CoverageReport:
    """Parse a Cobertura XML file (UTF-8 or UTF-16) in a single read into a `CoverageReport`."""
    file_path = Path(path)
    root = parse_xml_file(file_path)
    return _parse_cobertura_root(
        root,
        source_name=str(file_path),
        repo_root=repo_root,
        known_files=known_files,
    )
