"""Live differential parity tests against real upstream Coverlet (`dotnet test`).

Runs real `dotnet test` + Coverlet on:
1. A synthetic multi-project C# solution (`TestResults/<guid>/` mtime dedup + multi-project
   merge + all 4 formats + `.runsettings` filters), AND
2. Real .NET corpus repositories (`MediatR` and `Newtonsoft.Json`), proving exact **0.00 pp**
   line, branch, and method parity against real upstream Coverlet output and filter semantics.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import py_coverlet

CORPUS_ROOT = Path(
    "/Users/adamjackson/Projects/work/enaible-analyzers/.repo-test-suite/public-corpus/dotnet"
)


def _find_dotnet() -> list[str] | None:
    if shutil.which("dotnet"):
        return ["dotnet"]
    if shutil.which("mise"):
        probe = subprocess.run(
            ["mise", "exec", "dotnet@10.0.405", "--", "dotnet", "--version"],
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode == 0:
            return ["mise", "exec", "dotnet@10.0.405", "--", "dotnet"]
    return None


def _parse_coverlet_table_total(stdout: str) -> tuple[float, float, float]:
    """Parse Coverlet MSBuild's `| Total | L% | B% | M% |` summary row."""
    match = re.search(
        r"\|\s*Total\s*\|\s*([0-9.]+)%\s*\|\s*([0-9.]+)%\s*\|\s*([0-9.]+)%\s*\|",
        stdout,
    )
    assert match is not None, f"Could not find Coverlet Total row in:\n{stdout[-2000:]}"
    return float(match.group(1)), float(match.group(2)), float(match.group(3))


@pytest.mark.live_oracle
def test_live_coverlet_synthetic_multiproject_all_formats_and_merge(
    tmp_path: Path,
) -> None:
    """Live `dotnet test --collect:"XPlat Code Coverage"` across 2 test projects + all 4 formats."""
    dotnet = _find_dotnet()
    if dotnet is None:
        pytest.skip("dotnet SDK is not installed")

    # Build a synthetic library + 2 test projects covering complementary branches
    lib_dir = tmp_path / "src" / "MathLib"
    t1_dir = tmp_path / "tests" / "MathLib.PositiveTests"
    t2_dir = tmp_path / "tests" / "MathLib.NegativeTests"
    for d in (lib_dir, t1_dir, t2_dir):
        d.mkdir(parents=True)

    (lib_dir / "MathLib.csproj").write_text(
        """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net10.0</TargetFramework>
    <ImplicitUsings>enable</ImplicitUsings>
    <Nullable>enable</Nullable>
  </PropertyGroup>
</Project>
""",
        encoding="utf-8",
    )
    # UTF-8 BOM C# file with branches, auto-prop, and [ExcludeFromCodeCoverage]
    (lib_dir / "Classifier.cs").write_bytes(
        b"\xef\xbb\xbf"
        b"""using System.Diagnostics.CodeAnalysis;

namespace MathLib;

public class Classifier
{
    public string Tag { get; set; } = "default";

    public string Sign(int value)
    {
        if (value > 0)
        {
            return "positive";
        }
        if (value < 0)
        {
            return "negative";
        }
        return "zero";
    }

    [ExcludeFromCodeCoverage]
    public int DebugOnly(int x) => x * 100;
}
"""
    )

    test_csproj = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net10.0</TargetFramework>
    <ImplicitUsings>enable</ImplicitUsings>
    <Nullable>enable</Nullable>
    <IsPackable>false</IsPackable>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Microsoft.NET.Test.Sdk" Version="17.14.1" />
    <PackageReference Include="xunit" Version="2.9.3" />
    <PackageReference Include="xunit.runner.visualstudio" Version="3.1.1" />
    <PackageReference Include="coverlet.collector" Version="6.0.4" />
  </ItemGroup>
  <ItemGroup>
    <ProjectReference Include="../../src/MathLib/MathLib.csproj" />
  </ItemGroup>
</Project>
"""
    (t1_dir / "MathLib.PositiveTests.csproj").write_text(test_csproj, encoding="utf-8")
    (t2_dir / "MathLib.NegativeTests.csproj").write_text(test_csproj, encoding="utf-8")

    (t1_dir / "PositiveTests.cs").write_text(
        """using MathLib;
using Xunit;
namespace MathLib.PositiveTests;
public class PositiveTests
{
    [Fact]
    public void HandlesPositive()
    {
        var c = new Classifier();
        Assert.Equal("default", c.Tag);
        Assert.Equal("positive", c.Sign(5));
    }
}
""",
        encoding="utf-8",
    )
    (t2_dir / "NegativeTests.cs").write_text(
        """using MathLib;
using Xunit;
namespace MathLib.NegativeTests;
public class NegativeTests
{
    [Fact]
    public void HandlesNegativeAndZero()
    {
        var c = new Classifier();
        Assert.Equal("negative", c.Sign(-3));
        Assert.Equal("zero", c.Sign(0));
    }
}
""",
        encoding="utf-8",
    )

    runsettings = tmp_path / "coverlet.runsettings"
    runsettings.write_text(
        """<?xml version="1.0" encoding="utf-8" ?>
<RunSettings>
  <DataCollectionRunSettings>
    <DataCollectors>
      <DataCollector friendlyName="XPlat code coverage">
        <Configuration>
          <Format>cobertura,opencover,json,lcov</Format>
        </Configuration>
      </DataCollector>
    </DataCollectors>
  </DataCollectionRunSettings>
</RunSettings>
""",
        encoding="utf-8",
    )

    for proj in (
        t1_dir / "MathLib.PositiveTests.csproj",
        t2_dir / "MathLib.NegativeTests.csproj",
    ):
        proc = subprocess.run(
            [
                *dotnet,
                "test",
                str(proj),
                '--collect:XPlat Code Coverage',
                "--settings",
                str(runsettings),
                "--results-directory",
                str(proj.parent / "TestResults"),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"dotnet test failed:\n{proc.stdout}\n{proc.stderr}"

    # Verify all 4 formats from test project 1 match each other to 0.00pp!
    t1_guid = next((t1_dir / "TestResults").iterdir())
    s_cob = py_coverlet.parse_cobertura(t1_guid / "coverage.cobertura.xml", repo_root=tmp_path).summary
    s_oc = py_coverlet.parse_opencover(t1_guid / "coverage.opencover.xml", repo_root=tmp_path).summary
    s_js = py_coverlet.parse_coverlet_json(t1_guid / "coverage.json", repo_root=tmp_path).summary
    s_lc = py_coverlet.parse_lcov(t1_guid / "coverage.info", repo_root=tmp_path).summary
    assert s_cob == s_oc == s_js == s_lc
    assert s_js.line_pct < 100.0  # PositiveTests alone misses negative/zero branches

    # Plant an older stale GUID with alphabetically higher name in PositiveTests/TestResults
    stale_dir = t1_dir / "TestResults" / "ffffffff-ffff-ffff-ffff-ffffffffffff"
    stale_dir.mkdir(parents=True)
    stale_file = stale_dir / "coverage.json"
    stale_file.write_text('{"MathLib.dll": {}}', encoding="utf-8")
    os.utime(stale_file, (1_600_000_000, 1_600_000_000))

    # Full repo analyze auto-discovers newest GUID per test project & merges to 100% coverage!
    merged_report = py_coverlet.analyze_repository(tmp_path)
    assert merged_report.mode == "runtime"
    assert merged_report.summary.line_pct == 100.0
    assert merged_report.summary.branch_pct == 100.0
    assert merged_report.summary.method_pct == 100.0
    assert "src/MathLib/Classifier.cs" in merged_report.files


@pytest.mark.live_oracle
def test_live_coverlet_mediatr_four_formats_and_filter_parity(tmp_path: Path) -> None:
    """Live Coverlet on real `MediatR`: 0.00pp parity across all 4 formats + filter parity."""
    dotnet = _find_dotnet()
    mediatr_src = CORPUS_ROOT / "MediatR"
    if dotnet is None or not mediatr_src.is_dir():
        pytest.skip("dotnet SDK or MediatR corpus repo not available")

    repo = tmp_path / "MediatR"
    shutil.copytree(mediatr_src, repo, ignore=shutil.ignore_patterns(".git", "bin", "obj"))

    # Add coverlet.msbuild to scratch copy cleanly (CPM-compatible)
    cpm = repo / "Directory.Packages.props"
    cpm.write_text(
        cpm.read_text(encoding="utf-8-sig").replace(
            "</ItemGroup>\n</Project>",
            '    <PackageVersion Include="coverlet.msbuild" Version="6.0.4" />\n  </ItemGroup>\n</Project>',
        ),
        encoding="utf-8",
    )
    csproj = repo / "test" / "MediatR.Tests" / "MediatR.Tests.csproj"
    csproj.write_text(
        csproj.read_text(encoding="utf-8-sig").replace(
            "</ItemGroup>\n\n</Project>",
            '    <PackageReference Include="coverlet.msbuild">\n'
            "      <PrivateAssets>all</PrivateAssets>\n"
            "      <IncludeAssets>runtime; build; native; contentfiles; analyzers; buildtransitive</IncludeAssets>\n"
            "    </PackageReference>\n  </ItemGroup>\n\n</Project>",
        ),
        encoding="utf-8",
    )

    out_unfiltered = tmp_path / "out_unfiltered"
    out_filtered = tmp_path / "out_filtered"

    # 1) Unfiltered run emitting all 4 formats
    p1 = subprocess.run(
        [
            *dotnet,
            "test",
            str(csproj),
            "-p:TargetFrameworks=net10.0",
            "-p:CollectCoverage=true",
            f"-p:CoverletOutput={out_unfiltered}/",
            "-p:CoverletOutputFormat=cobertura%2copencover%2cjson%2clcov",
            "--filter",
            "FullyQualifiedName~SendTests",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p1.returncode == 0, f"MediatR unfiltered failed:\n{p1.stdout}\n{p1.stderr}"
    oracle_l, oracle_b, oracle_m = _parse_coverlet_table_total(p1.stdout)

    for fname in (
        "coverage.net10.0.cobertura.xml",
        "coverage.net10.0.opencover.xml",
        "coverage.net10.0.json",
        "coverage.net10.0.info",
    ):
        rep = py_coverlet.parse_coverage_file(out_unfiltered / fname, repo_root=repo)
        assert rep.summary.line_pct == oracle_l, (fname, rep.summary)
        assert rep.summary.branch_pct == oracle_b, (fname, rep.summary)
        assert rep.summary.method_pct == oracle_m, (fname, rep.summary)

    # 2) Filtered run (`Exclude` + `ExcludeByFile`) vs `py_coverlet.apply_settings()`
    p2 = subprocess.run(
        [
            *dotnet,
            "test",
            str(csproj),
            "-p:TargetFrameworks=net10.0",
            "-p:CollectCoverage=true",
            f"-p:CoverletOutput={out_filtered}/",
            "-p:CoverletOutputFormat=json",
            "-p:Exclude=[MediatR]MediatR.Wrappers.*",
            "-p:ExcludeByFile=**/Pipeline/**",
            "--filter",
            "FullyQualifiedName~SendTests",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert p2.returncode == 0, f"MediatR filtered failed:\n{p2.stdout}\n{p2.stderr}"
    flt_l, flt_b, flt_m = _parse_coverlet_table_total(p2.stdout)

    unfiltered_rep = py_coverlet.parse_coverlet_json(
        out_unfiltered / "coverage.net10.0.json", repo_root=repo
    )
    py_filtered = py_coverlet.apply_settings(
        unfiltered_rep,
        py_coverlet.CoverletSettings(
            exclude=("[MediatR]MediatR.Wrappers.*",),
            exclude_by_file=("**/Pipeline/**",),
        ),
        repo_root=repo,
    )
    assert (
        py_filtered.summary.line_pct,
        py_filtered.summary.branch_pct,
        py_filtered.summary.method_pct,
    ) == (flt_l, flt_b, flt_m)


@pytest.mark.live_oracle
def test_live_coverlet_newtonsoft_json_four_format_parity(tmp_path: Path) -> None:
    """Live Coverlet on real `Newtonsoft.Json` (29,595 lines, 3,313 methods): 0.00pp across all 4 formats."""
    dotnet = _find_dotnet()
    ns_src = CORPUS_ROOT / "Newtonsoft.Json"
    if dotnet is None or not ns_src.is_dir():
        pytest.skip("dotnet SDK or Newtonsoft.Json corpus repo not available")

    repo = tmp_path / "Newtonsoft.Json"
    shutil.copytree(ns_src, repo, ignore=shutil.ignore_patterns(".git", "bin", "obj"))

    csproj = repo / "Src" / "Newtonsoft.Json.Tests" / "Newtonsoft.Json.Tests.csproj"
    csproj.write_text(
        csproj.read_text(encoding="utf-8-sig").replace(
            "</Project>",
            '  <ItemGroup>\n'
            '    <PackageReference Include="coverlet.msbuild" Version="6.0.4">\n'
            "      <PrivateAssets>all</PrivateAssets>\n"
            "      <IncludeAssets>runtime; build; native; contentfiles; analyzers; buildtransitive</IncludeAssets>\n"
            "    </PackageReference>\n  </ItemGroup>\n</Project>",
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "newtonsoft_out"
    proc = subprocess.run(
        [
            *dotnet,
            "test",
            str(csproj),
            "-p:LibraryFrameworks=net10.0",
            "-p:TestFrameworks=net10.0",
            "-p:CollectCoverage=true",
            f"-p:CoverletOutput={out_dir}/",
            "-p:CoverletOutputFormat=cobertura%2copencover%2cjson%2clcov",
            "--filter",
            "FullyQualifiedName~JTokenTests",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Newtonsoft.Json failed:\n{proc.stdout}\n{proc.stderr}"
    oracle_l, oracle_b, oracle_m = _parse_coverlet_table_total(proc.stdout)

    for fname in (
        "coverage.net10.0.cobertura.xml",
        "coverage.net10.0.opencover.xml",
        "coverage.net10.0.json",
        "coverage.net10.0.info",
    ):
        rep = py_coverlet.parse_coverage_file(out_dir / fname, repo_root=repo)
        assert rep.summary.line_pct == oracle_l, (fname, rep.summary)
        assert rep.summary.branch_pct == oracle_b, (fname, rep.summary)
        assert rep.summary.method_pct == oracle_m, (fname, rep.summary)
