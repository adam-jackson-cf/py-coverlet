"""Mtime-deduplicated `TestResults/<guid>/` coverage artifact & `.runsettings` discovery."""

from __future__ import annotations

import os
import re
from pathlib import Path

from py_coverlet.xml_safety import FileSizeLimitError, read_xml_text

_GUID_DIR_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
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
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
    }
)
# Priority when multiple Coverlet formats exist in the same GUID run folder:
# prefer formats that retain exact per-branch offsets/paths over Cobertura/LCOV.
_ARTIFACT_PRIORITY: dict[str, int] = {
    "coverage.json": 0,
    "coverage.opencover.xml": 1,
    "coverage.cobertura.xml": 2,
    "cobertura.xml": 3,
    "opencover.xml": 4,
    "coverage.info": 5,
    "lcov.info": 6,
}
_KNOWN_ARTIFACT_NAMES: frozenset[str] = frozenset(_ARTIFACT_PRIORITY.keys())


def _is_known_artifact_name(filename: str) -> bool:
    low = filename.lower()
    return low in _KNOWN_ARTIFACT_NAMES or low.endswith(
        (".cobertura.xml", ".opencover.xml")
    )


def _priority_for_artifact(path: Path) -> int:
    low = path.name.lower()
    if low in _ARTIFACT_PRIORITY:
        return _ARTIFACT_PRIORITY[low]
    if low.endswith(".opencover.xml"):
        return 1
    if low.endswith(".cobertura.xml"):
        return 2
    return 10


def _safe_mtime_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _is_contained_regular_file(path: Path, resolved_root: Path) -> bool:
    """Return True iff `path` is a non-symlink regular file strictly inside `resolved_root`."""
    try:
        if path.is_symlink():
            return False
        resolved = path.resolve(strict=True)
    except OSError:
        return False
    return resolved.is_file() and resolved.is_relative_to(resolved_root)


def discover_test_results(
    repo_root: Path | str,
    *,
    prefer_format: str | None = None,
) -> list[Path]:
    """Discover Coverlet artifacts across a repository with mtime-latest GUID deduplication.

    For `<test-proj>/TestResults/<guid>/coverage.*`, selects ONLY the newest `<guid>`
    directory by mtime per `TestResults` parent (never alphabetically by GUID!), then
    picks one canonical artifact per run so multi-format runs are not double-counted.
    Symlinked directories and symlinked artifact files are skipped prior to priority/mtime
    ranking so external targets cannot be stat()'d or shadow real artifacts.
    """
    root = Path(repo_root).resolve()
    if not root.is_dir():
        return []

    # Map: test_results_dir -> guid_dir -> list[Path]
    guid_runs: dict[Path, dict[Path, list[Path]]] = {}
    standalone_artifacts: list[Path] = []

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d.lower() not in _SKIP_DIRS
            and not d.startswith(".repo-")
            and not (current / d).is_symlink()
        )
        artifacts_here = [
            current / fname
            for fname in sorted(filenames)
            if _is_known_artifact_name(fname)
            and _is_contained_regular_file(current / fname, root)
        ]
        if not artifacts_here:
            continue

        parent = current.parent
        if _GUID_DIR_RE.match(current.name) and parent.name.lower() == "testresults":
            guid_runs.setdefault(parent, {})[current] = artifacts_here
        else:
            # Keep standalone artifacts (e.g. coverage/coverage.cobertura.xml).
            standalone_artifacts.extend(artifacts_here)

    selected: list[Path] = []

    # 1. For each TestResults directory, select the newest GUID run by mtime!
    for tr_dir in sorted(guid_runs):
        runs = guid_runs[tr_dir]
        # Rank each GUID dir by max artifact mtime_ns (fallback to dir mtime_ns),
        # breaking exact ties deterministically by path.
        best_guid_dir = max(
            runs.keys(),
            key=lambda gdir: (
                max((_safe_mtime_ns(p) for p in runs[gdir]), default=_safe_mtime_ns(gdir)),
                gdir.as_posix(),
            ),
        )
        candidates = runs[best_guid_dir]
        selected.append(_pick_preferred_artifact(candidates, prefer_format))

    # 2. Group standalone artifacts by directory so multi-format output in one dir
    # isn't double-counted either.
    standalone_by_dir: dict[Path, list[Path]] = {}
    for path in standalone_artifacts:
        standalone_by_dir.setdefault(path.parent, []).append(path)

    for sdir in sorted(standalone_by_dir):
        selected.append(_pick_preferred_artifact(standalone_by_dir[sdir], prefer_format))

    return selected


def _pick_preferred_artifact(
    candidates: list[Path],
    prefer_format: str | None,
) -> Path:
    if prefer_format:
        pref = prefer_format.strip().lower()
        for cand in candidates:
            low = cand.name.lower()
            if pref == "cobertura" and "cobertura" in low:
                return cand
            if pref == "opencover" and "opencover" in low:
                return cand
            if pref in {"json", "coverlet-json"} and low.endswith(".json"):
                return cand
            if pref == "lcov" and low.endswith((".info", ".lcov")):
                return cand
    return min(candidates, key=lambda p: (_priority_for_artifact(p), p.name.lower()))


def discover_runsettings(
    repo_root: Path | str,
    *,
    warnings_out: list[str] | None = None,
) -> list[Path]:
    """Discover `.runsettings` files in a repo, prioritizing Coverlet XPlat configs."""
    root = Path(repo_root).resolve()
    if not root.is_dir():
        return []

    coverlet_configs: list[Path] = []
    other_configs: list[Path] = []

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d.lower() not in _SKIP_DIRS
            and not d.startswith(".repo-")
            and not (current / d).is_symlink()
        )
        for fname in sorted(filenames):
            if not fname.lower().endswith(".runsettings"):
                continue
            path = current / fname
            if not _is_contained_regular_file(path, root):
                continue
            try:
                text = read_xml_text(path)
            except FileSizeLimitError as exc:
                if warnings_out is not None:
                    rel = path.resolve(strict=True).relative_to(root).as_posix()
                    warnings_out.append(f"file_size_limit_exceeded: skipped {rel}: {exc}")
                continue
            lowered = text.lower()
            if "xplat code coverage" in lowered or "coverlet" in lowered:
                coverlet_configs.append(path)
            else:
                other_configs.append(path)

    return coverlet_configs + other_configs
