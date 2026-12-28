"""Coverlet filter engine (`[Assembly]Type`, file globs, attributes, auto-props, thresholds)."""

from __future__ import annotations

import fnmatch
import math
import re
from pathlib import Path

from py_coverlet.models import (
    BranchPoint,
    ClassCoverage,
    CoverageReport,
    CoverageSummary,
    CoverletSettings,
    FileCoverage,
    MethodCoverage,
    ModuleCoverage,
    ThresholdFailure,
    ThresholdMetric,
    ThresholdResult,
)
from py_coverlet.paths import to_posix_separators

_ATTR_BLOCK_RE = re.compile(
    r"\[\s*([A-Za-z_][A-Za-z0-9_.]*(?:\s*\([^]]*\))?(?:\s*,\s*[A-Za-z_][A-Za-z0-9_.]*(?:\s*\([^]]*\))?)*)\s*\]"
)
_TYPE_DECL_RE = re.compile(
    r"\b(?:class|struct|record(?:\s+(?:class|struct))?|interface)\s+([A-Za-z_][A-Za-z0-9_]*)"
)
_METHOD_DECL_RE = re.compile(
    r"\b([A-Za-z_][A-Za-z0-9_]*)\s*(?:<[^>]+>)?\s*\("
)
_NS_DECL_RE = re.compile(r"^\s*namespace\s+([A-Za-z_][A-Za-z0-9_.]*)", re.MULTILINE)


def _wildcard_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate Coverlet wildcard (`*`, `?`) to a case-insensitive fullmatch regex."""
    escaped: list[str] = []
    for ch in pattern:
        if ch == "*":
            escaped.append(".*")
        elif ch == "?":
            # Matches Coverlet's `tests?` filter convention (0 or 1 character).
            escaped.append(".?")
        else:
            escaped.append(re.escape(ch))
    return re.compile(f"^{''.join(escaped)}$", re.IGNORECASE)


def parse_coverlet_filter(expr: str) -> tuple[str, str]:
    """Parse Coverlet `[Assembly-Filter]Type-Filter` syntax into `(assembly, type)` patterns."""
    cleaned = expr.strip()
    if cleaned.startswith("[") and "]" in cleaned:
        close_idx = cleaned.index("]")
        asm_pat = cleaned[1:close_idx].strip() or "*"
        type_pat = cleaned[close_idx + 1 :].strip() or "*"
        return asm_pat, type_pat
    return "*", cleaned or "*"


def matches_coverlet_filter(module_name: str, type_name: str, expr: str) -> bool:
    """Return True if `(module_name, type_name)` matches a Coverlet `[Assembly]Type` filter."""
    asm_pat, type_pat = parse_coverlet_filter(expr)
    asm_re = _wildcard_to_regex(asm_pat)
    if not asm_re.match(module_name):
        return False
    if type_pat == "*":
        return True
    type_re = _wildcard_to_regex(type_pat)
    if type_re.match(type_name):
        return True
    # Coverlet also normalizes nested class separators (`/` or `+` vs `.`).
    normalized_type = type_name.replace("/", ".").replace("+", ".")
    return bool(type_re.match(normalized_type))


def matches_file_glob(path: str, original_path: str, pattern: str) -> bool:
    """Match a Coverlet `<ExcludeByFile>` glob against POSIX normalized and original paths."""
    pat = to_posix_separators(pattern)
    if not pat:
        return False
    candidates = {to_posix_separators(path)}
    if original_path:
        candidates.add(to_posix_separators(original_path))
    # Support ** matching zero or more directories cleanly.
    regex_parts: list[str] = []
    i = 0
    while i < len(pat):
        if pat[i : i + 3] == "**/":
            regex_parts.append("(?:.*/)?")
            i += 3
        elif pat[i : i + 2] == "**":
            regex_parts.append(".*")
            i += 2
        elif pat[i] == "*":
            regex_parts.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            regex_parts.append("[^/]")
            i += 1
        else:
            regex_parts.append(re.escape(pat[i]))
            i += 1
    glob_re = re.compile(f"^{''.join(regex_parts)}$", re.IGNORECASE)

    for cand in candidates:
        if glob_re.match(cand):
            return True
        if fnmatch.fnmatch(cand.lower(), pat.lower()):
            return True
        # Coverlet allows filename-only patterns like `*.g.cs` to match at any depth.
        if "/" not in pat and fnmatch.fnmatch(cand.rsplit("/", 1)[-1].lower(), pat.lower()):
            return True
    return False


def _normalize_attr(name: str) -> str:
    short = name.strip().split("(", 1)[0].strip()
    if "." in short:
        short = short.rsplit(".", 1)[-1]
    if short.endswith("Attribute") and len(short) > len("Attribute"):
        return short[: -len("Attribute")].lower()
    return short.lower()


def _extract_excluded_symbols_from_source(
    source_path: Path, excluded_attrs: frozenset[str]
) -> tuple[set[str], set[str]]:
    """Scan a C# source file (UTF-8 BOM safe) for types and methods with excluded attributes."""
    if not source_path.is_file():
        return set(), set()
    try:
        text = source_path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return set(), set()

    namespaces = [m.group(1) for m in _NS_DECL_RE.finditer(text)]
    primary_ns = namespaces[0] if namespaces else ""
    excluded_types: set[str] = set()
    excluded_methods: set[str] = set()

    lines = text.splitlines()
    pending_attrs: set[str] = set()
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("//"):
            continue
        if stripped.startswith("["):
            for blk in _ATTR_BLOCK_RE.finditer(stripped):
                for raw_item in blk.group(1).split(","):
                    pending_attrs.add(_normalize_attr(raw_item))
            continue
        type_match = _TYPE_DECL_RE.search(stripped)
        if type_match:
            type_name = type_match.group(1)
            if pending_attrs & excluded_attrs:
                excluded_types.add(type_name)
                if primary_ns:
                    excluded_types.add(f"{primary_ns}.{type_name}")
            pending_attrs.clear()
            continue
        if pending_attrs & excluded_attrs:
            meth_match = _METHOD_DECL_RE.search(stripped)
            if meth_match:
                excluded_methods.add(meth_match.group(1))
        if stripped.endswith(";") or stripped.endswith("{") or stripped.endswith("}"):
            pending_attrs.clear()

    return excluded_types, excluded_methods


def _method_short_name(method_name: str) -> str:
    """Extract bare C# method name from Coverlet JSON/OpenCover/Cobertura names."""
    tail = method_name.rsplit("::", 1)[-1]
    return tail.split("(", 1)[0].split("<", 1)[0].strip()


def _recompute_class_and_file_from_methods(
    cls: ClassCoverage,
    *,
    single_hit: bool,
) -> ClassCoverage:
    """Rebuild class-level line/branch aggregates from kept methods (or existing lines)."""
    if cls.methods:
        lines: dict[int, int] = {}
        branches: list[BranchPoint] = []
        lbt: dict[int, tuple[int, int]] = {}
        for m in cls.methods.values():
            for ln, hits in m.lines.items():
                val = 1 if (single_hit and hits > 0) else hits
                lines[ln] = (
                    1
                    if (single_hit and (lines.get(ln, 0) + val) > 0)
                    else lines.get(ln, 0) + val
                )
            for bp in m.branches:
                branches.append(
                    BranchPoint(
                        line=bp.line,
                        offset=bp.offset,
                        path=bp.path,
                        hits=1 if (single_hit and bp.hits > 0) else bp.hits,
                        end_offset=bp.end_offset,
                        ordinal=bp.ordinal,
                        condition_number=bp.condition_number,
                    )
                )
            for ln, (c, t) in m.line_branch_totals.items():
                if ln in lbt:
                    ec, et = lbt[ln]
                    lbt[ln] = (min(max(ec, c), max(et, t)), max(et, t))
                else:
                    lbt[ln] = (c, t)
        return ClassCoverage(
            name=cls.name,
            filename=cls.filename,
            lines=lines,
            branches=branches,
            line_branch_totals=lbt,
            methods=cls.methods,
            complexity=cls.complexity,
        )

    lines_copy = {
        ln: (1 if (single_hit and h > 0) else h) for ln, h in cls.lines.items()
    }
    branches_copy = [
        BranchPoint(
            line=bp.line,
            offset=bp.offset,
            path=bp.path,
            hits=1 if (single_hit and bp.hits > 0) else bp.hits,
            end_offset=bp.end_offset,
            ordinal=bp.ordinal,
            condition_number=bp.condition_number,
        )
        for bp in cls.branches
    ]
    return ClassCoverage(
        name=cls.name,
        filename=cls.filename,
        lines=lines_copy,
        branches=branches_copy,
        line_branch_totals=dict(cls.line_branch_totals),
        methods={},
        complexity=cls.complexity,
    )


def apply_settings(
    report: CoverageReport,
    settings: CoverletSettings,
    *,
    repo_root: Path | None = None,
) -> CoverageReport:
    """Apply Coverlet `.runsettings` filters and thresholds to a `CoverageReport`."""
    excluded_attrs = frozenset(_normalize_attr(a) for a in settings.exclude_by_attribute)
    source_attr_cache: dict[str, tuple[set[str], set[str]]] = {}

    def _source_excluded_symbols(rel_path: str) -> tuple[set[str], set[str]]:
        if repo_root is None or not excluded_attrs:
            return set(), set()
        if rel_path not in source_attr_cache:
            candidate = repo_root / rel_path
            source_attr_cache[rel_path] = _extract_excluded_symbols_from_source(
                candidate, excluded_attrs
            )
        return source_attr_cache[rel_path]

    filtered_modules: dict[str, ModuleCoverage] = {}

    for mod_name, module in report.modules.items():
        # Module-wide exclude check (e.g. `[Moq]*` or `[*.Tests]*`).
        if any(
            parse_coverlet_filter(expr)[1] == "*"
            and matches_coverlet_filter(mod_name, "*", expr)
            for expr in settings.exclude
        ):
            continue
        # If Include filters exist and none can match this module at all, skip module.
        if settings.include and not any(
            _wildcard_to_regex(parse_coverlet_filter(expr)[0]).match(mod_name)
            for expr in settings.include
        ):
            continue

        new_files: dict[str, FileCoverage] = {}
        for fpath, fcov in module.files.items():
            if any(
                matches_file_glob(fpath, fcov.original_path, pat)
                for pat in settings.exclude_by_file
            ):
                continue

            excluded_source_types, excluded_source_methods = _source_excluded_symbols(fpath)

            if fcov.classes:
                kept_classes: dict[str, ClassCoverage] = {}
                for cls_name, cls in fcov.classes.items():
                    short_cls = cls_name.rsplit(".", 1)[-1].split("+", 1)[0].split("/", 1)[0]
                    if (
                        cls_name in excluded_source_types
                        or short_cls in excluded_source_types
                    ):
                        continue
                    if settings.include and not any(
                        matches_coverlet_filter(mod_name, cls_name, expr)
                        for expr in settings.include
                    ):
                        continue
                    if any(
                        matches_coverlet_filter(mod_name, cls_name, expr)
                        for expr in settings.exclude
                    ):
                        continue

                    kept_methods: dict[str, MethodCoverage] = {}
                    for m_key, meth in cls.methods.items():
                        if settings.skip_auto_props and meth.is_auto_property:
                            continue
                        if _method_short_name(meth.name) in excluded_source_methods:
                            continue
                        new_lines = {
                            ln: (1 if (settings.single_hit and h > 0) else h)
                            for ln, h in meth.lines.items()
                        }
                        new_branches = [
                            BranchPoint(
                                line=bp.line,
                                offset=bp.offset,
                                path=bp.path,
                                hits=1 if (settings.single_hit and bp.hits > 0) else bp.hits,
                                end_offset=bp.end_offset,
                                ordinal=bp.ordinal,
                                condition_number=bp.condition_number,
                            )
                            for bp in meth.branches
                        ]
                        kept_methods[m_key] = MethodCoverage(
                            name=meth.name,
                            signature=meth.signature,
                            lines=new_lines,
                            branches=new_branches,
                            line_branch_totals=dict(meth.line_branch_totals),
                            complexity=meth.complexity,
                            visited_override=meth.visited_override,
                            is_auto_property=meth.is_auto_property,
                        )

                    if cls.methods and not kept_methods:
                        continue

                    rebuilt_cls = _recompute_class_and_file_from_methods(
                        ClassCoverage(
                            name=cls.name,
                            filename=cls.filename,
                            lines=cls.lines,
                            branches=cls.branches,
                            line_branch_totals=cls.line_branch_totals,
                            methods=kept_methods,
                            complexity=cls.complexity,
                        ),
                        single_hit=settings.single_hit,
                    )
                    kept_classes[cls_name] = rebuilt_cls

                if not kept_classes:
                    continue

                f_lines: dict[int, int] = {}
                f_branches: list[BranchPoint] = []
                f_lbt: dict[int, tuple[int, int]] = {}
                f_methods: dict[str, MethodCoverage] = {}
                for cname, cobj in kept_classes.items():
                    for ln, hits in cobj.lines.items():
                        f_lines[ln] = (
                            1
                            if (settings.single_hit and (f_lines.get(ln, 0) + hits) > 0)
                            else f_lines.get(ln, 0) + hits
                        )
                    f_branches.extend(cobj.branches)
                    for ln, (c, t) in cobj.line_branch_totals.items():
                        if ln in f_lbt:
                            ec, et = f_lbt[ln]
                            f_lbt[ln] = (min(max(ec, c), max(et, t)), max(et, t))
                        else:
                            f_lbt[ln] = (c, t)
                    for mk, mv in cobj.methods.items():
                        f_methods[f"{cname}::{mk}"] = mv

                new_files[fpath] = FileCoverage(
                    path=fcov.path,
                    original_path=fcov.original_path,
                    lines=f_lines,
                    branches=f_branches,
                    line_branch_totals=f_lbt,
                    classes=kept_classes,
                    methods=f_methods,
                )
            else:
                # LCOV or file-only coverage without class wrappers.
                kept_methods_flat = {
                    mk: MethodCoverage(
                        name=mv.name,
                        signature=mv.signature,
                        lines={
                            ln: (1 if (settings.single_hit and h > 0) else h)
                            for ln, h in mv.lines.items()
                        },
                        branches=list(mv.branches),
                        line_branch_totals=dict(mv.line_branch_totals),
                        complexity=mv.complexity,
                        visited_override=mv.visited_override,
                        is_auto_property=mv.is_auto_property,
                    )
                    for mk, mv in fcov.methods.items()
                    if not (settings.skip_auto_props and mv.is_auto_property)
                }
                new_files[fpath] = FileCoverage(
                    path=fcov.path,
                    original_path=fcov.original_path,
                    lines={
                        ln: (1 if (settings.single_hit and h > 0) else h)
                        for ln, h in fcov.lines.items()
                    },
                    branches=[
                        BranchPoint(
                            line=bp.line,
                            offset=bp.offset,
                            path=bp.path,
                            hits=1 if (settings.single_hit and bp.hits > 0) else bp.hits,
                            end_offset=bp.end_offset,
                            ordinal=bp.ordinal,
                            condition_number=bp.condition_number,
                        )
                        for bp in fcov.branches
                    ],
                    line_branch_totals=dict(fcov.line_branch_totals),
                    classes={},
                    methods=kept_methods_flat,
                )

        if new_files:
            filtered_modules[mod_name] = ModuleCoverage(name=mod_name, files=new_files)

    result = CoverageReport(
        mode=report.mode,
        source_format=report.source_format,
        sources=report.sources,
        modules=filtered_modules,
        artifacts=report.artifacts,
        settings=settings,
        repository_analysis=report.repository_analysis,
        warnings=report.warnings,
        timestamp=report.timestamp,
        version=report.version,
    )
    if settings.threshold is not None or settings.threshold_by_type:
        result.threshold_result = evaluate_thresholds(result, settings)
    return result


def _metric_pct(summary: CoverageSummary, metric: ThresholdMetric) -> float:
    if metric == "line":
        return summary.line_pct
    if metric == "branch":
        return summary.branch_pct
    return summary.method_pct


def evaluate_thresholds(
    report: CoverageReport,
    settings: CoverletSettings,
) -> ThresholdResult:
    """Evaluate Coverlet threshold gates (`line|branch|method`, `minimum|total|average`)."""
    thresholds: dict[ThresholdMetric, float] = {}
    for metric in settings.threshold_types:
        if metric in settings.threshold_by_type:
            thresholds[metric] = settings.threshold_by_type[metric]
        elif settings.threshold is not None:
            thresholds[metric] = settings.threshold
    for metric_key, value in settings.threshold_by_type.items():
        if metric_key in ("line", "branch", "method"):
            thresholds[metric_key] = value  # type: ignore[index]

    if not thresholds:
        return ThresholdResult(passed=True, failures=())

    failures: list[ThresholdFailure] = []
    mod_summaries = report.module_summaries
    stat = settings.threshold_stat

    if stat == "total":
        total_summary = report.summary
        for metric, limit in thresholds.items():
            actual = _metric_pct(total_summary, metric)
            if actual < limit:
                failures.append(
                    ThresholdFailure(
                        module="Total",
                        metric=metric,
                        stat=stat,
                        actual_pct=actual,
                        threshold_pct=limit,
                    )
                )
    elif stat == "average":
        for metric, limit in thresholds.items():
            if not mod_summaries:
                actual = 0.0
            else:
                raw_avg = sum(
                    _metric_pct(ms, metric) for ms in mod_summaries.values()
                ) / len(mod_summaries)
                actual = math.floor(raw_avg * 100.0 + 1e-9) / 100.0
            if actual < limit:
                failures.append(
                    ThresholdFailure(
                        module="Average",
                        metric=metric,
                        stat=stat,
                        actual_pct=actual,
                        threshold_pct=limit,
                    )
                )
    else:  # "minimum" (Coverlet default: every module must pass)
        if not mod_summaries:
            for metric, limit in thresholds.items():
                if limit > 0.0:
                    failures.append(
                        ThresholdFailure(
                            module="Total",
                            metric=metric,
                            stat=stat,
                            actual_pct=0.0,
                            threshold_pct=limit,
                        )
                    )
        else:
            for mod_name, ms in mod_summaries.items():
                for metric, limit in thresholds.items():
                    actual = _metric_pct(ms, metric)
                    if actual < limit:
                        failures.append(
                            ThresholdFailure(
                                module=mod_name,
                                metric=metric,
                                stat=stat,
                                actual_pct=actual,
                                threshold_pct=limit,
                            )
                        )

    return ThresholdResult(passed=not failures, failures=tuple(failures))
