"""UTF-8 BOM-safe `.sln`, `.slnx`, `.csproj`, and `Directory.Build.props` parser."""

from __future__ import annotations

import fnmatch
import os
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from py_coverlet.models import CSharpProjectInfo
from py_coverlet.paths import to_posix_separators
from py_coverlet.xml_safety import (
    FileSizeLimitError,
    local_tag,
    parse_xml_bytes,
    read_bounded_bytes,
    read_text_utf8_sig,
)

DEFAULT_MAX_PROJECT_BYTES: int = 2 * 1024 * 1024  # 2 MiB cap for .sln/.slnx/.csproj/.props
PropsAllowFilter = Callable[[Path], bool] | Collection[Path | str]
_SOLUTION_PROJECT_EXTENSIONS: tuple[str, ...] = (".csproj", ".fsproj", ".vbproj")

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
    r'Project\("[^"]+"\)\s*=\s*"[^"]+"\s*,\s*"([^"]+\.(?:csproj|fsproj|vbproj))"\s*,\s*"([^"]+)"',
    re.IGNORECASE,
)
_SLN_PROJ_CFG_SECTION_RE = re.compile(
    r"GlobalSection\(ProjectConfigurationPlatforms\)\s*=\s*postSolution([\s\S]*?)EndGlobalSection",
    re.IGNORECASE,
)
_SLN_PROJ_CFG_LINE_RE = re.compile(
    r"^\s*(\{?[^}.\s]+\}?)\.([^.|=]+)\|([^.=]+)\.(ActiveCfg|Build\.0)\s*=",
    re.IGNORECASE | re.MULTILINE,
)
_TFM_SELF_REF_RE = re.compile(r"\$\(\s*TargetFrameworks?\s*\)", re.IGNORECASE)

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
class _TfmDirective:
    tokens: tuple[str, ...]
    appends_existing: bool
    is_conditional: bool


@dataclass
class _InheritedProps:
    root_namespace: str | None = None
    implicit_usings: bool | None = None
    usings: tuple[str, ...] = ()
    target_frameworks: tuple[str, ...] = ()
    tfm_directives: tuple[_TfmDirective, ...] = ()
    is_test_project: bool | None = None
    package_references: tuple[str, ...] = ()


def _parse_tfm_value(raw: str, *, is_conditional: bool) -> _TfmDirective | None:
    appends = bool(_TFM_SELF_REF_RE.search(raw))
    literals: list[str] = []
    for item in raw.split(";"):
        cleaned = item.strip()
        if cleaned and "$(" not in cleaned and cleaned not in literals:
            literals.append(cleaned)
    if not literals:
        return None
    return _TfmDirective(
        tokens=tuple(literals),
        appends_existing=appends,
        is_conditional=is_conditional,
    )


def _apply_file_tfm_directives(
    inherited_tfs: list[str],
    directives: tuple[_TfmDirective, ...],
) -> list[str]:
    """Apply one file's `<TargetFramework(s)>` directives onto inherited TFMs using MSBuild semantics.

    A child file's literal `<TargetFramework>` / `<TargetFrameworks>` declaration overrides
    inherited TFMs from parent `Directory.Build.props` unless it explicitly references
    `$(TargetFramework)` / `$(TargetFrameworks)`.
    """
    if not directives:
        return list(inherited_tfs)

    current = list(inherited_tfs)
    file_has_overridden_parent = False

    for directive in directives:
        if directive.appends_existing:
            for tok in directive.tokens:
                if tok not in current:
                    current.append(tok)
        elif not file_has_overridden_parent or not directive.is_conditional:
            # First literal TFM in this file overrides inherited TFMs; any subsequent
            # unconditional literal TFM in the same file also replaces per MSBuild order.
            current = list(directive.tokens)
            file_has_overridden_parent = True
        else:
            # Subsequent conditional literal TFM branch in the same file unions possible TFMs.
            for tok in directive.tokens:
                if tok not in current:
                    current.append(tok)

    return current


def _extract_tfm_directives(root: ET.Element) -> tuple[_TfmDirective, ...]:
    """Walk XML tree collecting `<TargetFramework>` / `<TargetFrameworks>` with condition context."""
    directives: list[_TfmDirective] = []

    def _walk(elem: ET.Element, parent_conditional: bool) -> None:
        tag = local_tag(elem.tag)
        is_cond = parent_conditional or bool(elem.attrib.get("Condition", "").strip())
        if tag in {"TargetFramework", "TargetFrameworks"}:
            val = (elem.text or "").strip()
            if val:
                parsed = _parse_tfm_value(val, is_conditional=is_cond)
                if parsed is not None:
                    directives.append(parsed)
            return
        for child in elem:
            _walk(child, is_cond)

    _walk(root, False)
    return tuple(directives)


def _slnx_solution_matches(pattern: str, config: str, platform: str) -> bool:
    """Match a `.slnx` `<Build Solution="cfg|plat" />` wildcard pattern against `(config, platform)`."""
    cleaned = pattern.strip()
    if not cleaned or cleaned == "*" or cleaned == "*|*":
        return True
    if "|" in cleaned:
        cfg_pat, plat_pat = cleaned.split("|", 1)
    else:
        cfg_pat, plat_pat = cleaned, "*"
    cfg_pat = cfg_pat.strip() or "*"
    plat_pat = plat_pat.strip() or "*"
    return fnmatch.fnmatchcase(config.lower(), cfg_pat.lower()) and fnmatch.fnmatchcase(
        platform.lower(), plat_pat.lower()
    )


def _slnx_project_is_built(
    proj_el: ET.Element,
    eval_configs: tuple[str, ...],
    eval_platforms: tuple[str, ...],
) -> bool:
    """Evaluate `<Build ... Project="false|true" />` children for a `.slnx` `<Project>`."""
    build_rules: list[tuple[str, bool]] = []
    for child in proj_el:
        if local_tag(child.tag) != "Build":
            continue
        proj_attr = child.attrib.get("Project", "").strip().lower()
        if proj_attr not in {"true", "false"}:
            continue
        sol_pat = child.attrib.get("Solution", "*|*").strip() or "*|*"
        build_rules.append((sol_pat, proj_attr == "true"))

    if not build_rules:
        return True

    for cfg in eval_configs:
        for plat in eval_platforms:
            built = True
            for sol_pat, flag in build_rules:
                if _slnx_solution_matches(sol_pat, cfg, plat):
                    built = flag
            if built:
                return True
    return False


def _sln_build_skip_maps(
    text: str,
) -> tuple[dict[str, set[tuple[str, str]]], dict[str, set[tuple[str, str]]]]:
    """Parse `.sln` `ProjectConfigurationPlatforms` into `(active_cfgs, build_cfgs)` by GUID."""
    active_cfgs: dict[str, set[tuple[str, str]]] = {}
    build_cfgs: dict[str, set[tuple[str, str]]] = {}
    for sec in _SLN_PROJ_CFG_SECTION_RE.finditer(text):
        body = sec.group(1)
        for m in _SLN_PROJ_CFG_LINE_RE.finditer(body):
            guid = m.group(1).strip().strip("{}").upper()
            cfg = m.group(2).strip()
            plat = m.group(3).strip()
            kind = m.group(4).strip().lower()
            pair = (cfg, plat)
            if kind == "activecfg":
                active_cfgs.setdefault(guid, set()).add(pair)
            elif kind == "build.0":
                build_cfgs.setdefault(guid, set()).add(pair)
    return active_cfgs, build_cfgs


def _sln_project_is_built(
    guid: str,
    active_cfgs: dict[str, set[tuple[str, str]]],
    build_cfgs: dict[str, set[tuple[str, str]]],
    *,
    configuration: str | None,
    platform: str | None,
) -> bool:
    norm_guid = guid.strip().strip("{}").upper()
    if norm_guid not in active_cfgs and norm_guid not in build_cfgs:
        # Project not mentioned in ProjectConfigurationPlatforms -> built by default.
        return True
    built_pairs = build_cfgs.get(norm_guid, set())
    if not built_pairs:
        # Listed in ProjectConfigurationPlatforms (ActiveCfg) with zero Build.0 entries -> skipped.
        return False
    if configuration is None and platform is None:
        return True
    for cfg, plat in built_pairs:
        cfg_ok = configuration is None or cfg.lower() == configuration.lower()
        plat_ok = platform is None or plat.lower() == platform.lower()
        if cfg_ok and plat_ok:
            return True
    return False


def parse_solution_projects(
    solution_path: Path,
    repo_root: Path,
    *,
    max_bytes: int = DEFAULT_MAX_PROJECT_BYTES,
    include_non_built: bool = False,
    configuration: str | None = None,
    platform: str | None = None,
) -> list[str]:
    """Parse `.sln` or `.slnx` (UTF-8 BOM safe, symlink-contained) and return built `.csproj`/`.fsproj`/`.vbproj` paths.

    Honors `.slnx` `<Build Project="false" />` (including `Solution="cfg|plat"` wildcards
    such as `Solution="*|Any CPU"`) and `.sln` `ProjectConfigurationPlatforms` build-skip
    directives unless `include_non_built=True`.
    """
    resolved_root = repo_root.resolve()
    if not _is_contained_file(solution_path, resolved_root):
        raise ValueError(
            f"Refusing to read solution outside repository root: {solution_path}"
        )
    sol_dir = solution_path.resolve().parent
    results: list[str] = []

    if solution_path.suffix.lower() == ".slnx":
        raw_bytes = read_bounded_bytes(solution_path, max_bytes=max_bytes)
        try:
            root = parse_xml_bytes(raw_bytes, source=str(solution_path))
        except ValueError:
            return []

        declared_configs: list[str] = []
        declared_platforms: list[str] = []
        for elem in root.iter():
            tag = local_tag(elem.tag)
            if tag in {"BuildType", "BuildConfiguration"}:
                name = elem.attrib.get("Name", "").strip()
                if name and name not in declared_configs:
                    declared_configs.append(name)
            elif tag == "Platform":
                name = elem.attrib.get("Name", "").strip()
                if name and name not in declared_platforms:
                    declared_platforms.append(name)

        configs_tuple = tuple(declared_configs) if declared_configs else ("Debug", "Release")
        platforms_tuple = tuple(declared_platforms) if declared_platforms else ("Any CPU",)

        eval_configs: tuple[str, ...] = (
            (configuration,) if configuration is not None else configs_tuple
        )
        eval_platforms: tuple[str, ...]
        if platform is not None:
            eval_platforms = (platform,)
        else:
            any_cpu = next((p for p in platforms_tuple if p.lower() == "any cpu"), None)
            eval_platforms = (any_cpu,) if any_cpu is not None else platforms_tuple

        for elem in root.iter():
            if local_tag(elem.tag) == "Project":
                raw = elem.attrib.get("Path", "").strip()
                if not raw.lower().endswith(_SOLUTION_PROJECT_EXTENSIONS):
                    continue
                if not include_non_built and not _slnx_project_is_built(
                    elem, eval_configs, eval_platforms
                ):
                    continue
                rel = _resolve_relative_csproj(sol_dir, raw, resolved_root)
                if rel:
                    results.append(rel)
    else:
        text = read_text_utf8_sig(solution_path, max_bytes=max_bytes)
        active_cfgs, build_cfgs = _sln_build_skip_maps(text)
        for match in _SLN_PROJECT_RE.finditer(text):
            raw = match.group(1).strip()
            guid = match.group(2).strip()
            if not include_non_built and not _sln_project_is_built(
                guid,
                active_cfgs,
                build_cfgs,
                configuration=configuration,
                platform=platform,
            ):
                continue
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
        raw_bytes = read_bounded_bytes(xml_path, max_bytes=max_bytes)
    except FileSizeLimitError:
        raise
    except OSError:
        return _InheritedProps()
    try:
        root = parse_xml_bytes(raw_bytes, source=str(xml_path))
    except ValueError:
        return _InheritedProps()

    root_ns: str | None = None
    implicit_usings: bool | None = None
    is_test_proj: bool | None = None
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

    tfm_directives = _extract_tfm_directives(root)
    tfs = _apply_file_tfm_directives([], tfm_directives)
    kept_usings = tuple(dict.fromkeys(u for u in usings if u not in removed_usings))
    return _InheritedProps(
        root_namespace=root_ns,
        implicit_usings=implicit_usings,
        usings=kept_usings,
        target_frameworks=tuple(tfs),
        tfm_directives=tfm_directives,
        is_test_project=is_test_proj,
        package_references=tuple(dict.fromkeys(pkgs)),
    )


def _is_props_allowed(
    prop_file: Path,
    root_resolved: Path,
    allowed_props_files: PropsAllowFilter | None,
) -> bool:
    if allowed_props_files is None:
        return True
    if callable(allowed_props_files):
        return bool(allowed_props_files(prop_file))
    resolved = prop_file.resolve()
    try:
        rel_posix = resolved.relative_to(root_resolved).as_posix()
    except ValueError:
        rel_posix = ""
    for item in allowed_props_files:
        if isinstance(item, Path):
            if item == prop_file or item.resolve() == resolved:
                return True
        else:
            norm = to_posix_separators(str(item))
            if norm == rel_posix or norm == resolved.as_posix():
                return True
    return False


def _collect_inherited_props(
    proj_dir: Path,
    repo_root: Path,
    props_cache: dict[Path, _InheritedProps],
    *,
    allowed_props_files: PropsAllowFilter | None = None,
    max_bytes: int = DEFAULT_MAX_PROJECT_BYTES,
) -> _InheritedProps:
    """Walk from `repo_root` down to `proj_dir` accumulating `Directory.Build.props`."""
    chain: list[Path] = []
    curr = proj_dir.resolve()
    root_resolved = repo_root.resolve()
    while True:
        candidate = curr / "Directory.Build.props"
        if _is_contained_file(candidate, root_resolved) and _is_props_allowed(
            candidate, root_resolved, allowed_props_files
        ):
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
            props_cache[prop_file] = _extract_msbuild_xml_props(
                prop_file, max_bytes=max_bytes
            )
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
        merged_tfs = _apply_file_tfm_directives(merged_tfs, p.tfm_directives)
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
    load_props: bool = True,
    allowed_props_files: PropsAllowFilter | None = None,
) -> CSharpProjectInfo:
    """Parse a `.csproj` file (UTF-8 BOM safe, symlink-contained, bounded read) with `Directory.Build.props`.

    Child `<TargetFramework>` / `<TargetFrameworks>` declarations override inherited TFM(s)
    from `Directory.Build.props` per MSBuild semantics unless `$(TargetFramework)` /
    `$(TargetFrameworks)` is explicitly referenced. Pass `load_props=False` or an
    `allowed_props_files` predicate/collection to control `Directory.Build.props` loading.
    """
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

    inherited = (
        _collect_inherited_props(
            resolved_proj.parent,
            resolved_root,
            cache,
            allowed_props_files=allowed_props_files,
            max_bytes=max_bytes,
        )
        if load_props
        else _InheritedProps()
    )

    proj_name = resolved_proj.stem
    assembly_name = proj_name
    explicit_root_ns: str | None = None
    implicit_usings = inherited.implicit_usings or False
    is_test_project = inherited.is_test_project
    usings: list[str] = list(inherited.usings)
    removed_usings: set[str] = set()
    pkgs: list[str] = list(inherited.package_references)
    proj_refs: list[str] = []

    try:
        raw_proj_bytes = read_bounded_bytes(resolved_proj, max_bytes=max_bytes)
    except FileSizeLimitError:
        raise
    except OSError:
        raw_proj_bytes = b""

    if raw_proj_bytes:
        try:
            root = parse_xml_bytes(raw_proj_bytes, source=str(resolved_proj))
        except ValueError:
            root = ET.Element("Project")
    else:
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

    child_tfm_directives = _extract_tfm_directives(root)
    tfs = _apply_file_tfm_directives(list(inherited.target_frameworks), child_tfm_directives)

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
    load_props: bool = True,
    allowed_props_files: PropsAllowFilter | None = None,
    warnings_out: list[str] | None = None,
) -> tuple[tuple[str, ...], tuple[CSharpProjectInfo, ...]]:
    """Discover all `.sln`/`.slnx` solutions and `.csproj` projects inside `repo_root`.

    Skips symlinked directories and any files resolving outside `repo_root`.
    When `warnings_out` is provided, oversized `.csproj` / `Directory.Build.props` files
    exceeding `max_bytes` are skipped with an explicit structured warning instead of
    silently truncating; otherwise `FileSizeLimitError` is raised.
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
    projects: list[CSharpProjectInfo] = []
    for p in sorted(csproj_paths):
        try:
            projects.append(
                parse_csproj(
                    p,
                    resolved_root,
                    props_cache=props_cache,
                    max_bytes=max_bytes,
                    load_props=load_props,
                    allowed_props_files=allowed_props_files,
                )
            )
        except FileSizeLimitError as exc:
            if warnings_out is None:
                raise
            rel = p.resolve(strict=True).relative_to(resolved_root).as_posix()
            warnings_out.append(f"file_size_limit_exceeded: skipped {rel}: {exc}")
    return tuple(sorted(solutions)), tuple(projects)
