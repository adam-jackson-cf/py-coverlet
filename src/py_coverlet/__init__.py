"""Zero-dependency pure-Python 3.12+ port of Coverlet coverage analysis & .NET/C# project graph."""

from __future__ import annotations

from py_coverlet.analyzer import analyze_repository, compute_csharp_reachability
from py_coverlet.csharp import (
    DEFAULT_MAX_SOURCE_BYTES,
    parse_csharp_file,
    parse_csharp_source,
    strip_csharp_comments_and_strings,
)
from py_coverlet.discovery import discover_runsettings, discover_test_results
from py_coverlet.filters import (
    apply_settings,
    evaluate_thresholds,
    matches_coverlet_filter,
    matches_file_glob,
    parse_coverlet_filter,
)
from py_coverlet.merge import merge_reports
from py_coverlet.models import (
    DEFAULT_EXCLUDE_BY_ATTRIBUTE,
    BranchPoint,
    ClassCoverage,
    CoverageMode,
    CoverageReport,
    CoverageSummary,
    CoverletSettings,
    CSharpFileAnalysis,
    CSharpProjectInfo,
    FileCoverage,
    FileSurfaceKind,
    MethodCoverage,
    ModuleCoverage,
    ReachabilityKind,
    RepositoryAnalysis,
    TestLinkRecord,
    ThresholdFailure,
    ThresholdMetric,
    ThresholdResult,
    ThresholdStat,
)
from py_coverlet.parsers import (
    detect_coverage_format,
    parse_cobertura,
    parse_cobertura_xml,
    parse_coverage_file,
    parse_coverlet_json,
    parse_coverlet_json_text,
    parse_lcov,
    parse_lcov_text,
    parse_opencover,
    parse_opencover_xml,
    parse_runsettings,
    parse_runsettings_xml,
)
from py_coverlet.paths import normalize_coverage_path
from py_coverlet.project import (
    PropsAllowFilter,
    discover_dotnet_projects,
    parse_csproj,
    parse_solution_projects,
)
from py_coverlet.runner import DEFAULT_TEST_TIMEOUT_SECONDS, collect_coverage
from py_coverlet.serializers import (
    format_summary_table,
    to_cobertura_xml,
    to_enaible_json,
)
from py_coverlet.xml_safety import FileSizeLimitError, UnsafeXmlError

__version__ = "0.4.1"

__all__ = [
    "DEFAULT_EXCLUDE_BY_ATTRIBUTE",
    "DEFAULT_MAX_SOURCE_BYTES",
    "DEFAULT_TEST_TIMEOUT_SECONDS",
    "BranchPoint",
    "CSharpFileAnalysis",
    "CSharpProjectInfo",
    "ClassCoverage",
    "CoverageMode",
    "CoverageReport",
    "CoverageSummary",
    "CoverletSettings",
    "FileCoverage",
    "FileSizeLimitError",
    "FileSurfaceKind",
    "MethodCoverage",
    "ModuleCoverage",
    "PropsAllowFilter",
    "ReachabilityKind",
    "RepositoryAnalysis",
    "TestLinkRecord",
    "ThresholdFailure",
    "ThresholdMetric",
    "ThresholdResult",
    "ThresholdStat",
    "UnsafeXmlError",
    "__version__",
    "analyze_repository",
    "apply_settings",
    "collect_coverage",
    "compute_csharp_reachability",
    "detect_coverage_format",
    "discover_dotnet_projects",
    "discover_runsettings",
    "discover_test_results",
    "evaluate_thresholds",
    "format_summary_table",
    "matches_coverlet_filter",
    "matches_file_glob",
    "merge_reports",
    "normalize_coverage_path",
    "parse_cobertura",
    "parse_cobertura_xml",
    "parse_coverage_file",
    "parse_coverlet_filter",
    "parse_coverlet_json",
    "parse_coverlet_json_text",
    "parse_csharp_file",
    "parse_csharp_source",
    "parse_csproj",
    "parse_lcov",
    "parse_lcov_text",
    "parse_opencover",
    "parse_opencover_xml",
    "parse_runsettings",
    "parse_runsettings_xml",
    "parse_solution_projects",
    "strip_csharp_comments_and_strings",
    "to_cobertura_xml",
    "to_enaible_json",
]
