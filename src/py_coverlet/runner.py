"""Opt-in runtime coverage collection via `dotnet test --collect:"XPlat Code Coverage"`."""

from __future__ import annotations

import math
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path

from py_coverlet.discovery import discover_test_results
from py_coverlet.merge import merge_reports
from py_coverlet.models import CoverageReport, CoverletSettings
from py_coverlet.parsers import parse_coverage_file, parse_runsettings

DEFAULT_TEST_TIMEOUT_SECONDS: float = 300.0


def _resolve_dotnet_executable(dotnet_executable: str | None) -> str | None:
    if dotnet_executable:
        candidate = Path(dotnet_executable)
        if candidate.is_file():
            return str(candidate)
        return shutil.which(dotnet_executable)
    return shutil.which("dotnet")


def _compact_error_tail(stderr: str, stdout: str, max_chars: int = 300) -> str:
    combined = (stderr or "").strip() or (stdout or "").strip()
    if not combined:
        return ""
    lines = [ln.strip() for ln in combined.splitlines() if ln.strip()]
    tail = " | ".join(lines[-3:])
    if len(tail) > max_chars:
        return tail[-max_chars:]
    return tail


def collect_coverage(
    repo_root: Path | str,
    *,
    runsettings: Path | str | None = None,
    settings: CoverletSettings | None = None,
    timeout_seconds: float = DEFAULT_TEST_TIMEOUT_SECONDS,
    dotnet_executable: str | None = None,
    target: Path | str | None = None,
    extra_args: Sequence[str] = (),
    known_files: set[str] | None = None,
) -> CoverageReport:
    """Opt-in runtime Coverlet collector invoking `dotnet test --collect:"XPlat Code Coverage"`.

    Writes test attachments strictly into a temporary `--results-directory` outside
    `repo_root` so the target repository is never polluted with `TestResults/` files.
    Fails closed with structured `warnings` and `mode="unmeasured"` whenever `dotnet`
    is missing, times out, exits non-zero, or emits no coverage artifacts (never
    fabricating static coverage percentages).
    """
    root = Path(repo_root).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Repository root does not exist: {root}")

    effective_settings = settings
    resolved_runsettings: Path | None = None
    if runsettings is not None:
        resolved_runsettings = Path(runsettings).resolve()
        if effective_settings is None and resolved_runsettings.is_file():
            effective_settings = parse_runsettings(resolved_runsettings)

    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        return CoverageReport(
            mode="unmeasured",
            source_format="unmeasured",
            settings=effective_settings,
            warnings=(
                f"dotnet_test_invalid_timeout: timeout_seconds must be a positive finite number, got {timeout_seconds!r}",
            ),
        )

    dotnet_bin = _resolve_dotnet_executable(dotnet_executable)
    if dotnet_bin is None:
        requested = dotnet_executable or "dotnet"
        return CoverageReport(
            mode="unmeasured",
            source_format="unmeasured",
            settings=effective_settings,
            warnings=(
                f"dotnet_not_found: '{requested}' executable was not found; skipping runtime coverage collection",
            ),
        )

    with tempfile.TemporaryDirectory(prefix="py-coverlet-results-") as tmp_dir:
        results_dir = Path(tmp_dir)
        cmd: list[str] = [dotnet_bin, "test"]
        if target is not None:
            cmd.append(str(target))
        cmd.extend(
            [
                "--collect:XPlat Code Coverage",
                "--results-directory",
                str(results_dir),
            ]
        )
        if resolved_runsettings is not None:
            cmd.extend(["--settings", str(resolved_runsettings)])
        if extra_args:
            cmd.extend(extra_args)

        try:
            proc = subprocess.run(
                cmd,
                cwd=root,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return CoverageReport(
                mode="unmeasured",
                source_format="unmeasured",
                settings=effective_settings,
                warnings=(
                    f"dotnet_test_timeout: dotnet test timed out after {timeout_seconds:g}s",
                ),
            )
        except OSError as exc:
            return CoverageReport(
                mode="unmeasured",
                source_format="unmeasured",
                settings=effective_settings,
                warnings=(
                    f"dotnet_test_exec_error: failed to execute '{dotnet_bin}': {exc}",
                ),
            )

        if proc.returncode != 0:
            detail = _compact_error_tail(proc.stderr, proc.stdout)
            msg = f"dotnet_test_failed: dotnet test exited with code {proc.returncode}"
            if detail:
                msg = f"{msg}: {detail}"
            return CoverageReport(
                mode="unmeasured",
                source_format="unmeasured",
                settings=effective_settings,
                warnings=(msg,),
            )

        discovered = discover_test_results(results_dir)
        if not discovered:
            return CoverageReport(
                mode="unmeasured",
                source_format="unmeasured",
                settings=effective_settings,
                warnings=(
                    "dotnet_test_no_artifacts: dotnet test succeeded but produced no Coverlet coverage artifacts (ensure coverlet.collector is referenced)",
                ),
            )

        parsed_reports = [
            parse_coverage_file(ap, repo_root=root, known_files=known_files)
            for ap in discovered
        ]
        merged = merge_reports(
            parsed_reports,
            settings=effective_settings,
            repo_root=root,
        )
        # Replace ephemeral temp-dir artifact paths with stable markers before temp cleanup.
        merged.artifacts = tuple(f"<dotnet test>/{ap.name}" for ap in discovered)
        return merged
