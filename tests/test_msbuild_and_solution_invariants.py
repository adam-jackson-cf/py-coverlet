"""Conceptual and property-style invariant tests for v0.3.0 MSBuild, solution, and C# parity."""

from __future__ import annotations

from pathlib import Path

import pytest

from py_coverlet import (
    CSharpProjectInfo,
    compute_csharp_reachability,
    discover_dotnet_projects,
    parse_csharp_source,
    parse_csproj,
    parse_solution_projects,
)


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# 1. MSBuild TFM override vs explicit $(TargetFrameworks) append invariants
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("root_prop_xml", "nested_prop_xml", "csproj_xml", "expected_tfms"),
    [
        # Child single <TargetFramework> overrides parent <TargetFramework>
        (
            "<TargetFramework>net8.0</TargetFramework>",
            None,
            "<TargetFramework>net10.0</TargetFramework>",
            ("net10.0",),
        ),
        # Child <TargetFrameworks> overrides parent <TargetFrameworks>
        (
            "<TargetFrameworks>net8.0;net9.0</TargetFrameworks>",
            None,
            "<TargetFrameworks>net10.0;net11.0</TargetFrameworks>",
            ("net10.0", "net11.0"),
        ),
        # Nested Directory.Build.props overrides root, and child inherits nested when omitting TFM
        (
            "<TargetFramework>net8.0</TargetFramework>",
            "<TargetFramework>net9.0</TargetFramework>",
            "",
            ("net9.0",),
        ),
        # Child overrides both root and nested Directory.Build.props
        (
            "<TargetFramework>net8.0</TargetFramework>",
            "<TargetFramework>net9.0</TargetFramework>",
            "<TargetFramework>net10.0</TargetFramework>",
            ("net10.0",),
        ),
        # Explicit $(TargetFrameworks) self-reference APPENDS onto inherited TFM
        (
            "<TargetFrameworks>net8.0;net9.0</TargetFrameworks>",
            None,
            "<TargetFrameworks>$(TargetFrameworks);net10.0</TargetFrameworks>",
            ("net8.0", "net9.0", "net10.0"),
        ),
        # Explicit $(TargetFramework) self-reference APPENDS onto inherited TFM
        (
            "<TargetFramework>net8.0</TargetFramework>",
            None,
            "<TargetFrameworks>$(TargetFramework);net472</TargetFrameworks>",
            ("net8.0", "net472"),
        ),
        # Child overrides parent first, then appends conditionally with $(TargetFrameworks) (AutoMapper/MediatR pattern)
        (
            "<TargetFramework>net8.0</TargetFramework>",
            None,
            "<TargetFrameworks>netstandard2.0;net10.0</TargetFrameworks>"
            '</PropertyGroup><PropertyGroup Condition="\'$(IsWindows)\'==\'true\'">'
            "<TargetFrameworks>$(TargetFrameworks);net471</TargetFrameworks>",
            ("netstandard2.0", "net10.0", "net471"),
        ),
        # Unresolvable macro-only override does not wipe literal TFMs (Newtonsoft.Json pattern)
        (
            "<TargetFramework>net8.0</TargetFramework>",
            None,
            '<TargetFrameworks Condition="\'$(LibTF)\'==\'\'">net10.0;net8.0</TargetFrameworks>'
            '<TargetFrameworks Condition="\'$(LibTF)\'!=\'\'">$(LibTF)</TargetFrameworks>',
            ("net10.0", "net8.0"),
        ),
    ],
)
def test_msbuild_tfm_override_and_append_invariants(
    tmp_path: Path,
    root_prop_xml: str,
    nested_prop_xml: str | None,
    csproj_xml: str,
    expected_tfms: tuple[str, ...],
) -> None:
    """Child TFM overrides inherited Directory.Build.props unless $(TargetFramework[s]) is referenced."""
    _write(
        tmp_path / "Directory.Build.props",
        f"<Project><PropertyGroup>{root_prop_xml}</PropertyGroup></Project>",
    )
    if nested_prop_xml is not None:
        _write(
            tmp_path / "src" / "Directory.Build.props",
            f"<Project><PropertyGroup>{nested_prop_xml}</PropertyGroup></Project>",
        )
    csproj = _write(
        tmp_path / "src" / "App" / "App.csproj",
        f'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup>{csproj_xml}</PropertyGroup></Project>',
    )
    info = parse_csproj(csproj, tmp_path)
    assert info.target_frameworks == expected_tfms


# ---------------------------------------------------------------------------
# 2. Optional load_props & allowed_props_files hooks on parse_csproj
# ---------------------------------------------------------------------------


def test_parse_csproj_load_props_and_allowed_props_files_hooks(tmp_path: Path) -> None:
    """Callers can disable props loading or filter allowed Directory.Build.props via callback/set."""
    root_props = _write(
        tmp_path / "Directory.Build.props",
        """<Project>
  <PropertyGroup>
    <TargetFramework>net8.0</TargetFramework>
    <RootNamespace>RootNs</RootNamespace>
    <ImplicitUsings>enable</ImplicitUsings>
  </PropertyGroup>
  <ItemGroup>
    <Using Include="Root.Global" />
  </ItemGroup>
</Project>
""",
    )
    nested_props = _write(
        tmp_path / "src" / "Directory.Build.props",
        """<Project>
  <PropertyGroup>
    <TargetFramework>net9.0</TargetFramework>
    <RootNamespace>NestedNs</RootNamespace>
  </PropertyGroup>
  <ItemGroup>
    <Using Include="Nested.Global" />
  </ItemGroup>
</Project>
""",
    )
    csproj = _write(
        tmp_path / "src" / "App" / "App.csproj",
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup></PropertyGroup></Project>',
    )

    # Default: inherits root -> nested
    default_info = parse_csproj(csproj, tmp_path)
    assert default_info.target_frameworks == ("net9.0",)
    assert default_info.root_namespace == "NestedNs"
    assert default_info.implicit_usings is True
    assert default_info.project_usings == ("Root.Global", "Nested.Global")

    # load_props=False: ignores all Directory.Build.props
    no_props = parse_csproj(csproj, tmp_path, load_props=False)
    assert no_props.target_frameworks == ()
    assert no_props.root_namespace == "App"
    assert no_props.implicit_usings is False
    assert no_props.project_usings == ()

    # allowed_props_files as callback: allow only root props
    seen_paths: list[Path] = []

    def _only_root(p: Path) -> bool:
        seen_paths.append(p)
        return p.resolve() == root_props.resolve()

    cb_info = parse_csproj(csproj, tmp_path, allowed_props_files=_only_root)
    assert cb_info.target_frameworks == ("net8.0",)
    assert cb_info.root_namespace == "RootNs"
    assert cb_info.project_usings == ("Root.Global",)
    assert {p.resolve() for p in seen_paths} == {root_props.resolve(), nested_props.resolve()}

    # allowed_props_files as collection (repo-relative string or Path)
    set_info = parse_csproj(csproj, tmp_path, allowed_props_files={"src/Directory.Build.props"})
    assert set_info.target_frameworks == ("net9.0",)
    assert set_info.root_namespace == "NestedNs"
    assert set_info.implicit_usings is False
    assert set_info.project_usings == ("Nested.Global",)

    # discover_dotnet_projects forwards load_props / allowed_props_files cleanly
    _, discovered = discover_dotnet_projects(tmp_path, load_props=False)
    assert len(discovered) == 1
    assert discovered[0].target_frameworks == ()


# ---------------------------------------------------------------------------
# 3. Solution parsing: .csproj/.fsproj/.vbproj + .slnx/.sln build-skip rules
# ---------------------------------------------------------------------------


def test_parse_slnx_includes_fsproj_vbproj_and_honors_build_false_directives(
    tmp_path: Path,
) -> None:
    """`.slnx` includes `.csproj`/`.fsproj`/`.vbproj` and honors `<Build Project="false"/>`."""
    for rel in (
        "src/CSharpApp/CSharpApp.csproj",
        "src/FSharpLib/FSharpLib.fsproj",
        "src/VbLib/VbLib.vbproj",
        "src/SkippedAll/SkippedAll.csproj",
        "src/SkippedAnyCpu/SkippedAnyCpu.csproj",
        "src/AnyCpuOnlyBench/AnyCpuOnlyBench.csproj",
        "src/DebugOnly/DebugOnly.csproj",
        "src/ReEnabledRelease/ReEnabledRelease.csproj",
    ):
        _write(tmp_path / rel, "<Project />")

    slnx = _write(
        tmp_path / "Polyglot.slnx",
        """<Solution>
  <Configurations>
    <BuildConfiguration Name="Debug" />
    <BuildConfiguration Name="Release" />
    <Platform Name="Any CPU" />
    <Platform Name="x64" />
    <Platform Name="ARM" />
  </Configurations>
  <Project Path="src/CSharpApp/CSharpApp.csproj" />
  <Project Path="src/FSharpLib/FSharpLib.fsproj" />
  <Project Path="src/VbLib/VbLib.vbproj" />
  <Project Path="src/SkippedAll/SkippedAll.csproj">
    <Build Project="false" />
  </Project>
  <Project Path="src/SkippedAnyCpu/SkippedAnyCpu.csproj">
    <Build Solution="*|Any CPU" Project="false" />
  </Project>
  <Project Path="src/AnyCpuOnlyBench/AnyCpuOnlyBench.csproj">
    <Build Solution="*|ARM" Project="false" />
    <Build Solution="*|x64" Project="false" />
  </Project>
  <Project Path="src/DebugOnly/DebugOnly.csproj">
    <Build Solution="Release|*" Project="false" />
  </Project>
  <Project Path="src/ReEnabledRelease/ReEnabledRelease.csproj">
    <Build Project="false" />
    <Build Solution="Release|Any CPU" Project="true" />
  </Project>
</Solution>
""",
    )

    # Default (Any CPU across Debug/Release):
    # - CSharpApp, FSharpLib, VbLib, AnyCpuOnlyBench, DebugOnly, ReEnabledRelease are built
    # - SkippedAll & SkippedAnyCpu are excluded
    default_projects = parse_solution_projects(slnx, tmp_path)
    assert default_projects == [
        "src/AnyCpuOnlyBench/AnyCpuOnlyBench.csproj",
        "src/CSharpApp/CSharpApp.csproj",
        "src/DebugOnly/DebugOnly.csproj",
        "src/FSharpLib/FSharpLib.fsproj",
        "src/ReEnabledRelease/ReEnabledRelease.csproj",
        "src/VbLib/VbLib.vbproj",
    ]

    # Platform=x64: SkippedAnyCpu IS built, AnyCpuOnlyBench is excluded!
    x64_projects = parse_solution_projects(slnx, tmp_path, platform="x64")
    assert "src/SkippedAnyCpu/SkippedAnyCpu.csproj" in x64_projects
    assert "src/AnyCpuOnlyBench/AnyCpuOnlyBench.csproj" not in x64_projects
    assert "src/SkippedAll/SkippedAll.csproj" not in x64_projects

    # Configuration=Release, Platform=Any CPU: DebugOnly excluded, ReEnabledRelease included!
    rel_projects = parse_solution_projects(
        slnx, tmp_path, configuration="Release", platform="Any CPU"
    )
    assert "src/DebugOnly/DebugOnly.csproj" not in rel_projects
    assert "src/ReEnabledRelease/ReEnabledRelease.csproj" in rel_projects

    # Configuration=Debug, Platform=Any CPU: DebugOnly included, ReEnabledRelease excluded!
    dbg_projects = parse_solution_projects(
        slnx, tmp_path, configuration="Debug", platform="Any CPU"
    )
    assert "src/DebugOnly/DebugOnly.csproj" in dbg_projects
    assert "src/ReEnabledRelease/ReEnabledRelease.csproj" not in dbg_projects

    # include_non_built=True returns all 8 projects
    all_projects = parse_solution_projects(slnx, tmp_path, include_non_built=True)
    assert len(all_projects) == 8


def test_parse_sln_includes_fsproj_vbproj_and_honors_project_configuration_platforms(
    tmp_path: Path,
) -> None:
    """Classic `.sln` includes `.fsproj`/`.vbproj` and skips projects without `.Build.0`."""
    for rel in (
        "src/App/App.csproj",
        "src/FSharp/FSharp.fsproj",
        "src/VisualBasic/VisualBasic.vbproj",
        "src/Skipped/Skipped.csproj",
        "src/ReleaseOnly/ReleaseOnly.csproj",
    ):
        _write(tmp_path / rel, "<Project />")

    sln = _write(
        tmp_path / "Classic.sln",
        r"""Microsoft Visual Studio Solution File, Format Version 12.00
Project("{FAE04EC0-301F-11D3-BF4B-00C04F79EFBC}") = "App", "src\App\App.csproj", "{11111111-1111-1111-1111-111111111111}"
EndProject
Project("{F2A71F9B-5D33-465A-A702-920D77279786}") = "FSharp", "src\FSharp\FSharp.fsproj", "{22222222-2222-2222-2222-222222222222}"
EndProject
Project("{F184B08F-C81C-45F6-A57F-5ABD9991F28F}") = "VisualBasic", "src\VisualBasic\VisualBasic.vbproj", "{33333333-3333-3333-3333-333333333333}"
EndProject
Project("{FAE04EC0-301F-11D3-BF4B-00C04F79EFBC}") = "Skipped", "src\Skipped\Skipped.csproj", "{44444444-4444-4444-4444-444444444444}"
EndProject
Project("{FAE04EC0-301F-11D3-BF4B-00C04F79EFBC}") = "ReleaseOnly", "src\ReleaseOnly\ReleaseOnly.csproj", "{55555555-5555-5555-5555-555555555555}"
EndProject
Global
    GlobalSection(ProjectConfigurationPlatforms) = postSolution
        {11111111-1111-1111-1111-111111111111}.Debug|Any CPU.ActiveCfg = Debug|Any CPU
        {11111111-1111-1111-1111-111111111111}.Debug|Any CPU.Build.0 = Debug|Any CPU
        {22222222-2222-2222-2222-222222222222}.Debug|Any CPU.ActiveCfg = Debug|Any CPU
        {22222222-2222-2222-2222-222222222222}.Debug|Any CPU.Build.0 = Debug|Any CPU
        {33333333-3333-3333-3333-333333333333}.Debug|Any CPU.ActiveCfg = Debug|Any CPU
        {33333333-3333-3333-3333-333333333333}.Debug|Any CPU.Build.0 = Debug|Any CPU
        {44444444-4444-4444-4444-444444444444}.Debug|Any CPU.ActiveCfg = Debug|Any CPU
        {44444444-4444-4444-4444-444444444444}.Release|Any CPU.ActiveCfg = Release|Any CPU
        {55555555-5555-5555-5555-555555555555}.Debug|Any CPU.ActiveCfg = Debug|Any CPU
        {55555555-5555-5555-5555-555555555555}.Release|Any CPU.ActiveCfg = Release|Any CPU
        {55555555-5555-5555-5555-555555555555}.Release|Any CPU.Build.0 = Release|Any CPU
    EndGlobalSection
EndGlobal
""",
    )

    built = parse_solution_projects(sln, tmp_path)
    assert built == [
        "src/App/App.csproj",
        "src/FSharp/FSharp.fsproj",
        "src/ReleaseOnly/ReleaseOnly.csproj",
        "src/VisualBasic/VisualBasic.vbproj",
    ]
    assert "src/Skipped/Skipped.csproj" not in built

    debug_only = parse_solution_projects(sln, tmp_path, configuration="Debug")
    assert "src/ReleaseOnly/ReleaseOnly.csproj" not in debug_only
    assert "src/FSharp/FSharp.fsproj" in debug_only
    assert "src/VisualBasic/VisualBasic.vbproj" in debug_only

    release_only = parse_solution_projects(sln, tmp_path, configuration="Release")
    assert release_only == ["src/ReleaseOnly/ReleaseOnly.csproj"]

    all_projects = parse_solution_projects(sln, tmp_path, include_non_built=True)
    assert "src/Skipped/Skipped.csproj" in all_projects


# ---------------------------------------------------------------------------
# 4. Comment & string literal stripping in compute_csharp_reachability
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "comment_or_literal_mention",
    [
        "// new GhostService().Execute();",
        "/* new GhostService().Execute(); */",
        'var msg = "GhostService failed";',
        'var verbatim = @"GhostService\npath";',
        'var raw = """\nGhostService\n""";',
    ],
)
def test_compute_csharp_reachability_strips_comments_and_strings(
    comment_or_literal_mention: str,
) -> None:
    """Comments and string literals mentioning a type name must NEVER produce direct links."""
    core_proj = CSharpProjectInfo(
        path="src/Core/Core.csproj",
        directory="src/Core",
        name="Core",
        assembly_name="Core",
        root_namespace="Core",
        root_namespace_overridden=False,
        target_frameworks=("net10.0",),
        implicit_usings=True,
        project_usings=(),
        project_references=(),
        package_references=(),
        role="production",
    )
    test_proj = CSharpProjectInfo(
        path="tests/Core.Tests/Core.Tests.csproj",
        directory="tests/Core.Tests",
        name="Core.Tests",
        assembly_name="Core.Tests",
        root_namespace="Core.Tests",
        root_namespace_overridden=False,
        target_frameworks=("net10.0",),
        implicit_usings=True,
        project_usings=(),
        project_references=("src/Core/Core.csproj",),
        package_references=("xunit",),
        role="test",
        test_frameworks=("xunit",),
    )

    real_prod = parse_csharp_source(
        "namespace Core;\npublic class RealService { public int Run() => 1; }\n",
        "src/Core/RealService.cs",
        project=core_proj,
    )
    ghost_prod = parse_csharp_source(
        "namespace Core;\npublic class GhostService { public int Execute() => 2; }\n",
        "src/Core/GhostService.cs",
        project=core_proj,
    )
    test_code = (
        "using Core;\n"
        "namespace Core.Tests;\n"
        "public class ServiceChecks {\n"
        "  [Fact]\n"
        "  public void CallsRealOnly() {\n"
        f"    {comment_or_literal_mention}\n"
        "    var r = new RealService();\n"
        "    r.Run();\n"
        "  }\n"
        "}\n"
    )
    test_parsed = parse_csharp_source(
        test_code,
        "tests/Core.Tests/ServiceChecks.cs",
        project=test_proj,
    )

    # Path A: via pre-parsed CSharpFileAnalysis (cached referenced_identifiers)
    links_cached = compute_csharp_reachability(
        [real_prod, ghost_prod],
        [test_parsed],
        projects=[core_proj, test_proj],
    )
    assert [link.production_path for link in links_cached] == ["src/Core/RealService.cs"]

    # Path B: via explicit test_sources override
    links_sources = compute_csharp_reachability(
        [real_prod, ghost_prod],
        [test_parsed],
        projects=[core_proj, test_proj],
        test_sources={"tests/Core.Tests/ServiceChecks.cs": test_code},
    )
    assert [link.production_path for link in links_sources] == ["src/Core/RealService.cs"]

    # Path C: via Mapping[str, str] inputs
    links_mapping = compute_csharp_reachability(
        {
            "src/Core/RealService.cs": "namespace Core;\npublic class RealService { public int Run() => 1; }\n",
            "src/Core/GhostService.cs": "namespace Core;\npublic class GhostService { public int Execute() => 2; }\n",
        },
        {"tests/Core.Tests/ServiceChecks.cs": test_code},
        projects=[core_proj, test_proj],
    )
    assert [link.production_path for link in links_mapping] == ["src/Core/RealService.cs"]
