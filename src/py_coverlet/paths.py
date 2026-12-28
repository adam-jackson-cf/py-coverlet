"""Cross-platform path normalization for Coverlet, Windows, SourceLink, and CI paths."""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:/")
_DETERMINISTIC_PREFIX_RE = re.compile(r"^/_[0-9]*/")
_CI_PREFIX_PATTERNS: tuple[re.Pattern[str], ...] = (
    # GitHub Actions: /github/workspace/... or /home/runner/work/<repo>/<repo>/...
    re.compile(r"^/github/workspace/"),
    re.compile(r"^/home/runner/work/[^/]+/[^/]+/"),
    re.compile(r"^/Users/runner/work/[^/]+/[^/]+/"),
    re.compile(r"^[A-Za-z]:/a/[^/]+/[^/]+/"),
    # Azure Pipelines: /__w/1/s/... or D:/a/1/s/...
    re.compile(r"^/__w/\d+/s/"),
    re.compile(r"^[A-Za-z]:/a/\d+/s/"),
    # GitLab CI: /builds/<group>/<project>/...
    re.compile(r"^/builds/[^/]+/[^/]+/"),
    # Jenkins / TeamCity / Docker common roots
    re.compile(r"^/workspace/"),
    re.compile(r"^/app/"),
    re.compile(r"^/src/"),
)


def to_posix_separators(raw: str) -> str:
    """Convert backslashes to forward slashes and strip redundant leading `./`."""
    cleaned = raw.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def join_source_and_filename(sources: Iterable[str], filename: str) -> str:
    """Combine Cobertura `<source>` prefix with a `<class filename=...>` when relative."""
    norm_file = to_posix_separators(filename)
    if not norm_file:
        return ""
    if norm_file.startswith("/") or _DRIVE_PREFIX_RE.match(norm_file):
        return norm_file
    for src in sources:
        raw_src = to_posix_separators(src)
        if not raw_src:
            continue
        if raw_src == "/":
            return f"/{norm_file.lstrip('/')}"
        norm_src = raw_src.rstrip("/")
        if not norm_src:
            return f"/{norm_file.lstrip('/')}"
        return f"{norm_src}/{norm_file.lstrip('/')}"
    return norm_file


def _collapse_posix(path_str: str) -> str:
    """Collapse `.` and `..` segments safely without filesystem calls."""
    is_abs = path_str.startswith("/")
    drive = ""
    rest = path_str
    if _DRIVE_PREFIX_RE.match(rest):
        drive = rest[:2]
        rest = rest[2:]
        is_abs = rest.startswith("/")
    parts: list[str] = []
    for part in rest.split("/"):
        if not part or part == ".":
            continue
        if part == "..":
            if parts and parts[-1] != "..":
                parts.pop()
            elif not is_abs:
                parts.append("..")
        else:
            parts.append(part)
    joined = "/".join(parts)
    if drive:
        return f"{drive}/{joined}" if is_abs else f"{drive}{joined}"
    return f"/{joined}" if is_abs else joined


def _tail_match_repo_file(
    candidate: str,
    repo_root: Path,
    known_files: set[str] | None,
) -> str | None:
    """Match a CI/foreign absolute path against files actually inside `repo_root`.

    Never probes paths containing `..` or resolving outside `repo_root`.
    """
    parts = [p for p in candidate.strip("/").split("/") if p and p != "."]
    if not parts:
        return None
    # Never include any `..` traversal component in probed suffixes.
    start_idx = 0
    for idx, part in enumerate(parts):
        if part == "..":
            start_idx = idx + 1
    if start_idx >= len(parts):
        return None
    safe_parts = parts[start_idx:]

    if known_files is not None:
        # Try longest suffix first (most specific path match).
        for idx in range(len(safe_parts)):
            suffix = "/".join(safe_parts[idx:])
            if suffix in known_files:
                return suffix
        # Case-insensitive fallback (Windows artifacts on POSIX hosts).
        lower_map = {p.lower(): p for p in known_files}
        for idx in range(len(safe_parts)):
            suffix_lower = "/".join(safe_parts[idx:]).lower()
            if suffix_lower in lower_map:
                return lower_map[suffix_lower]
        return None

    resolved_root = repo_root.resolve()
    for idx in range(len(safe_parts)):
        suffix = "/".join(safe_parts[idx:])
        probe = repo_root / PurePosixPath(suffix)
        try:
            if probe.is_symlink():
                continue
            resolved_probe = probe.resolve(strict=True)
        except OSError:
            continue
        if resolved_probe.is_file() and resolved_probe.is_relative_to(resolved_root):
            return suffix
    return None


def normalize_coverage_path(
    raw_path: str,
    *,
    sources: Iterable[str] = (),
    repo_root: Path | None = None,
    known_files: set[str] | None = None,
) -> str:
    """Normalize any Coverlet/Windows/CI/SourceLink path to a clean repo-relative POSIX path."""
    if not raw_path or not raw_path.strip():
        return ""

    combined = join_source_and_filename(sources, raw_path)
    collapsed = _collapse_posix(combined)

    # 1. Strip deterministic SourceLink /_/ or /_1/ prefixes.
    if _DETERMINISTIC_PREFIX_RE.match(collapsed):
        stripped = _DETERMINISTIC_PREFIX_RE.sub("", collapsed, count=1)
        if repo_root is not None:
            matched = _tail_match_repo_file(stripped, repo_root, known_files)
            if matched is not None:
                return matched
        return stripped.lstrip("/")

    # 2. Direct containment check against repo_root (exact & resolved).
    if repo_root is not None:
        root_posix = _collapse_posix(to_posix_separators(str(repo_root))).rstrip("/")
        resolved_posix = _collapse_posix(
            to_posix_separators(str(repo_root.resolve()))
        ).rstrip("/")
        for prefix in (root_posix, resolved_posix):
            if not prefix:
                continue
            if collapsed == prefix:
                return ""
            if collapsed.startswith(f"{prefix}/"):
                return collapsed[len(prefix) + 1 :]
            if collapsed.lower().startswith(f"{prefix.lower()}/"):
                return collapsed[len(prefix) + 1 :]

    # 3. Known CI / Docker workspace prefixes.
    for pattern in _CI_PREFIX_PATTERNS:
        if pattern.match(collapsed):
            stripped = pattern.sub("", collapsed, count=1).lstrip("/")
            if repo_root is not None:
                matched = _tail_match_repo_file(stripped, repo_root, known_files)
                if matched is not None:
                    return matched
            return stripped

    # 4. Tail-match against actual repo files if repo_root is provided.
    if repo_root is not None:
        matched = _tail_match_repo_file(collapsed, repo_root, known_files)
        if matched is not None:
            return matched

    # 5. Strip Windows drive letter (e.g. C:/repo/src/Foo.cs -> repo/src/Foo.cs) or leading UNC `//host/share/`.
    if _DRIVE_PREFIX_RE.match(collapsed):
        return _DRIVE_PREFIX_RE.sub("", collapsed, count=1).lstrip("/")
    if collapsed.startswith("//"):
        parts = collapsed.lstrip("/").split("/")
        if len(parts) > 2:
            return "/".join(parts[2:])
    return collapsed.lstrip("/") if collapsed.startswith("/") and repo_root is not None else collapsed
