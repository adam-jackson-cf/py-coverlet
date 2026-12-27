"""Repository-level .NET/C# analyzer combining Coverlet runtime artifacts and C# reachability."""

from __future__ import annotations

import os
import re
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from py_coverlet.csharp import BOILERPLATE_FILENAMES, parse_csharp_file
from py_coverlet.discovery import discover_runsettings, discover_test_results
from py_coverlet.merge import merge_reports
from py_coverlet.models import (
    CoverageReport,
    CoverletSettings,
    CSharpFileAnalysis,
    CSharpProjectInfo,
    RepositoryAnalysis,
    TestLinkRecord,
)
from py_coverlet.parsers import parse_coverage_file, parse_runsettings
from py_coverlet.project import discover_dotnet_projects

_SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".vs",
        ".vscode",
        ".idea",
        ".venv",
        "venv",
        "node_modules",
        "bin",
        "obj",
        "packages",
        "TestResults",
        "__pycache__",
        "dist",
        "build",
    }
)
_IDENT_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]{2,}\b")
_TEST_STEM_SUFFIX_RE = re.compile(
    r"(?:Tests?|Specs?|UnitTests?|IntegrationTests?|FunctionalTests?)$",
    re.IGNORECASE,
)
_POLYGLOT_TEST_RE = re.compile(
    r"(?:\.(?:spec|test)\.(?:ts|tsx|js|jsx|mjs|cjs|mts|cts)$|playwright\.config\.|vitest\.config\.)",
    re.IGNORECASE,
)
_TEST_NS_SEGMENTS: frozenset[str] = frozenset(
    {
        "Tests",
        "Test",
        "UnitTests",
        "IntegrationTests",
        "FunctionalTests",
        "Specs",
        "Benchmarks",
    }
)


def _enclosing_and_mirrored_namespaces(ns: str) -> list[str]:
    """Model C# enclosing-namespace visibility plus `.Tests.` segment stripping.

    In C#, a file in `namespace Newtonsoft.Json.Tests.Linq` automatically sees:
    - `Newtonsoft.Json.Tests.Linq`
    - `Newtonsoft.Json.Tests`
    - `Newtonsoft.Json`
    - `Newtonsoft`
    AND its mirrored production namespace `Newtonsoft.Json.Linq`!
    """
    if not ns:
        return []
    parts = ns.split(".")
    candidates: list[str] = []

    # 1. Exact & enclosing ancestor namespaces (standard C# lexical scope).
    for i in range(len(parts), 0, -1):
        prefix = ".".join(parts[:i])
        if prefix not in candidates:
            candidates.append(prefix)

    # 2. Mirrored production namespace by stripping test segments (e.g. `.Tests.` or `.UnitTests`).
    # Handles `Newtonsoft.Json.Tests.Linq` -> `Newtonsoft.Json.Linq`,
    # `AutoMapper.UnitTests.Mapping` -> `AutoMapper.Mapping` -> `AutoMapper`.
    stripped = [p for p in parts if p not in _TEST_NS_SEGMENTS]
    if stripped and stripped != parts:
        for i in range(len(stripped), 0, -1):
            mirrored = ".".join(stripped[:i])
            if mirrored not in candidates:
                candidates.append(mirrored)

    # Also handle suffix forms like `FooTests` -> `Foo` on individual segments.
    desuffixed = [
        _TEST_STEM_SUFFIX_RE.sub("", p) if _TEST_STEM_SUFFIX_RE.search(p) else p
        for p in parts
    ]
    desuffixed = [p for p in desuffixed if p]
    if desuffixed and desuffixed != parts:
        for i in range(len(desuffixed), 0, -1):
            mirrored = ".".join(desuffixed[:i])
            if mirrored not in candidates:
                candidates.append(mirrored)

    return candidates


def _find_owning_project(
    rel_file: str,
    projects_by_dir: list[tuple[str, CSharpProjectInfo]],
) -> CSharpProjectInfo | None:
    """Find the deepest `.csproj` whose directory contains `rel_file`."""
    for proj_dir, proj in projects_by_dir:
        if not proj_dir:
            return proj
        if rel_file.startswith(f"{proj_dir}/"):
            return proj
    return None


def _build_symbol_keys(file_info: CSharpFileAnalysis) -> set[str]:
    """Build matchable type/symbol keys for a production C# file.

    Handles:
    - Real declared types (`class`, `struct`, `record`, `interface`, `enum`)
    - Dotted partial base stems (`SqlMapper.Async.cs` -> `SqlMapper`)
    - C# `[Attribute]` suffix omission (`JsonPropertyAttribute` -> `JsonProperty`)
    """
    keys: set[str] = set()
    for tname in file_info.declared_types:
        keys.add(tname)
        if tname.endswith("Attribute") and len(tname) > len("Attribute"):
            keys.add(tname[: -len("Attribute")])
    if file_info.is_partial_dotted and file_info.base_partial_stem:
        base = file_info.base_partial_stem
        keys.add(base)
        if base.endswith("Attribute") and len(base) > len("Attribute"):
            keys.add(base[: -len("Attribute")])
    stem = PurePosixPath(file_info.path).stem
    if (
        PurePosixPath(file_info.path).name.lower() not in BOILERPLATE_FILENAMES
        and "." not in stem
        and len(stem) >= 3
    ):
        keys.add(stem)
        if stem.endswith("Attribute") and len(stem) > len("Attribute"):
            keys.add(stem[: -len("Attribute")])
    return keys


def _link_tests_to_production(
    repo_root: Path,
    projects: tuple[CSharpProjectInfo, ...],
    files: tuple[CSharpFileAnalysis, ...],
) -> tuple[TestLinkRecord, ...]:
    """Link C# test files to production C# files with zero arbitrary `[:12]` caps."""
    proj_by_path: dict[str, CSharpProjectInfo] = {p.path: p for p in projects}

    # Collect project-wide global usings (from `GlobalUsings.cs` and `<Using Include>`).
    project_global_usings: dict[str | None, set[str]] = defaultdict(set)
    for proj in projects:
        project_global_usings[proj.path].update(proj.project_usings)
    for f in files:
        if f.global_usings:
            project_global_usings[f.project_path].update(f.global_usings)

    # Transitive project reference closure for each project.
    proj_ref_closure: dict[str, set[str]] = {}
    for proj in projects:
        visited: set[str] = set()
        stack = list(proj.project_references)
        while stack:
            ref = stack.pop()
            if ref in visited:
                continue
            visited.add(ref)
            target = proj_by_path.get(ref)
            if target is not None:
                stack.extend(target.project_references)
        proj_ref_closure[proj.path] = visited

    # Index production files (executable + sample_source kept separate so sample tests
    # link cleanly to sample sources, and regular tests link to executable production files!).
    prod_files = [f for f in files if f.surface_kind == "executable"]
    sample_prod_files = [f for f in files if f.surface_kind == "sample_source"]
    test_files = [f for f in files if f.surface_kind in {"test", "sample_test"}]

    def _index_targets(
        targets: list[CSharpFileAnalysis],
    ) -> tuple[
        dict[str, list[CSharpFileAnalysis]],
        dict[str | None, list[CSharpFileAnalysis]],
        dict[str, set[str]],
    ]:
        by_ns: dict[str, list[CSharpFileAnalysis]] = defaultdict(list)
        by_proj: dict[str | None, list[CSharpFileAnalysis]] = defaultdict(list)
        sym_by_path: dict[str, set[str]] = {}
        for pf in targets:
            by_proj[pf.project_path].append(pf)
            eff_namespaces = set(pf.namespaces)
            if not eff_namespaces and pf.root_namespace:
                eff_namespaces.add(pf.root_namespace)
            for ns in eff_namespaces:
                by_ns[ns].append(pf)
            sym_by_path[pf.path] = _build_symbol_keys(pf)
        return by_ns, by_proj, sym_by_path

    prod_by_ns, prod_by_proj, prod_syms = _index_targets(prod_files)
    sample_by_ns, sample_by_proj, sample_syms = _index_targets(sample_prod_files)

    links: list[TestLinkRecord] = []

    for tf in test_files:
        if PurePosixPath(tf.path).name.lower() in BOILERPLATE_FILENAMES:
            continue

        is_sample_test = tf.surface_kind == "sample_test"
        target_by_ns = sample_by_ns if is_sample_test else prod_by_ns
        target_by_proj = sample_by_proj if is_sample_test else prod_by_proj
        target_syms = sample_syms if is_sample_test else prod_syms

        # Read test source identifiers (UTF-8 BOM safe!) for exact symbol matching.
        try:
            test_text = (repo_root / tf.path).read_text(
                encoding="utf-8-sig", errors="replace"
            )
        except OSError:
            test_text = ""
        test_idents = set(_IDENT_RE.findall(test_text))

        # Build visible namespaces for this test file:
        # 1) Explicit `using` directives in file
        # 2) Project-wide `GlobalUsings.cs` + `<Using Include>`
        # 3) Enclosing-namespace visibility + `.Tests.` mirrored namespaces!
        visible_ns: set[str] = set(tf.usings)
        visible_ns.update(project_global_usings.get(tf.project_path, set()))
        for ns in tf.namespaces:
            visible_ns.update(_enclosing_and_mirrored_namespaces(ns))
        if tf.root_namespace:
            visible_ns.update(_enclosing_and_mirrored_namespaces(tf.root_namespace))

        # Referenced production projects (transitively via `<ProjectReference>`).
        referenced_projs: set[str] = set()
        if tf.project_path:
            referenced_projs = proj_ref_closure.get(tf.project_path, set())

        # Candidate production files visible via namespace OR project reference.
        candidates_by_path: dict[str, tuple[CSharpFileAnalysis, str]] = {}
        for ns in visible_ns:
            for pf in target_by_ns.get(ns, ()):
                if pf.path not in candidates_by_path:
                    candidates_by_path[pf.path] = (pf, "namespace")
        for ref_proj in referenced_projs:
            for pf in target_by_proj.get(ref_proj, ()):
                if pf.path not in candidates_by_path:
                    candidates_by_path[pf.path] = (pf, "project_reference")

        # Determine test stem for scoped direct stem matching (never boilerplate!).
        test_stem_raw = PurePosixPath(tf.path).stem
        test_stem_base = _TEST_STEM_SUFFIX_RE.sub("", test_stem_raw)

        # Match ALL visible candidates (NO `[:12]` cap!).
        direct_matched: set[str] = set()
        namespace_matched: list[CSharpFileAnalysis] = []

        for pf_path, (pf, source_kind) in candidates_by_path.items():
            # Never match boilerplate production files!
            if PurePosixPath(pf_path).name.lower() in BOILERPLATE_FILENAMES:
                continue

            syms = target_syms.get(pf_path, set())
            hit_syms = sorted(syms & test_idents)
            stem_hit = bool(
                test_stem_base
                and len(test_stem_base) >= 3
                and test_stem_base in syms
            )

            if hit_syms or stem_hit:
                direct_matched.add(pf_path)
                reason = (
                    "enclosing_or_using_symbol_match"
                    if source_kind == "namespace"
                    else "project_ref_symbol_match"
                )
                if pf.is_partial_dotted and pf.base_partial_stem in hit_syms:
                    reason = "dotted_partial_symbol_match"
                links.append(
                    TestLinkRecord(
                        test_path=tf.path,
                        production_path=pf_path,
                        reachability="direct",
                        reason=reason,
                        matched_symbols=tuple(hit_syms[:16]),
                    )
                )
            elif source_kind == "namespace":
                namespace_matched.append(pf)

        # If a test file matched no specific symbol directly (e.g., DI container /
        # WebApplicationFactory / Activator.CreateInstance / namespace-wide facade),
        # record namespace-level reachability for its visible namespaces so we never
        # silently drop facade/DI suites.
        if not direct_matched and namespace_matched:
            for pf in namespace_matched:
                links.append(
                    TestLinkRecord(
                        test_path=tf.path,
                        production_path=pf.path,
                        reachability="namespace",
                        reason="namespace_visibility",
                    )
                )

    links.sort(key=lambda r: (r.test_path, r.production_path, r.reachability))
    return tuple(links)


def analyze_repository(
    repo_root: Path | str,
    *,
    artifacts: Sequence[Path | str] | None = None,
    runsettings: Path | str | None = None,
) -> CoverageReport:
    """Analyze a .NET/C# repository combining real Coverlet runtime coverage & C# project graph.

    Enforces strict epistemic separation:
    - Reports runtime coverage `%` (`mode="runtime"`) ONLY from real coverage artifacts.
    - When no runtime artifacts are present, returns `mode="unmeasured"` with full
      `repository_analysis` (never fabricates fake percentages from static link counts).
    """
    root = Path(repo_root).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Repository root does not exist: {root}")

    # 1. Discover & parse .runsettings
    discovered_runsettings = discover_runsettings(root)
    settings: CoverletSettings | None = None
    if runsettings is not None:
        settings = parse_runsettings(runsettings)
    elif discovered_runsettings:
        # Auto-apply Coverlet XPlat runsettings when present.
        for rs_path in discovered_runsettings:
            parsed = parse_runsettings(rs_path)
            if (
                parsed.exclude
                or parsed.include
                or parsed.exclude_by_file
                or parsed.skip_auto_props
                or parsed.threshold is not None
                or parsed.threshold_by_type
            ):
                settings = parsed
                break

    # 2. Discover .sln / .slnx / .csproj project graph
    solutions, projects = discover_dotnet_projects(root)
    # Sort longest directory prefix first so nested projects claim their files first.
    projects_by_dir = sorted(
        [(p.directory, p) for p in projects],
        key=lambda item: (-len(item[0]), item[0]),
    )

    # 3. Walk C# source files & polyglot test files
    cs_files: list[CSharpFileAnalysis] = []
    polyglot_tests: list[str] = []
    known_repo_files: set[str] = set()

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d not in _SKIP_DIRS
            and d.lower() not in _SKIP_DIRS
            and not d.startswith(".repo-")
        )
        current = Path(dirpath)
        for fname in sorted(filenames):
            fpath = current / fname
            rel = fpath.relative_to(root).as_posix()
            known_repo_files.add(rel)
            if fname.lower().endswith(".cs"):
                owner = _find_owning_project(rel, projects_by_dir)
                cs_files.append(parse_csharp_file(fpath, root, project=owner))
            elif _POLYGLOT_TEST_RE.search(rel):
                polyglot_tests.append(rel)

    cs_tuple = tuple(cs_files)
    links = _link_tests_to_production(root, projects, cs_tuple)

    repo_analysis = RepositoryAnalysis(
        repo_root=str(root),
        solutions=solutions,
        projects=projects,
        files=cs_tuple,
        links=links,
        polyglot_test_files=tuple(sorted(polyglot_tests)),
        runsettings_files=tuple(
            p.relative_to(root).as_posix() for p in discovered_runsettings
        ),
        bom_file_count=sum(1 for f in cs_tuple if f.has_utf8_bom),
        root_namespace_override_count=sum(
            1 for p in projects if p.root_namespace_overridden
        ),
    )

    # 4. Ingest & merge real runtime Coverlet artifacts (if provided or auto-discovered)
    artifact_paths: list[Path]
    if artifacts is not None:
        artifact_paths = [Path(a) for a in artifacts]
    else:
        artifact_paths = discover_test_results(root)

    if artifact_paths:
        parsed_reports = [
            parse_coverage_file(
                ap,
                repo_root=root,
                known_files=known_repo_files,
            )
            for ap in artifact_paths
        ]
        merged = merge_reports(parsed_reports, settings=settings, repo_root=root)
        merged.repository_analysis = repo_analysis
        return merged

    # Strict epistemic separation: NEVER fabricate runtime % without real artifacts!
    return CoverageReport(
        mode="unmeasured",
        source_format="unmeasured",
        settings=settings,
        repository_analysis=repo_analysis,
    )
