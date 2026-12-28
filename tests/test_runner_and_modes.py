"""Conceptual tests for CoverageMode alignment and opt-in `collect_coverage` / `run_tests` hook."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import get_args
from unittest.mock import patch

import pytest

from py_coverlet import (
    CoverageMode,
    CoverageReport,
    analyze_repository,
    collect_coverage,
    format_summary_table,
    merge_reports,
    parse_cobertura,
    to_enaible_json,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _make_minimal_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "src" / "Demo").mkdir(parents=True)
    (repo / "src" / "Demo" / "Demo.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup></Project>',
        encoding="utf-8",
    )
    (repo / "src" / "Demo" / "Worker.cs").write_text(
        "namespace Demo;\npublic class Worker { public int Run() => 42; }\n",
        encoding="utf-8",
    )
    return repo


# ---------------------------------------------------------------------------
# 1. CoverageMode uniform vocabulary & epistemic separation invariants
# ---------------------------------------------------------------------------


def test_coverage_mode_vocabulary_and_epistemic_separation() -> None:
    """`CoverageMode` includes runtime, static_reachability, hybrid, and unmeasured."""
    assert set(get_args(CoverageMode)) == {
        "runtime",
        "static_reachability",
        "hybrid",
        "unmeasured",
    }

    parsed = parse_cobertura(FIXTURES / "coverage.cobertura.xml")

    # runtime & hybrid expose real runtime metrics + warnings
    hybrid = CoverageReport(
        mode="hybrid",
        source_format="cobertura",
        modules=parsed.modules,
        warnings=("sample_warning",),
    )
    hybrid_json = to_enaible_json(hybrid)
    assert hybrid_json["mode"] == "hybrid"
    assert hybrid_json["summary"]["line_pct"] == 72.72
    assert hybrid_json["warnings"] == ["sample_warning"]
    assert "Total" in format_summary_table(hybrid)

    # static_reachability & unmeasured NEVER emit fabricated percentages
    for non_runtime_mode in ("static_reachability", "unmeasured"):
        rep = CoverageReport(
            mode=non_runtime_mode,
            source_format="unmeasured",
            modules=parsed.modules,  # even if modules populated, non-runtime mode suppresses %
            warnings=("no_runtime_data",),
        )
        ej = to_enaible_json(rep)
        assert ej["mode"] == non_runtime_mode
        assert ej["summary"]["line_pct"] is None
        assert ej["summary"]["branch_pct"] is None
        assert ej["summary"]["method_pct"] is None
        assert ej["modules"] == []
        assert ej["warnings"] == ["no_runtime_data"]
        table = format_summary_table(rep)
        assert f"Mode: {non_runtime_mode}" in table
        assert "Warning: no_runtime_data" in table

    # merge_reports preserves warnings and merges hybrid + runtime
    merged_rt = merge_reports([hybrid])
    assert merged_rt.mode == "runtime"
    assert merged_rt.summary.line_pct == 72.72
    assert merged_rt.warnings == ("sample_warning",)

    merged_static = merge_reports(
        [CoverageReport(mode="static_reachability", source_format="static", warnings=("w1",))]
    )
    assert merged_static.mode == "unmeasured"
    assert merged_static.warnings == ("w1",)


# ---------------------------------------------------------------------------
# 2. Opt-in runtime runner hook (`collect_coverage` & `run_tests=True`)
# ---------------------------------------------------------------------------


def test_analyze_repository_is_strictly_opt_in_by_default(tmp_path: Path) -> None:
    """`run_tests=False` (default) must NEVER invoke `dotnet test`."""
    repo = _make_minimal_repo(tmp_path)
    with patch("py_coverlet.runner.subprocess.run") as mock_run:
        report = analyze_repository(repo)
    mock_run.assert_not_called()
    assert report.mode == "unmeasured"
    assert report.warnings == ()


def test_collect_coverage_fails_closed_when_dotnet_missing(tmp_path: Path) -> None:
    """Missing `dotnet` fails closed with structured warning and never fabricates `%`."""
    repo = _make_minimal_repo(tmp_path)
    with patch("py_coverlet.runner.shutil.which", return_value=None):
        report = analyze_repository(repo, run_tests=True)

    assert report.mode == "unmeasured"
    assert report.repository_analysis is not None
    assert any(w.startswith("dotnet_not_found:") for w in report.warnings)
    ej = to_enaible_json(report)
    assert ej["summary"]["line_pct"] is None
    assert ej["warnings"] == list(report.warnings)


def test_collect_coverage_fails_closed_on_timeout_and_invalid_timeout(
    tmp_path: Path,
) -> None:
    """Timeout or invalid timeout fails closed with structured warning."""
    repo = _make_minimal_repo(tmp_path)

    bad_timeout = collect_coverage(repo, timeout_seconds=0)
    assert bad_timeout.mode == "unmeasured"
    assert any(w.startswith("dotnet_test_invalid_timeout:") for w in bad_timeout.warnings)

    nan_timeout = collect_coverage(repo, timeout_seconds=float("nan"))
    assert nan_timeout.mode == "unmeasured"
    assert any(w.startswith("dotnet_test_invalid_timeout:") for w in nan_timeout.warnings)

    with (
        patch("py_coverlet.runner._resolve_dotnet_executable", return_value="/usr/bin/dotnet"),
        patch(
            "py_coverlet.runner.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["dotnet", "test"], timeout=5),
        ),
    ):
        timed_out = analyze_repository(repo, run_tests=True, timeout_seconds=5)

    assert timed_out.mode == "unmeasured"
    assert any(w.startswith("dotnet_test_timeout:") for w in timed_out.warnings)
    assert to_enaible_json(timed_out)["summary"]["line_pct"] is None


def test_collect_coverage_fails_closed_on_nonzero_exit_and_missing_artifacts(
    tmp_path: Path,
) -> None:
    """Non-zero exit code or empty results fails closed with structured warnings."""
    repo = _make_minimal_repo(tmp_path)

    with (
        patch("py_coverlet.runner._resolve_dotnet_executable", return_value="/usr/bin/dotnet"),
        patch(
            "py_coverlet.runner.subprocess.run",
            return_value=subprocess.CompletedProcess(
                args=["dotnet", "test"], returncode=1, stdout="", stderr="Build FAILED.\n"
            ),
        ),
    ):
        failed = collect_coverage(repo)
    assert failed.mode == "unmeasured"
    assert any("dotnet_test_failed:" in w and "Build FAILED." in w for w in failed.warnings)

    with (
        patch("py_coverlet.runner._resolve_dotnet_executable", return_value="/usr/bin/dotnet"),
        patch(
            "py_coverlet.runner.subprocess.run",
            return_value=subprocess.CompletedProcess(
                args=["dotnet", "test"], returncode=0, stdout="Passed!", stderr=""
            ),
        ),
    ):
        no_art = collect_coverage(repo)
    assert no_art.mode == "unmeasured"
    assert any(w.startswith("dotnet_test_no_artifacts:") for w in no_art.warnings)


def test_collect_coverage_uses_temp_results_dir_without_polluting_repo(
    tmp_path: Path,
) -> None:
    """Successful collection writes only to a temp `--results-directory` and parses runtime coverage."""
    repo = _make_minimal_repo(tmp_path)
    fixture_xml = (FIXTURES / "coverage.cobertura.xml").read_text(encoding="utf-8")
    captured_results_dir: Path | None = None

    def _fake_dotnet(
        cmd: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        nonlocal captured_results_dir
        assert "--collect:XPlat Code Coverage" in cmd
        idx = cmd.index("--results-directory")
        rdir = Path(cmd[idx + 1])
        captured_results_dir = rdir
        # Must NEVER point inside the target repo!
        assert not rdir.resolve().is_relative_to(repo.resolve())
        guid_dir = rdir / "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        guid_dir.mkdir(parents=True, exist_ok=True)
        (guid_dir / "coverage.cobertura.xml").write_text(fixture_xml, encoding="utf-8")
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="Passed!", stderr="")

    with (
        patch("py_coverlet.runner._resolve_dotnet_executable", return_value="/usr/bin/dotnet"),
        patch("py_coverlet.runner.subprocess.run", side_effect=_fake_dotnet),
    ):
        report = analyze_repository(repo, run_tests=True, timeout_seconds=30)

    assert report.mode == "runtime"
    assert report.warnings == ()
    assert report.summary.line_pct == 72.72
    assert report.summary.branch_pct == 75.0
    assert report.summary.method_pct == 66.66
    assert report.artifacts == ("<dotnet test>/coverage.cobertura.xml",)
    assert report.repository_analysis is not None
    # Temp results directory cleaned up and target repo has zero TestResults pollution!
    assert captured_results_dir is not None
    assert not captured_results_dir.exists()
    assert not (repo / "TestResults").exists()


@pytest.mark.live_oracle
def test_live_analyze_repository_run_tests_opt_in(tmp_path: Path) -> None:
    """Live end-to-end test of `analyze_repository(..., run_tests=True)` with real `dotnet`."""
    dotnet_bin = shutil.which("dotnet")
    if dotnet_bin is None and shutil.which("mise"):
        probe = subprocess.run(
            ["mise", "which", "dotnet"],
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode == 0 and probe.stdout.strip():
            dotnet_bin = probe.stdout.strip()
    if not dotnet_bin:
        pytest.skip("dotnet SDK is not installed")

    repo = tmp_path / "live_repo"
    (repo / "Lib").mkdir(parents=True)
    (repo / "Tests").mkdir(parents=True)
    (repo / "Lib" / "Lib.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings></PropertyGroup></Project>',
        encoding="utf-8",
    )
    (repo / "Lib" / "Adder.cs").write_text(
        "namespace Lib;\npublic class Adder { public int Add(int a, int b) { if (a < 0) return b; return a + b; } }\n",
        encoding="utf-8",
    )
    (repo / "Tests" / "Tests.csproj").write_text(
        """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net10.0</TargetFramework>
    <ImplicitUsings>enable</ImplicitUsings>
    <IsPackable>false</IsPackable>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Microsoft.NET.Test.Sdk" Version="17.14.1" />
    <PackageReference Include="xunit" Version="2.9.3" />
    <PackageReference Include="xunit.runner.visualstudio" Version="3.1.1" />
    <PackageReference Include="coverlet.collector" Version="6.0.4" />
  </ItemGroup>
  <ItemGroup>
    <ProjectReference Include="../Lib/Lib.csproj" />
  </ItemGroup>
</Project>
""",
        encoding="utf-8",
    )
    (repo / "Tests" / "AdderTests.cs").write_text(
        "using Lib;\nusing Xunit;\nnamespace Lib.Tests;\npublic class AdderTests { [Fact] public void Adds() { Assert.Equal(5, new Adder().Add(2, 3)); } }\n",
        encoding="utf-8",
    )
    (repo / "Live.slnx").write_text(
        '<Solution><Project Path="Lib/Lib.csproj" /><Project Path="Tests/Tests.csproj" /></Solution>',
        encoding="utf-8",
    )

    report = analyze_repository(
        repo,
        run_tests=True,
        timeout_seconds=120,
        dotnet_executable=dotnet_bin,
    )
    assert report.mode == "runtime", report.warnings
    assert report.warnings == ()
    assert "Lib/Adder.cs" in report.files
    assert report.summary.lines_covered > 0
    assert not (repo / "TestResults").exists()
    assert not (repo / "Tests" / "TestResults").exists()
