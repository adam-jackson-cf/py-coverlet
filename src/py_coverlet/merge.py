"""Multi-project coverage merging with unioned line and branch hits."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from py_coverlet.filters import apply_settings
from py_coverlet.models import (
    BranchPoint,
    ClassCoverage,
    CoverageReport,
    CoverletSettings,
    FileCoverage,
    MethodCoverage,
    ModuleCoverage,
)


def _merge_branch_lists(
    existing: list[BranchPoint], incoming: list[BranchPoint]
) -> list[BranchPoint]:
    by_key: dict[tuple[int, int, int, int | None], BranchPoint] = {}
    for bp in existing:
        k = bp.key()
        if k in by_key:
            prev = by_key[k]
            by_key[k] = BranchPoint(
                line=prev.line,
                offset=prev.offset,
                path=prev.path,
                hits=prev.hits + bp.hits,
                end_offset=prev.end_offset or bp.end_offset,
                ordinal=prev.ordinal or bp.ordinal,
                condition_number=prev.condition_number,
            )
        else:
            by_key[k] = bp
    for bp in incoming:
        k = bp.key()
        if k in by_key:
            prev = by_key[k]
            by_key[k] = BranchPoint(
                line=prev.line,
                offset=prev.offset,
                path=prev.path,
                hits=prev.hits + bp.hits,
                end_offset=prev.end_offset or bp.end_offset,
                ordinal=prev.ordinal or bp.ordinal,
                condition_number=prev.condition_number,
            )
        else:
            by_key[k] = bp
    return sorted(by_key.values(), key=lambda b: (b.line, b.offset, b.path, b.ordinal))


def _merge_lbt(
    dst: dict[int, tuple[int, int]], src: dict[int, tuple[int, int]]
) -> None:
    for ln, (cov, tot) in src.items():
        if ln in dst:
            ec, et = dst[ln]
            max_tot = max(et, tot)
            # Without per-path identity (Cobertura condition-coverage only), unioning
            # covered branches is bounded by max(ec, cov) <= max_tot; if both are partial
            # we conservatively take max(ec, cov) to avoid over-reporting uncovered overlap.
            dst[ln] = (min(max(ec, cov), max_tot), max_tot)
        else:
            dst[ln] = (cov, tot)


def _merge_method(dst: MethodCoverage, src: MethodCoverage) -> None:
    for ln, hits in src.lines.items():
        dst.lines[ln] = dst.lines.get(ln, 0) + hits
    dst.branches = _merge_branch_lists(dst.branches, src.branches)
    _merge_lbt(dst.line_branch_totals, src.line_branch_totals)
    dst.complexity = max(dst.complexity, src.complexity)
    if src.visited_override is not None:
        dst.visited_override = bool(dst.visited_override) or src.visited_override
    dst.is_auto_property = dst.is_auto_property and src.is_auto_property


def _clone_method(src: MethodCoverage) -> MethodCoverage:
    return MethodCoverage(
        name=src.name,
        signature=src.signature,
        lines=dict(src.lines),
        branches=list(src.branches),
        line_branch_totals=dict(src.line_branch_totals),
        complexity=src.complexity,
        visited_override=src.visited_override,
        is_auto_property=src.is_auto_property,
    )


def _clone_class(src: ClassCoverage) -> ClassCoverage:
    return ClassCoverage(
        name=src.name,
        filename=src.filename,
        lines=dict(src.lines),
        branches=list(src.branches),
        line_branch_totals=dict(src.line_branch_totals),
        methods={k: _clone_method(v) for k, v in src.methods.items()},
        complexity=src.complexity,
    )


def _merge_class(dst: ClassCoverage, src: ClassCoverage) -> None:
    for ln, hits in src.lines.items():
        dst.lines[ln] = dst.lines.get(ln, 0) + hits
    dst.branches = _merge_branch_lists(dst.branches, src.branches)
    _merge_lbt(dst.line_branch_totals, src.line_branch_totals)
    dst.complexity = max(dst.complexity, src.complexity)
    for m_key, m_val in src.methods.items():
        if m_key in dst.methods:
            _merge_method(dst.methods[m_key], m_val)
        else:
            dst.methods[m_key] = _clone_method(m_val)


def _clone_file(src: FileCoverage) -> FileCoverage:
    return FileCoverage(
        path=src.path,
        original_path=src.original_path,
        lines=dict(src.lines),
        branches=list(src.branches),
        line_branch_totals=dict(src.line_branch_totals),
        classes={k: _clone_class(v) for k, v in src.classes.items()},
        methods={k: _clone_method(v) for k, v in src.methods.items()},
    )


def _merge_file(dst: FileCoverage, src: FileCoverage) -> None:
    for ln, hits in src.lines.items():
        dst.lines[ln] = dst.lines.get(ln, 0) + hits
    dst.branches = _merge_branch_lists(dst.branches, src.branches)
    _merge_lbt(dst.line_branch_totals, src.line_branch_totals)
    for cls_name, cls_val in src.classes.items():
        if cls_name in dst.classes:
            _merge_class(dst.classes[cls_name], cls_val)
        else:
            dst.classes[cls_name] = _clone_class(cls_val)
    for m_key, m_val in src.methods.items():
        if m_key in dst.methods:
            _merge_method(dst.methods[m_key], m_val)
        else:
            dst.methods[m_key] = _clone_method(m_val)


def merge_reports(
    reports: Sequence[CoverageReport],
    *,
    settings: CoverletSettings | None = None,
    repo_root: Path | None = None,
) -> CoverageReport:
    """Merge multiple `CoverageReport`s into a single combined report.

    Unions hits per module, file, class, method, line, and branch point across all
    input reports, then optionally applies `CoverletSettings` filters and thresholds.
    """
    runtime_reports = [r for r in reports if r.mode in {"runtime", "hybrid"}]
    all_warnings: list[str] = []
    for rep in reports:
        for w in rep.warnings:
            if w not in all_warnings:
                all_warnings.append(w)
    if not runtime_reports:
        return CoverageReport(
            mode="unmeasured",
            source_format="unmeasured",
            settings=settings,
            warnings=tuple(all_warnings),
        )

    merged_modules: dict[str, ModuleCoverage] = {}
    all_sources: list[str] = []
    seen_sources: set[str] = set()
    all_artifacts: list[str] = []
    seen_artifacts: set[str] = set()
    latest_ts: int | None = None
    version = ""

    for rep in runtime_reports:
        for src in rep.sources:
            if src not in seen_sources:
                seen_sources.add(src)
                all_sources.append(src)
        for art in rep.artifacts:
            if art not in seen_artifacts:
                seen_artifacts.add(art)
                all_artifacts.append(art)
        if rep.timestamp is not None:
            latest_ts = max(latest_ts or 0, rep.timestamp)
        if rep.version and not version:
            version = rep.version

        for mod_name, mod in rep.modules.items():
            dst_mod = merged_modules.setdefault(mod_name, ModuleCoverage(name=mod_name))
            for fpath, fcov in mod.files.items():
                if fpath in dst_mod.files:
                    _merge_file(dst_mod.files[fpath], fcov)
                else:
                    dst_mod.files[fpath] = _clone_file(fcov)

    merged = CoverageReport(
        mode="runtime",
        source_format=(
            runtime_reports[0].source_format
            if len(runtime_reports) == 1
            else "merged"
        ),
        sources=tuple(all_sources),
        modules=merged_modules,
        artifacts=tuple(all_artifacts),
        warnings=tuple(all_warnings),
        timestamp=latest_ts,
        version=version,
    )

    if settings is not None:
        return apply_settings(merged, settings, repo_root=repo_root)
    return merged
