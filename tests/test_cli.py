"""Tests for the zero-dependency `py-coverlet` CLI (`report`, `merge`, `check`, `analyze`)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from py_coverlet.cli import main

FIXTURES = Path(__file__).parent / "fixtures"


def test_cli_report_table_and_json(capsys: object) -> None:
    rc = main(["report", str(FIXTURES / "coverage.json"), "--format", "json"])
    assert rc == 0
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    data = json.loads(captured.out)
    assert data["mode"] == "runtime"
    assert data["summary"]["line_pct"] == 72.72
    assert data["summary"]["branch_pct"] == 75.0
    assert data["summary"]["method_pct"] == 66.66


def test_cli_merge_writes_cobertura_xml(tmp_path: Path) -> None:
    out_xml = tmp_path / "merged.cobertura.xml"
    rc = main(
        [
            "merge",
            str(FIXTURES / "coverage.cobertura.xml"),
            str(FIXTURES / "coverage.opencover.xml"),
            "--format",
            "cobertura",
            "-o",
            str(out_xml),
        ]
    )
    assert rc == 0
    assert out_xml.is_file()
    content = out_xml.read_text(encoding="utf-8")
    assert "<coverage" in content
    assert 'lines-covered="8"' in content


def test_cli_check_exit_codes(capsys: object) -> None:
    rc_pass = main(
        [
            "check",
            str(FIXTURES / "coverage.json"),
            "--threshold",
            "60",
            "--threshold-type",
            "line,branch,method",
            "--threshold-stat",
            "minimum",
        ]
    )
    assert rc_pass == 0
    _ = capsys.readouterr()  # type: ignore[attr-defined]

    rc_fail = main(
        [
            "check",
            str(FIXTURES / "coverage.json"),
            "--threshold",
            "80",
            "--threshold-type",
            "line",
            "--threshold-stat",
            "total",
        ]
    )
    assert rc_fail == 1
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert "Threshold failed" in captured.err


def test_cli_analyze_and_missing_path(tmp_path: Path, capsys: object) -> None:
    (tmp_path / "App.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup></Project>',
        encoding="utf-8",
    )
    (tmp_path / "Program.cs").write_text(
        "namespace App;\npublic class Program { public static int Run() { return 42; } }\n",
        encoding="utf-8",
    )
    rc = main(["analyze", str(tmp_path), "--format", "enaible"])
    assert rc == 0
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    data = json.loads(captured.out)
    assert data["mode"] == "unmeasured"
    assert data["summary"]["line_pct"] is None

    rc_err = main(["report", str(tmp_path / "does-not-exist.xml")])
    assert rc_err == 2


def test_python_m_py_coverlet_version() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "py_coverlet", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "py-coverlet" in proc.stdout
