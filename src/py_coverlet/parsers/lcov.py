"""LCOV (`coverage.info`) parser matching Coverlet's LCOV output."""

from __future__ import annotations

from pathlib import Path

from py_coverlet.models import (
    BranchPoint,
    CoverageReport,
    FileCoverage,
    MethodCoverage,
    ModuleCoverage,
)
from py_coverlet.paths import normalize_coverage_path


def _parse_int(value: str, default: int = 0) -> int:
    try:
        return int(value.strip())
    except (ValueError, OverflowError):
        return default


def parse_lcov_text(
    lcov_text: str,
    *,
    source_name: str = "<memory>",
    module_name: str = "default",
    repo_root: Path | None = None,
    known_files: set[str] | None = None,
) -> CoverageReport:
    """Parse LCOV text into a `CoverageReport`."""
    module = ModuleCoverage(name=module_name)
    current_file: FileCoverage | None = None
    fn_hits: dict[str, int] = {}

    def _flush_file() -> None:
        nonlocal current_file, fn_hits
        if current_file is None:
            return
        for fname, hits in fn_hits.items():
            if fname in current_file.methods:
                existing = current_file.methods[fname]
                existing.visited_override = bool(existing.visited_override) or (hits > 0)
            else:
                current_file.methods[fname] = MethodCoverage(
                    name=fname,
                    visited_override=(hits > 0),
                )
        current_file = None
        fn_hits = {}

    for raw_line in lcov_text.lstrip("\ufeff").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line == "end_of_record":
            _flush_file()
            continue
        if ":" not in line:
            continue
        prefix, payload = line.split(":", 1)

        if prefix == "SF":
            _flush_file()
            raw_path = payload.strip()
            norm_path = normalize_coverage_path(
                raw_path,
                repo_root=repo_root,
                known_files=known_files,
            )
            if not norm_path:
                norm_path = raw_path
            current_file = module.files.setdefault(
                norm_path,
                FileCoverage(path=norm_path, original_path=raw_path),
            )
            fn_hits = {}
        elif current_file is None:
            continue
        elif prefix == "DA":
            parts = payload.split(",")
            if len(parts) >= 2:
                ln = _parse_int(parts[0], 0)
                hits = _parse_int(parts[1], -1)
                if ln >= 1 and hits >= 0:
                    current_file.lines[ln] = current_file.lines.get(ln, 0) + hits
        elif prefix == "BRDA":
            parts = payload.split(",")
            if len(parts) >= 4:
                ln = _parse_int(parts[0], 0)
                block = _parse_int(parts[1], 0)
                branch_idx = _parse_int(parts[2], 0)
                taken_raw = parts[3].strip()
                hits = 0 if taken_raw in {"-", ""} else _parse_int(taken_raw, -1)
                if ln >= 1 and hits >= 0:
                    current_file.branches.append(
                        BranchPoint(
                            line=ln,
                            offset=block,
                            path=branch_idx,
                            hits=hits,
                        )
                    )
        elif prefix == "FN":
            parts = payload.split(",", 1)
            if len(parts) == 2:
                fname = parts[1].strip()
                if fname and fname not in fn_hits:
                    fn_hits[fname] = 0
        elif prefix == "FNDA":
            parts = payload.split(",", 1)
            if len(parts) == 2:
                hits = _parse_int(parts[0], -1)
                fname = parts[1].strip()
                if fname and hits >= 0:
                    fn_hits[fname] = fn_hits.get(fname, 0) + hits

    _flush_file()

    modules: dict[str, ModuleCoverage] = {module_name: module} if module.files else {}
    return CoverageReport(
        mode="runtime",
        source_format="lcov",
        modules=modules,
        artifacts=(source_name,) if source_name != "<memory>" else (),
    )


def parse_lcov(
    path: Path | str,
    *,
    module_name: str = "default",
    repo_root: Path | None = None,
    known_files: set[str] | None = None,
) -> CoverageReport:
    """Parse an LCOV file (`coverage.info`) into a `CoverageReport`."""
    file_path = Path(path)
    text = file_path.read_text(encoding="utf-8-sig", errors="replace")
    return parse_lcov_text(
        text,
        source_name=str(file_path),
        module_name=module_name,
        repo_root=repo_root,
        known_files=known_files,
    )
