"""UTF-8 BOM-safe `.sln`, `.slnx`, `.csproj`, and `Directory.Build.props` parser."""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from py_coverlet.models import CSharpProjectInfo
from py_coverlet.paths import to_posix_separators
from py_coverlet.xml_safety import (
    local_tag,
    parse_xml_bytes,
    read_bounded_bytes,
    read_text_utf8_sig,
)

DEFAULT_MAX_PROJECT_BYTES: int = 2 * 1024 * 1024  # 2 MiB cap for .sln/.slnx/.csproj/.props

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
_SLN_PROJECT_RE = re.compile(
    r'Project\("[^"]+"\)\s*=\s*"[^"]+"\s*,\s*"([^"]+\.csproj)"\s*,',
    re.IGNORECASE,
)

_TEST_PACKAGES: dict[str, str] = {
    "xunit": "xunit",
    "xunit.core": "xunit",
    "xunit.v3": "xunit.v3",
    "xunit.v3.core": "xunit.v3",
    "xunit.runner.visualstudio": "xunit",
    "nunit": "nunit",
    "nunit3testadapter": "nunit",
    "mstest.testframework": "mstest",
    "mstest.testadapter": "mstest",
    "mstest": "mstest",
    "microsoft.net.test.sdk": "vstest",
    "microsoft.aspnetcore.mvc.testing": "aspnet-mvc-testing",
    "microsoft.playwright": "playwright",
    "microsoft.playwright.nunit": "playwright",
    "microsoft.playwright.mstest": "playwright",
    "coverlet.collector": "coverlet",
    "coverlet.msbuild": "coverlet",
    "autofixture": "autofixture",
    "moq": "moq",
    "nsubstitute": "nsubstitute",
    "fluentassertions": "fluentassertions",
    "shouldly": "shouldly",
}
_BENCHMARK_PACKAGES: frozenset[str] = frozenset(
    {"benchmarkdotnet", "benchmarkdotnet.annotations"}
)
_TEST_DIR_NAMES: frozenset[str] = frozenset(
    {"test", "tests", "unittest", "unittests", "integrationtests", "functionaltests"}
)
_BENCHMARK_DIR_NAMES: frozenset[str] = frozenset({"benchmark", "benchmarks", "bench", "benches"})
_SAMPLE_DIR_NAMES: frozenset[str] = frozenset({"sample", "samples", "example", "examples"})
_TOOL_DIR_NAMES: frozenset[str] = frozenset({"tools", "tool", "build"})


_NON_TEST_ENGLISH_WORDS: frozenset[str] = frozenset(
    {
        "attest",
        "attests",
        "brightest",
        "contest",
        "contests",
        "cutest",
        "detest",
        "detests",
        "fastest",
        "greatest",
        "hottest",
        "latest",
        "politest",
        "protest",
        "protests",
        "shortest",
        "smallest",
        "smartest",
        "strongest",
        "sweetest",
    }
)
_PASCAL_TEST_SUFFIX_RE = re.compile(r"(?:^|[._-]|[a-z0-9])Tests?$")
_SEP_TEST_SUFFIX_RE = re.compile(
    r"(?:^|[._-])(?:tests?|unittests?|integrationtests?|functionaltests?|aspiretests?|e2etests?)$",
    re.IGNORECASE,
)


def _is_contained_file(path: Path, resolved_root: Path) -> bool:
    """Return True iff `path` is a non-symlink regular file strictly inside `resolved_root`."""
    try:
        if path.is_symlink():
            return False
        resolved = path.resolve(strict=True)
    except OSError:
        return False
    return resolved.is_file() and resolved.is_relative_to(resolved_root)


def _is_contained_dir(path: Path, resolved_root: Path) -> bool:
    """Return True iff `path` is a non-symlink directory strictly inside `resolved_root`."""
    try:
        if path.is_symlink():
            return False
        resolved = path.resolve(strict=True)
    except OSError:
        return False
    return resolved.is_dir() and resolved.is_relative_to(resolved_root)


def _is_test_project_name(proj_name: str) -> bool:
    """Match .NET test project naming while rejecting English words like Contests/Protests/Latest."""
    last_token = re.split(r"[._-]+", proj_name)[-1].lower()
    if last_token in _NON_TEST_ENGLISH_WORDS:
        return False
    return bool(
        _SEP_TEST_SUFFIX_RE.search(proj_name) or _PASCAL_TEST_SUFFIX_RE.search(proj_name)
    )


@dataclass
class _InheritedProps:
    root_namespace: str | None = None
    implicit_usings: bool | None = None
    usings: tuple[str, ...] = ()
    target_frameworks: tuple[str, ...] = ()
    is_test_project: bool | None = None
    package_references: tuple[str, ...] = ()


def parse_solution_projects(
    solution_path: Path,
    repo_root: Path,
    *,
    max_bytes: int = DEFAULT_MAX_PROJECT_BYTES,
) -> list[str]:
    """Parse `.sln` or `.slnx` file (with `utf-8-sig`) and return repo-relative `.csproj` paths."""
    resolved_root = repo_root.resolve()
    if not _is_contained_file(solution_path, resolved_root):
        raise ValueError(
            f"Refusing to read solution outside repository root: {solution_path}"
        )
    sol_dir = solution_path.resolve().parent
    results: list[str] = []

    if solution_path.suffix.lower() == ".slnx":
        try:
            root = parse_xml_bytes(
                read_bounded_bytes(solution_path, max_bytes=max_bytes),
                source=str(solution_path),
            )
        except ValueError:
            return []
        for elem in root.iter():
            if local_tag(elem.tag) == "Project":
                raw = elem.attrib.get("Path", "").strip()
                if raw.lower().endswith(".csproj"):
                    rel = _resolve_relative_csproj(sol_dir, raw, resolved_root)
                    if rel:
                        results.append(rel)
    else:
        text = read_text_utf8_sig(solution_path, max_bytes=max_bytes)
        for match in _SLN_PROJECT_RE.finditer(text):
            raw = match.group(1).strip()
            rel = _resolve_relative_csproj(sol_dir, raw, resolved_root)
            if rel:
                results.append(rel)

    return sorted(set(results))


def _resolve_relative_csproj(base_dir: Path, raw_ref: str, repo_root: Path) -> str | None:
    posix = to_posix_separators(raw_ref)
    if not posix or "$(" in posix:
        return None
    resolved_root = repo_root.resolve()
    candidate = base_dir / PurePosixPath(posix)
    if candidate.is_symlink():
        return None
    try:
        resolved = candidate.resolve()
        if not resolved.is_relative_to(resolved_root):
            return None
        return resolved.relative_to(resolved_root).as_posix()
    except (OSError, ValueError):
        return None


def _extract_msbuild_xml_props(
    xml_path: Path,
    *,
    max_bytes: int = DEFAULT_MAX_PROJECT_BYTES,
) -> _InheritedProps:
    """Extract key properties/usings from a `Directory.Build.props` or `.csproj` file."""
    try:
        root = parse_xml_bytes(
            read_bounded_bytes(xml_path, max_bytes=max_bytes),
            source=str(xml_path),
        )
    except (OSError, ValueError):
        return _InheritedProps()

    root_ns: str | None = None
    implicit_usings: bool | None = None
    is_test_proj: bool | None = None
    tfs: list[str] = []
    usings: list[str] = []
    removed_usings: set[str] = set()
    pkgs: list[str] = []

    for elem in root.iter():
        tag = local_tag(elem.tag)
        val = (elem.text or "").strip()
        if tag == "RootNamespace" and val and "$(" not in val:
            root_ns = val
        elif tag == "ImplicitUsings" and val:
            low = val.lower()
            if low in {"enable", "true"}:
                implicit_usings = True
            elif low in {"disable", "false"}:
                implicit_usings = False
        elif tag == "IsTestProject" and val:
            low = val.lower()
            if low == "true":
                is_test_proj = True
            elif low == "false":
                is_test_proj = False
        elif tag in {"TargetFramework", "TargetFrameworks"} and val:
            for item in val.split(";"):
                cleaned = item.strip()
                if cleaned and "$(" not in cleaned and cleaned not in tfs:
                    tfs.append(cleaned)
        elif tag == "Using":
            inc = elem.attrib.get("Include", "").strip()
            rem = elem.attrib.get("Remove", "").strip()
            if inc and "$(" not in inc:
                usings.append(inc)
            if rem:
                removed_usings.add(rem)
        elif tag == "PackageReference":
            inc = (
                elem.attrib.get("Include") or elem.attrib.get("Update") or ""
            ).strip()
            if inc and "$(" not in inc:
                pkgs.append(inc)

    kept_usings = tuple(dict.fromkeys(u for u in usings if u not in removed_usings))
    return _InheritedProps(
        root_namespace=root_ns,
        implicit_usings=implicit_usings,
        usings=kept_usings,
        target_frameworks=tuple(tfs),
        is_test_project=is_test_proj,
        package_references=tuple(dict.fromkeys(pkgs)),
    )


def _collect_inherited_props(
    proj_dir: Path,
    repo_root: Path,
    props_cache: dict[Path, _InheritedProps],
) -> _InheritedProps:
    """Walk from `repo_root` down to `proj_dir` accumulating `Directory.Build.props`."""
    chain: list[Path] = []
    curr = proj_dir.resolve()
    root_resolved = repo_root.resolve()
    while True:
        candidate = curr / "Directory.Build.props"
        if _is_contained_file(candidate, root_resolved):
            chain.append(candidate)
        if curr == root_resolved or curr.parent == curr:
            break
        curr = curr.parent
    chain.reverse()

    merged_root_ns: str | None = None
    merged_implicit: bool | None = None
    merged_is_test: bool | None = None
    merged_usings: list[str] = []
    merged_tfs: list[str] = []
    merged_pkgs: list[str] = []

    for prop_file in chain:
        if prop_file not in props_cache:
            props_cache[prop_file] = _extract_msbuild_xml_props(prop_file)
        p = props_cache[prop_file]
        if p.root_namespace is not None:
            merged_root_ns = p.root_namespace
        if p.implicit_usings is not None:
            merged_implicit = p.implicit_usings
        if p.is_test_project is not None:
            merged_is_test = p.is_test_project
        for u in p.usings:
            if u not in merged_usings:
                merged_usings.append(u)
        for tf in p.target_frameworks:
            if tf not in merged_tfs:
                merged_tfs.append(tf)
        for pkg in p.package_references:
            if pkg not in merged_pkgs:
                merged_pkgs.append(pkg)

    return _InheritedProps(
        root_namespace=merged_root_ns,
        implicit_usings=merged_implicit,
        usings=tuple(merged_usings),
        target_frameworks=tuple(merged_tfs),
        is_test_project=merged_is_test,
        package_references=tuple(merged_pkgs),
    )


def _classify_project_role(
    rel_path: str,
    proj_name: str,
    is_test_project: bool | None,
    packages: tuple[str, ...],
) -> tuple[Literal["production", "test", "benchmark", "sample", "tool"], tuple[str, ...]]:
    lower_pkgs = {p.lower() for p in packages}
    test_frameworks = sorted(
        {fw for pkg, fw in _TEST_PACKAGES.items() if pkg in lower_pkgs}
    )

    parts = [p.lower() for p in PurePosixPath(rel_path).parts[:-1]]
    name_low = proj_name.lower()

    # Check explicit sample/benchmark directories first for symmetric handling!
    # Note: CleanArchitecture has `sample/src/...` AND `sample/tests/...`.
    # We mark projects inside a top-level `sample/` or `samples/` tree as `sample`,
    # while still tracking test_frameworks so `sample/tests` vs `sample/src` stays symmetric.
    if any(seg in _SAMPLE_DIR_NAMES for seg in parts[:2]) or ".examples." in name_low:
        return "sample", tuple(test_frameworks)

    has_test_pkg = bool(
        lower_pkgs
        & {
            "microsoft.net.test.sdk",
            "xunit",
            "xunit.v3",
            "nunit",
            "mstest.testframework",
            "mstest",
        }
    )
    has_test_path_or_name = any(
        seg in _TEST_DIR_NAMES for seg in parts
    ) or _is_test_project_name(proj_name)

    if is_test_project is True:
        return "test", tuple(test_frameworks)

    if (
        any(seg in _BENCHMARK_DIR_NAMES for seg in parts)
        or name_low.endswith((".benchmark", ".benchmarks", "benchmark", "benchmarks"))
        or (bool(lower_pkgs & _BENCHMARK_PACKAGES) and not (has_test_pkg or has_test_path_or_name))
    ):
        return "benchmark", tuple(test_frameworks)

    if is_test_project is not False and (has_test_path_or_name or has_test_pkg):
        return "test", tuple(test_frameworks)

    if (parts and parts[0] in _TOOL_DIR_NAMES) or name_low in {"build", "testapp"}:
        return "tool", tuple(test_frameworks)

    return "production", tuple(test_frameworks)


def parse_csproj(
    csproj_path: Path,
    repo_root: Path,
    *,
    props_cache: dict[Path, _InheritedProps] | None = None,
    max_bytes: int = DEFAULT_MAX_PROJECT_BYTES,
) -> CSharpProjectInfo:
    """Parse a `.csproj` file (UTF-8 BOM safe, symlink-contained, bounded read) with `Directory.Build.props`."""
    cache = props_cache if props_cache is not None else {}
    resolved_root = repo_root.resolve()
    if not _is_contained_file(csproj_path, resolved_root):
        raise ValueError(
            f"Refusing to read project file outside repository root: {csproj_path}"
        )
    resolved_proj = csproj_path.resolve(strict=True)
    rel_path = resolved_proj.relative_to(resolved_root).as_posix()
    rel_dir = resolved_proj.parent.relative_to(resolved_root).as_posix()
    if rel_dir == ".":
        rel_dir = ""

    inherited = _collect_inherited_props(resolved_proj.parent, resolved_root, cache)

    proj_name = resolved_proj.stem
    assembly_name = proj_name
    explicit_root_ns: str | None = None
    implicit_usings = inherited.implicit_usings or False
    is_test_project = inherited.is_test_project
    usings: list[str] = list(inherited.usings)
    removed_usings: set[str] = set()
    tfs: list[str] = list(inherited.target_frameworks)
    pkgs: list[str] = list(inherited.package_references)
    proj_refs: list[str] = []

    try:
        root = parse_xml_bytes(
            read_bounded_bytes(resolved_proj, max_bytes=max_bytes),
            source=str(resolved_proj),
        )
    except (OSError, ValueError):
        root = ET.Element("Project")

    for elem in root.iter():
        tag = local_tag(elem.tag)
        val = (elem.text or "").strip()
        if tag == "RootNamespace" and val:
            if "$(" not in val:
                explicit_root_ns = val
        elif tag == "AssemblyName" and val:
            if "$(" not in val:
                assembly_name = val
        elif tag == "ImplicitUsings" and val:
            low = val.lower()
            if low in {"enable", "true"}:
                implicit_usings = True
            elif low in {"disable", "false"}:
                implicit_usings = False
        elif tag == "IsTestProject" and val:
            low = val.lower()
            if low == "true":
                is_test_project = True
            elif low == "false":
                is_test_project = False
        elif tag in {"TargetFramework", "TargetFrameworks"} and val:
            for item in val.split(";"):
                cleaned = item.strip()
                if cleaned and "$(" not in cleaned and cleaned not in tfs:
                    tfs.append(cleaned)
        elif tag == "Using":
            inc = elem.attrib.get("Include", "").strip()
            rem = elem.attrib.get("Remove", "").strip()
            if inc and "$(" not in inc and inc not in usings:
                usings.append(inc)
            if rem:
                removed_usings.add(rem)
        elif tag == "PackageReference":
            inc = (
                elem.attrib.get("Include") or elem.attrib.get("Update") or ""
            ).strip()
            if inc and "$(" not in inc and inc not in pkgs:
                pkgs.append(inc)
        elif tag == "ProjectReference":
            inc = elem.attrib.get("Include", "").strip()
            if inc:
                resolved_ref = _resolve_relative_csproj(
                    resolved_proj.parent, inc, resolved_root
                )
                if resolved_ref and resolved_ref not in proj_refs:
                    proj_refs.append(resolved_ref)

    kept_usings = tuple(dict.fromkeys(u for u in usings if u not in removed_usings))
    effective_root_ns = (
        explicit_root_ns
        or inherited.root_namespace
        or assembly_name
        or proj_name
    )
    role, test_frameworks = _classify_project_role(
        rel_path=rel_path,
        proj_name=proj_name,
        is_test_project=is_test_project,
        packages=tuple(pkgs),
    )

    return CSharpProjectInfo(
        path=rel_path,
        directory=rel_dir,
        name=proj_name,
        assembly_name=assembly_name,
        root_namespace=effective_root_ns,
        root_namespace_overridden=explicit_root_ns is not None,
        target_frameworks=tuple(tfs),
        implicit_usings=implicit_usings,
        project_usings=kept_usings,
        project_references=tuple(proj_refs),
        package_references=tuple(dict.fromkeys(pkgs)),
        role=role,
        test_frameworks=test_frameworks,
    )


def discover_dotnet_projects(
    repo_root: Path,
    *,
    max_bytes: int = DEFAULT_MAX_PROJECT_BYTES,
) -> tuple[tuple[str, ...], tuple[CSharpProjectInfo, ...]]:
    """Discover all `.sln`/`.slnx` solutions and `.csproj` projects inside `repo_root`.

    Skips symlinked directories and any files resolving outside `repo_root`.
    """
    resolved_root = repo_root.resolve()
    solutions: list[str] = []
    csproj_paths: list[Path] = []

    for dirpath, dirnames, filenames in os.walk(resolved_root, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d not in _SKIP_DIRS
            and d.lower() not in _SKIP_DIRS
            and not d.startswith(".repo-")
            and _is_contained_dir(current / d, resolved_root)
        )
        for fname in sorted(filenames):
            low = fname.lower()
            if not low.endswith((".sln", ".slnx", ".csproj")):
                continue
            fpath = current / fname
            if not _is_contained_file(fpath, resolved_root):
                continue
            if low.endswith((".sln", ".slnx")):
                solutions.append(fpath.resolve(strict=True).relative_to(resolved_root).as_posix())
            elif low.endswith(".csproj"):
                csproj_paths.append(fpath)

    props_cache: dict[Path, _InheritedProps] = {}
    projects = [
        parse_csproj(p, resolved_root, props_cache=props_cache, max_bytes=max_bytes)
        for p in sorted(csproj_paths)
    ]
    return tuple(sorted(solutions)), tuple(projects)
