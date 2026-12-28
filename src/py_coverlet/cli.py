"""Zero-dependency CLI (`py-coverlet` / `python -m py_coverlet`)."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import cast

from py_coverlet import __version__
from py_coverlet.analyzer import analyze_repository
from py_coverlet.discovery import discover_test_results
from py_coverlet.filters import evaluate_thresholds
from py_coverlet.merge import merge_reports
from py_coverlet.models import (
    CoverageReport,
    CoverletSettings,
    ThresholdMetric,
    ThresholdStat,
)
from py_coverlet.parsers import parse_coverage_file, parse_runsettings
from py_coverlet.runner import DEFAULT_TEST_TIMEOUT_SECONDS
from py_coverlet.serializers import (
    format_summary_table,
    to_cobertura_xml,
    to_enaible_json,
)


def _expand_artifact_inputs(paths: Sequence[str]) -> list[Path]:
    resolved: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            resolved.extend(discover_test_results(p))
        elif p.is_file():
            resolved.append(p)
        else:
            raise FileNotFoundError(f"Coverage input path not found: {raw}")
    return resolved


def _render_report(report: CoverageReport, fmt: str) -> str:
    if fmt == "table":
        return format_summary_table(report) + "\n"
    if fmt == "cobertura":
        return to_cobertura_xml(report)
    if fmt in {"json", "enaible"}:
        return json.dumps(to_enaible_json(report), indent=2) + "\n"
    raise ValueError(f"Unsupported output format: {fmt}")


def _write_output(text: str, output_path: str | None) -> None:
    if output_path:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)


def _load_and_merge(
    paths: Sequence[str],
    *,
    runsettings: str | None,
    repo_root: str | None,
) -> CoverageReport:
    artifact_paths = _expand_artifact_inputs(paths)
    root_path = Path(repo_root).resolve() if repo_root else None
    settings = parse_runsettings(runsettings) if runsettings else None
    parsed = [parse_coverage_file(p, repo_root=root_path) for p in artifact_paths]
    return merge_reports(parsed, settings=settings, repo_root=root_path)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="py-coverlet",
        description="Zero-dependency pure-Python port of Coverlet coverage analysis and .NET/C# project graph resolution.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"py-coverlet {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # report
    p_report = subparsers.add_parser(
        "report",
        help="Parse one or more Coverlet artifacts (or a directory) and print a coverage report.",
    )
    p_report.add_argument("paths", nargs="+", help="Coverage files or repository directories.")
    p_report.add_argument(
        "--format",
        choices=("table", "json", "enaible", "cobertura"),
        default="table",
        help="Output format (default: table).",
    )
    p_report.add_argument("--runsettings", help="Optional .runsettings filter file.")
    p_report.add_argument("--repo-root", help="Optional repository root for path normalization.")
    p_report.add_argument("-o", "--output", help="Write output to file instead of stdout.")

    # merge
    p_merge = subparsers.add_parser(
        "merge",
        help="Merge multiple Coverlet artifacts into a single combined report.",
    )
    p_merge.add_argument("paths", nargs="+", help="Coverage files or directories to merge.")
    p_merge.add_argument(
        "--format",
        choices=("cobertura", "json", "enaible", "table"),
        default="cobertura",
        help="Merged output format (default: cobertura).",
    )
    p_merge.add_argument("--runsettings", help="Optional .runsettings filter file.")
    p_merge.add_argument("--repo-root", help="Optional repository root for path normalization.")
    p_merge.add_argument("-o", "--output", help="Write merged output to file instead of stdout.")

    # check
    p_check = subparsers.add_parser(
        "check",
        help="Evaluate Coverlet threshold gates (exits 0 on pass, 1 on threshold failure).",
    )
    p_check.add_argument("paths", nargs="+", help="Coverage files or directories.")
    p_check.add_argument("--runsettings", help="Optional .runsettings file.")
    p_check.add_argument(
        "--threshold",
        type=float,
        help="Override threshold percentage (0-100).",
    )
    p_check.add_argument(
        "--threshold-type",
        default=None,
        help="Comma-separated metrics: line,branch,method.",
    )
    p_check.add_argument(
        "--threshold-stat",
        choices=("minimum", "total", "average"),
        default=None,
        help="Threshold aggregation mode (default: minimum).",
    )
    p_check.add_argument("--repo-root", help="Optional repository root for path normalization.")
    p_check.add_argument(
        "--format",
        choices=("table", "json", "enaible"),
        default="table",
        help="Output format (default: table).",
    )

    # analyze
    p_analyze = subparsers.add_parser(
        "analyze",
        help="Analyze a .NET/C# repository (projects, namespaces, surfaces, and runtime Coverlet artifacts).",
    )
    p_analyze.add_argument("repo_root", help="Path to the .NET repository root.")
    p_analyze.add_argument(
        "--artifact",
        action="append",
        dest="artifacts",
        help="Explicit Coverlet coverage artifact(s) to ingest (default: auto-discover TestResults).",
    )
    p_analyze.add_argument("--runsettings", help="Optional .runsettings file.")
    p_analyze.add_argument(
        "--run-tests",
        action="store_true",
        help='Opt-in: run `dotnet test --collect:"XPlat Code Coverage"` into a temporary results directory.',
    )
    p_analyze.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TEST_TIMEOUT_SECONDS,
        help=f"Timeout in seconds for --run-tests (default: {int(DEFAULT_TEST_TIMEOUT_SECONDS)}).",
    )
    p_analyze.add_argument(
        "--format",
        choices=("table", "json", "enaible", "cobertura"),
        default="table",
        help="Output format (default: table).",
    )
    p_analyze.add_argument("-o", "--output", help="Write output to file instead of stdout.")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning process exit code."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "report":
            report = _load_and_merge(
                args.paths,
                runsettings=args.runsettings,
                repo_root=args.repo_root,
            )
            _write_output(_render_report(report, args.format), args.output)
            return 0

        if args.command == "merge":
            report = _load_and_merge(
                args.paths,
                runsettings=args.runsettings,
                repo_root=args.repo_root,
            )
            _write_output(_render_report(report, args.format), args.output)
            return 0

        if args.command == "check":
            report = _load_and_merge(
                args.paths,
                runsettings=args.runsettings,
                repo_root=args.repo_root,
            )
            settings = report.settings or CoverletSettings()
            if args.threshold is not None:
                settings = replace(settings, threshold=args.threshold)
            if args.threshold_type:
                valid = {"line", "branch", "method"}
                types = tuple(
                    cast(ThresholdMetric, t.strip().lower())
                    for t in args.threshold_type.split(",")
                    if t.strip().lower() in valid
                )
                if types:
                    settings = replace(settings, threshold_types=types)
            if args.threshold_stat:
                settings = replace(
                    settings,
                    threshold_stat=cast(ThresholdStat, args.threshold_stat),
                )

            threshold_res = evaluate_thresholds(report, settings)
            report.settings = settings
            report.threshold_result = threshold_res

            _write_output(_render_report(report, args.format), None)
            if not threshold_res.passed:
                for fail in threshold_res.failures:
                    sys.stderr.write(
                        f"Threshold failed [{fail.module}] {fail.metric} ({fail.stat}): "
                        f"{fail.actual_pct:.2f}% < {fail.threshold_pct:.2f}%\n"
                    )
                return 1
            return 0

        if args.command == "analyze":
            report = analyze_repository(
                args.repo_root,
                artifacts=args.artifacts,
                runsettings=args.runsettings,
                run_tests=args.run_tests,
                timeout_seconds=args.timeout,
            )
            _write_output(_render_report(report, args.format), args.output)
            return 0

    except (FileNotFoundError, ValueError) as exc:
        sys.stderr.write(f"py-coverlet error: {exc}\n")
        return 2

    return 0
