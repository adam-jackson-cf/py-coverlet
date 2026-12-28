"""Core immutable and mutable data models for py-coverlet."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Literal

CoverageMode = Literal["runtime", "static_reachability", "hybrid", "unmeasured"]
ThresholdMetric = Literal["line", "branch", "method"]
ThresholdStat = Literal["minimum", "total", "average"]
FileSurfaceKind = Literal[
    "executable",
    "migration",
    "generated",
    "interface_only",
    "enum_only",
    "delegate_only",
    "dto_only",
    "boilerplate",
    "test",
    "test_fixture",
    "benchmark",
    "sample_source",
    "sample_test",
    "non_dotnet",
]
ReachabilityKind = Literal["direct", "namespace", "project", "unreached"]


@dataclass(frozen=True)
class BranchPoint:
    """Single branch point matching Coverlet JSON / OpenCover / LCOV semantics."""

    line: int
    offset: int = 0
    path: int = 0
    hits: int = 0
    end_offset: int = 0
    ordinal: int = 0
    condition_number: int | None = None

    @property
    def covered(self) -> bool:
        return self.hits > 0

    def key(self) -> tuple[int, int, int, int | None]:
        return (self.line, self.offset, self.path, self.condition_number)


@dataclass
class CoverageSummary:
    """Exact Coverlet line, branch, and method coverage counters and rates."""

    lines_covered: int = 0
    lines_valid: int = 0
    branches_covered: int = 0
    branches_valid: int = 0
    methods_covered: int = 0
    methods_valid: int = 0

    @property
    def line_rate(self) -> float:
        return (self.lines_covered / self.lines_valid) if self.lines_valid > 0 else 1.0

    @property
    def branch_rate(self) -> float:
        return (
            (self.branches_covered / self.branches_valid)
            if self.branches_valid > 0
            else 1.0
        )

    @property
    def method_rate(self) -> float:
        return (
            (self.methods_covered / self.methods_valid)
            if self.methods_valid > 0
            else 1.0
        )

    @property
    def line_pct(self) -> float:
        if self.lines_valid == 0:
            return 100.0
        return math.floor((self.lines_covered / self.lines_valid) * 10000.0 + 1e-9) / 100.0

    @property
    def branch_pct(self) -> float:
        if self.branches_valid == 0:
            return 100.0
        return (
            math.floor((self.branches_covered / self.branches_valid) * 10000.0 + 1e-9)
            / 100.0
        )

    @property
    def method_pct(self) -> float:
        if self.methods_valid == 0:
            return 100.0
        return (
            math.floor((self.methods_covered / self.methods_valid) * 10000.0 + 1e-9)
            / 100.0
        )


def _branch_counts_from_points_or_totals(
    branches: list[BranchPoint],
    line_branch_totals: dict[int, tuple[int, int]],
) -> tuple[int, int]:
    """Compute (branches_covered, branches_valid) without double counting."""
    if branches:
        covered = sum(1 for bp in branches if bp.hits > 0)
        return covered, len(branches)
    if line_branch_totals:
        covered = sum(c for c, _ in line_branch_totals.values())
        total = sum(t for _, t in line_branch_totals.values())
        return covered, total
    return 0, 0


@dataclass
class MethodCoverage:
    """Coverage data for a single C# method."""

    name: str
    signature: str = ""
    lines: dict[int, int] = field(default_factory=dict)
    branches: list[BranchPoint] = field(default_factory=list)
    line_branch_totals: dict[int, tuple[int, int]] = field(default_factory=dict)
    complexity: int = 0
    visited_override: bool | None = None
    is_auto_property: bool = False

    @property
    def lines_valid(self) -> int:
        return len(self.lines)

    @property
    def lines_covered(self) -> int:
        return sum(1 for hits in self.lines.values() if hits > 0)

    @property
    def is_covered(self) -> bool:
        if self.lines:
            return any(hits > 0 for hits in self.lines.values())
        if self.visited_override is not None:
            return self.visited_override
        return False

    @property
    def is_valid_method(self) -> bool:
        # Coverlet only counts methods with at least one sequence point (line),
        # or explicitly reported visited_override (e.g. LCOV FN/FNDA without per-method lines).
        return bool(self.lines) or self.visited_override is not None

    @property
    def branch_counts(self) -> tuple[int, int]:
        return _branch_counts_from_points_or_totals(
            self.branches, self.line_branch_totals
        )

    @property
    def line_rate(self) -> float:
        return (self.lines_covered / self.lines_valid) if self.lines_valid > 0 else 1.0

    @property
    def branch_rate(self) -> float:
        cov, tot = self.branch_counts
        return (cov / tot) if tot > 0 else 1.0


@dataclass
class ClassCoverage:
    """Coverage data for a single C# class/type within a file."""

    name: str
    filename: str
    lines: dict[int, int] = field(default_factory=dict)
    branches: list[BranchPoint] = field(default_factory=list)
    line_branch_totals: dict[int, tuple[int, int]] = field(default_factory=dict)
    methods: dict[str, MethodCoverage] = field(default_factory=dict)
    complexity: int = 0

    def summary(self) -> CoverageSummary:
        lines_valid = len(self.lines)
        lines_covered = sum(1 for hits in self.lines.values() if hits > 0)
        br_cov, br_tot = _branch_counts_from_points_or_totals(
            self.branches, self.line_branch_totals
        )
        valid_methods = [m for m in self.methods.values() if m.is_valid_method]
        methods_valid = len(valid_methods)
        methods_covered = sum(1 for m in valid_methods if m.is_covered)
        return CoverageSummary(
            lines_covered=lines_covered,
            lines_valid=lines_valid,
            branches_covered=br_cov,
            branches_valid=br_tot,
            methods_covered=methods_covered,
            methods_valid=methods_valid,
        )


@dataclass
class FileCoverage:
    """Aggregated coverage data for a single source file inside a module."""

    path: str
    original_path: str = ""
    lines: dict[int, int] = field(default_factory=dict)
    branches: list[BranchPoint] = field(default_factory=list)
    line_branch_totals: dict[int, tuple[int, int]] = field(default_factory=dict)
    classes: dict[str, ClassCoverage] = field(default_factory=dict)
    methods: dict[str, MethodCoverage] = field(default_factory=dict)

    def summary(self) -> CoverageSummary:
        # When classes are present, Coverlet computes module/package totals across classes
        # (Wait: in Coverlet Cobertura/OpenCover/JSON, each class holds distinct methods/lines
        # except when multiple classes share a file; let's compute file summary from merged
        # lines/branches and class methods so file-level stats are exact!)
        lines_valid = len(self.lines)
        lines_covered = sum(1 for hits in self.lines.values() if hits > 0)
        br_cov, br_tot = _branch_counts_from_points_or_totals(
            self.branches, self.line_branch_totals
        )
        all_methods: list[MethodCoverage] = []
        if self.classes:
            for cls in self.classes.values():
                all_methods.extend(
                    m for m in cls.methods.values() if m.is_valid_method
                )
        else:
            all_methods.extend(
                m for m in self.methods.values() if m.is_valid_method
            )
        methods_valid = len(all_methods)
        methods_covered = sum(1 for m in all_methods if m.is_covered)
        return CoverageSummary(
            lines_covered=lines_covered,
            lines_valid=lines_valid,
            branches_covered=br_cov,
            branches_valid=br_tot,
            methods_covered=methods_covered,
            methods_valid=methods_valid,
        )


@dataclass
class ModuleCoverage:
    """Coverage data for a single .NET assembly / Cobertura package."""

    name: str
    files: dict[str, FileCoverage] = field(default_factory=dict)

    def summary(self) -> CoverageSummary:
        lines_covered = 0
        lines_valid = 0
        branches_covered = 0
        branches_valid = 0
        methods_covered = 0
        methods_valid = 0
        for file_cov in self.files.values():
            if file_cov.classes:
                # Coverlet aggregates module counters across classes/methods
                # (lines/branches per class match Cobertura & Coverlet summary table).
                # Note: if two classes share a file, Coverlet Cobertura sums per-class
                # lines/branches in its package header, which equals per-method sums
                # when methods don't overlap lines. Let's check against live Coverlet!
                for cls in file_cov.classes.values():
                    cs = cls.summary()
                    lines_covered += cs.lines_covered
                    lines_valid += cs.lines_valid
                    branches_covered += cs.branches_covered
                    branches_valid += cs.branches_valid
                    methods_covered += cs.methods_covered
                    methods_valid += cs.methods_valid
            else:
                fs = file_cov.summary()
                lines_covered += fs.lines_covered
                lines_valid += fs.lines_valid
                branches_covered += fs.branches_covered
                branches_valid += fs.branches_valid
                methods_covered += fs.methods_covered
                methods_valid += fs.methods_valid
        return CoverageSummary(
            lines_covered=lines_covered,
            lines_valid=lines_valid,
            branches_covered=branches_covered,
            branches_valid=branches_valid,
            methods_covered=methods_covered,
            methods_valid=methods_valid,
        )


DEFAULT_EXCLUDE_BY_ATTRIBUTE: tuple[str, ...] = (
    "ExcludeFromCodeCoverage",
    "GeneratedCode",
    "CompilerGenerated",
)


@dataclass(frozen=True)
class CoverletSettings:
    """Parsed `.runsettings` / Coverlet CLI filter & threshold configuration."""

    formats: tuple[str, ...] = ("cobertura",)
    exclude: tuple[str, ...] = ()
    include: tuple[str, ...] = ()
    exclude_by_file: tuple[str, ...] = ()
    exclude_by_attribute: tuple[str, ...] = DEFAULT_EXCLUDE_BY_ATTRIBUTE
    include_directory: tuple[str, ...] = ()
    does_not_return_attribute: tuple[str, ...] = ()
    skip_auto_props: bool = False
    single_hit: bool = False
    use_source_link: bool = False
    include_test_assembly: bool = False
    deterministic_report: bool = False
    threshold: float | None = None
    threshold_by_type: dict[str, float] = field(default_factory=dict)
    threshold_types: tuple[ThresholdMetric, ...] = ("line", "branch", "method")
    threshold_stat: ThresholdStat = "minimum"
    source_path: str | None = None


@dataclass(frozen=True)
class ThresholdFailure:
    """A single failed Coverlet threshold gate."""

    module: str
    metric: ThresholdMetric
    stat: ThresholdStat
    actual_pct: float
    threshold_pct: float


@dataclass(frozen=True)
class ThresholdResult:
    """Outcome of evaluating Coverlet threshold gates."""

    passed: bool
    failures: tuple[ThresholdFailure, ...] = ()


@dataclass(frozen=True)
class CSharpProjectInfo:
    """Metadata extracted from a `.csproj` (with inherited `Directory.Build.props`)."""

    path: str
    directory: str
    name: str
    assembly_name: str
    root_namespace: str
    root_namespace_overridden: bool
    target_frameworks: tuple[str, ...]
    implicit_usings: bool
    project_usings: tuple[str, ...]
    project_references: tuple[str, ...]
    package_references: tuple[str, ...]
    role: Literal["production", "test", "benchmark", "sample", "tool"]
    test_frameworks: tuple[str, ...] = ()


@dataclass(frozen=True)
class CSharpFileAnalysis:
    """Parsed C# source file structure and surface classification."""

    path: str
    project_path: str | None
    assembly_name: str | None
    root_namespace: str | None
    namespaces: tuple[str, ...]
    usings: tuple[str, ...]
    global_usings: tuple[str, ...]
    declared_types: tuple[str, ...]
    attributes: tuple[str, ...]
    surface_kind: FileSurfaceKind
    has_utf8_bom: bool
    is_partial_dotted: bool
    base_partial_stem: str | None
    non_blank_lines: int
    test_signals: tuple[str, ...] = ()
    referenced_identifiers: tuple[str, ...] = ()


@dataclass(frozen=True)
class TestLinkRecord:
    """A static reachability edge from a test file to a production C# file."""

    __test__ = False

    test_path: str
    production_path: str
    reachability: ReachabilityKind
    reason: str
    matched_symbols: tuple[str, ...] = ()


@dataclass(frozen=True)
class RepositoryAnalysis:
    """Repository-level .NET / C# project graph, file classification, and test links."""

    repo_root: str
    solutions: tuple[str, ...]
    projects: tuple[CSharpProjectInfo, ...]
    files: tuple[CSharpFileAnalysis, ...]
    links: tuple[TestLinkRecord, ...]
    polyglot_test_files: tuple[str, ...] = ()
    runsettings_files: tuple[str, ...] = ()
    bom_file_count: int = 0
    root_namespace_override_count: int = 0

    @property
    def executable_production_files(self) -> tuple[CSharpFileAnalysis, ...]:
        return tuple(f for f in self.files if f.surface_kind == "executable")

    @property
    def test_files(self) -> tuple[CSharpFileAnalysis, ...]:
        return tuple(f for f in self.files if f.surface_kind == "test")


@dataclass
class CoverageReport:
    """Top-level coverage report produced by parsers, merger, or repository analysis."""

    mode: CoverageMode
    source_format: str
    sources: tuple[str, ...] = ()
    modules: dict[str, ModuleCoverage] = field(default_factory=dict)
    artifacts: tuple[str, ...] = ()
    settings: CoverletSettings | None = None
    threshold_result: ThresholdResult | None = None
    repository_analysis: RepositoryAnalysis | None = None
    warnings: tuple[str, ...] = ()
    timestamp: int | None = None
    version: str = ""

    @property
    def summary(self) -> CoverageSummary:
        lines_covered = 0
        lines_valid = 0
        branches_covered = 0
        branches_valid = 0
        methods_covered = 0
        methods_valid = 0
        for mod in self.modules.values():
            ms = mod.summary()
            lines_covered += ms.lines_covered
            lines_valid += ms.lines_valid
            branches_covered += ms.branches_covered
            branches_valid += ms.branches_valid
            methods_covered += ms.methods_covered
            methods_valid += ms.methods_valid
        return CoverageSummary(
            lines_covered=lines_covered,
            lines_valid=lines_valid,
            branches_covered=branches_covered,
            branches_valid=branches_valid,
            methods_covered=methods_covered,
            methods_valid=methods_valid,
        )

    @property
    def module_summaries(self) -> dict[str, CoverageSummary]:
        return {name: mod.summary() for name, mod in sorted(self.modules.items())}

    @property
    def files(self) -> dict[str, FileCoverage]:
        """Repo-wide merged view of FileCoverage across all modules keyed by normalized path."""
        merged: dict[str, FileCoverage] = {}
        for mod in self.modules.values():
            for path, fcov in mod.files.items():
                if path not in merged:
                    merged[path] = FileCoverage(
                        path=fcov.path,
                        original_path=fcov.original_path,
                        lines=dict(fcov.lines),
                        branches=list(fcov.branches),
                        line_branch_totals=dict(fcov.line_branch_totals),
                        classes=dict(fcov.classes),
                        methods=dict(fcov.methods),
                    )
                else:
                    existing = merged[path]
                    for ln, hits in fcov.lines.items():
                        existing.lines[ln] = existing.lines.get(ln, 0) + hits
                    by_key = {bp.key(): bp for bp in existing.branches}
                    for bp in fcov.branches:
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
                    existing.branches = list(by_key.values())
                    for ln, (cov, tot) in fcov.line_branch_totals.items():
                        if ln in existing.line_branch_totals:
                            ec, et = existing.line_branch_totals[ln]
                            existing.line_branch_totals[ln] = (
                                min(max(ec, cov), max(et, tot)),
                                max(et, tot),
                            )
                        else:
                            existing.line_branch_totals[ln] = (cov, tot)
                    for cname, ccov in fcov.classes.items():
                        if cname not in existing.classes:
                            existing.classes[cname] = ccov
                    for mname, mcov in fcov.methods.items():
                        if mname not in existing.methods:
                            existing.methods[mname] = mcov
        return merged
