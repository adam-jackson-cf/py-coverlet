"""Tests for `TestResults/<guid>/` mtime-dedup discovery and multi-project merging."""

from __future__ import annotations

import os
from pathlib import Path

from py_coverlet import (
    CoverletSettings,
    discover_test_results,
    merge_reports,
    parse_coverage_file,
)


def _write_cobertura(path: Path, *, pkg: str, cls: str, filename: str, line_hits: dict[int, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines_xml = "\n".join(
        f'            <line number="{ln}" hits="{hits}" branch="False" />'
        for ln, hits in sorted(line_hits.items())
    )
    valid = len(line_hits)
    covered = sum(1 for h in line_hits.values() if h > 0)
    rate = f"{covered / valid:.4f}" if valid else "1"
    xml = f"""<?xml version="1.0" encoding="utf-8"?>
<coverage line-rate="{rate}" branch-rate="1" version="1.9" timestamp="1" lines-covered="{covered}" lines-valid="{valid}" branches-covered="0" branches-valid="0">
  <packages>
    <package name="{pkg}" line-rate="{rate}" branch-rate="1" complexity="1">
      <classes>
        <class name="{cls}" filename="{filename}" line-rate="{rate}" branch-rate="1" complexity="1">
          <methods>
            <method name="Run" signature="()" line-rate="{rate}" branch-rate="1" complexity="1">
              <lines>
{lines_xml}
              </lines>
            </method>
          </methods>
          <lines>
{lines_xml}
          </lines>
        </class>
      </classes>
    </package>
  </packages>
</coverage>
"""
    path.write_text(xml, encoding="utf-8")


def test_discover_test_results_selects_newest_guid_by_mtime_not_alphabetically(
    tmp_path: Path,
) -> None:
    """Stale GUID `ffffffff-...` must lose to newer GUID `00000001-...` by mtime!"""
    tr = tmp_path / "tests" / "App.UnitTests" / "TestResults"
    stale_guid = tr / "ffffffff-ffff-ffff-ffff-ffffffffffff" / "coverage.cobertura.xml"
    fresh_guid = tr / "00000001-0000-0000-0000-000000000001" / "coverage.cobertura.xml"

    _write_cobertura(stale_guid, pkg="App", cls="App.Svc", filename="src/App/Svc.cs", line_hits={10: 0, 11: 0})
    _write_cobertura(fresh_guid, pkg="App", cls="App.Svc", filename="src/App/Svc.cs", line_hits={10: 1, 11: 1})

    # Make stale_guid explicitly OLDER than fresh_guid despite alphabetically higher GUID
    os.utime(stale_guid, (1_700_000_000, 1_700_000_000))
    os.utime(fresh_guid, (1_800_000_000, 1_800_000_000))

    discovered = discover_test_results(tmp_path)
    assert discovered == [fresh_guid.resolve()]


def test_discover_and_merge_across_multiple_test_projects(tmp_path: Path) -> None:
    """Unions latest runs across multiple test projects in a solution without double-counting."""
    unit_tr = tmp_path / "tests" / "App.UnitTests" / "TestResults"
    int_tr = tmp_path / "tests" / "App.IntegrationTests" / "TestResults"

    # Unit tests cover line 10, miss line 11
    u_old = unit_tr / "eeeeeeee-0000-0000-0000-000000000000" / "coverage.cobertura.xml"
    u_new = unit_tr / "11111111-1111-1111-1111-111111111111" / "coverage.cobertura.xml"
    _write_cobertura(u_old, pkg="App", cls="App.Svc", filename="src/App/Svc.cs", line_hits={10: 0, 11: 0})
    _write_cobertura(u_new, pkg="App", cls="App.Svc", filename="src/App/Svc.cs", line_hits={10: 2, 11: 0})
    os.utime(u_old, (1_700_000_000, 1_700_000_000))
    os.utime(u_new, (1_800_000_000, 1_800_000_000))

    # Integration tests cover line 11, miss line 10
    i_new = int_tr / "22222222-2222-2222-2222-222222222222" / "coverage.cobertura.xml"
    _write_cobertura(i_new, pkg="App", cls="App.Svc", filename="src/App/Svc.cs", line_hits={10: 0, 11: 3})

    discovered = discover_test_results(tmp_path)
    assert len(discovered) == 2
    assert set(discovered) == {u_new.resolve(), i_new.resolve()}

    reports = [parse_coverage_file(p, repo_root=tmp_path) for p in discovered]
    merged = merge_reports(reports, settings=CoverletSettings(threshold=100.0, threshold_types=("line",)))
    assert merged.mode == "runtime"
    assert merged.summary.lines_covered == 2
    assert merged.summary.lines_valid == 2
    assert merged.summary.line_pct == 100.0
    assert merged.files["src/App/Svc.cs"].lines == {10: 2, 11: 3}
    assert merged.threshold_result is not None
    assert merged.threshold_result.passed is True


def test_discover_deduplicates_multi_format_same_guid_run(tmp_path: Path) -> None:
    """When one GUID run emits Cobertura + JSON, only one canonical artifact is selected."""
    gdir = tmp_path / "tests" / "T" / "TestResults" / "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    _write_cobertura(gdir / "coverage.cobertura.xml", pkg="App", cls="App.C", filename="C.cs", line_hits={1: 1})
    (gdir / "coverage.json").write_text('{"App.dll": {"C.cs": {"App.C": {"M()": {"Lines": {"1": 1}, "Branches": []}}}}}', encoding="utf-8")

    discovered = discover_test_results(tmp_path)
    assert len(discovered) == 1
    assert discovered[0].name == "coverage.json"

    pref_cob = discover_test_results(tmp_path, prefer_format="cobertura")
    assert len(pref_cob) == 1
    assert pref_cob[0].name == "coverage.cobertura.xml"
