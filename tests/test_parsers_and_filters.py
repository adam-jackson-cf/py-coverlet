"""Unit and golden-fixture parity tests for parsers, path normalization, filters, and serializers."""

from __future__ import annotations

from pathlib import Path

import pytest

import py_coverlet
from py_coverlet import (
    CoverletSettings,
    UnsafeXmlError,
    apply_settings,
    evaluate_thresholds,
    matches_coverlet_filter,
    matches_file_glob,
    normalize_coverage_path,
    parse_cobertura,
    parse_cobertura_xml,
    parse_coverage_file,
    parse_coverlet_json,
    parse_lcov,
    parse_opencover,
    parse_opencover_xml,
    parse_runsettings,
    parse_runsettings_xml,
    to_cobertura_xml,
    to_enaible_json,
)

FIXTURES = Path(__file__).parent / "fixtures"


def test_golden_four_format_exact_counter_parity() -> None:
    """All 4 authentic Coverlet 6.0.4 formats produce identical 0.00pp counters."""
    cobertura = parse_cobertura(FIXTURES / "coverage.cobertura.xml")
    opencover = parse_opencover(FIXTURES / "coverage.opencover.xml")
    cjson = parse_coverlet_json(FIXTURES / "coverage.json")
    lcov = parse_lcov(FIXTURES / "coverage.info")

    for rep in (cobertura, opencover, cjson, lcov):
        assert rep.mode == "runtime"
        s = rep.summary
        assert (s.lines_covered, s.lines_valid) == (8, 11)
        assert (s.branches_covered, s.branches_valid) == (3, 4)
        assert (s.methods_covered, s.methods_valid) == (2, 3)
        assert s.line_pct == 72.72
        assert s.branch_pct == 75.0
        assert s.method_pct == 66.66
        assert "sample-repo/Lib/Calculator.cs" in rep.files

    # Auto-detection matches explicit parsers
    for fname in (
        "coverage.cobertura.xml",
        "coverage.opencover.xml",
        "coverage.json",
        "coverage.info",
    ):
        detected = parse_coverage_file(FIXTURES / fname)
        assert detected.summary == cobertura.summary


def test_cobertura_disambiguates_overloaded_conversion_operators() -> None:
    """Distinct `<method>` elements sharing `(name, signature)` (e.g. `op_Explicit`) are preserved."""
    xml = """<?xml version="1.0" encoding="utf-8"?>
<coverage line-rate="0.5" branch-rate="1" version="1.9" timestamp="1">
  <packages>
    <package name="Demo" line-rate="0.5" branch-rate="1" complexity="2">
      <classes>
        <class name="Demo.Token" filename="src/Token.cs" line-rate="0.5" branch-rate="1" complexity="2">
          <methods>
            <method name="op_Explicit" signature="(Demo.Token)" line-rate="1" branch-rate="1" complexity="1">
              <lines><line number="10" hits="1" branch="False" /></lines>
            </method>
            <method name="op_Explicit" signature="(Demo.Token)" line-rate="0" branch-rate="1" complexity="1">
              <lines><line number="20" hits="0" branch="False" /></lines>
            </method>
          </methods>
          <lines>
            <line number="10" hits="1" branch="False" />
            <line number="20" hits="0" branch="False" />
          </lines>
        </class>
      </classes>
    </package>
  </packages>
</coverage>
"""
    rep = parse_cobertura_xml(xml)
    assert rep.summary.methods_valid == 2
    assert rep.summary.methods_covered == 1
    assert rep.summary.method_pct == 50.0


def test_xml_entity_safety_blocks_xxe_and_dtd() -> None:
    """Entity-safe parsers refuse DOCTYPE / ENTITY declarations in all XML formats."""
    xxe_cobertura = (
        '<?xml version="1.0"?>'
        '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        '<coverage><packages/></coverage>'
    )
    with pytest.raises(UnsafeXmlError):
        parse_cobertura_xml(xxe_cobertura)

    xxe_opencover = (
        '<?xml version="1.0"?>'
        '<!DOCTYPE foo [<!ENTITY xxe "boom">]>'
        '<CoverageSession><Modules/></CoverageSession>'
    )
    with pytest.raises(UnsafeXmlError):
        parse_opencover_xml(xxe_opencover)

    xxe_runsettings = (
        '<?xml version="1.0"?>'
        '<!DOCTYPE RunSettings [<!ENTITY x "y">]>'
        '<RunSettings/>'
    )
    with pytest.raises(UnsafeXmlError):
        parse_runsettings_xml(xxe_runsettings)


def test_jellyfin_coverlet_runsettings_fixture() -> None:
    """Authentic jellyfin `coverletArgs.runsettings` parses completely and accurately."""
    settings = parse_runsettings(FIXTURES / "jellyfin.coverletArgs.runsettings")
    assert settings.formats == ("cobertura",)
    assert settings.exclude == (
        "[coverlet.*.tests?]*",
        "[*]Coverlet.Core*",
        "[*]Moq*",
    )
    assert "Obsolete" in settings.exclude_by_attribute
    assert "GeneratedCode" in settings.exclude_by_attribute
    assert "CompilerGenerated" in settings.exclude_by_attribute
    assert "ExcludeFromCodeCoverage" in settings.exclude_by_attribute
    assert settings.skip_auto_props is True
    assert settings.single_hit is False
    assert settings.use_source_link is False
    assert settings.include_test_assembly is False


def test_path_normalization_windows_ci_sourcelink(tmp_path: Path) -> None:
    """Normalizes Windows backslashes, drive letters, deterministic `/_/`, and CI paths."""
    src_file = tmp_path / "src" / "Core" / "Service.cs"
    src_file.parent.mkdir(parents=True)
    src_file.write_text("namespace Core; class Service {}\n", encoding="utf-8")

    assert (
        normalize_coverage_path(r"C:\agent\_work\1\s\src\Core\Service.cs", repo_root=tmp_path)
        == "src/Core/Service.cs"
    )
    assert (
        normalize_coverage_path("/_/src/Core/Service.cs", repo_root=tmp_path)
        == "src/Core/Service.cs"
    )
    assert (
        normalize_coverage_path("/github/workspace/src/Core/Service.cs", repo_root=tmp_path)
        == "src/Core/Service.cs"
    )
    assert (
        normalize_coverage_path("/__w/1/s/src/Core/Service.cs", repo_root=tmp_path)
        == "src/Core/Service.cs"
    )
    assert normalize_coverage_path(r"D:\repo\Lib\Foo.cs") == "repo/Lib/Foo.cs"
    assert normalize_coverage_path("/_/Lib/Foo.cs") == "Lib/Foo.cs"


def test_coverlet_filter_engine_and_skip_auto_props(tmp_path: Path) -> None:
    """`[Assembly]Type`, `ExcludeByFile`, `ExcludeByAttribute`, `SkipAutoProps`, `SingleHit`."""
    assert matches_coverlet_filter("coverlet.core.tests", "Any.Type", "[coverlet.*.tests?]*")
    assert matches_coverlet_filter("Lib", "Moq.Mock", "[*]Moq*")
    assert not matches_coverlet_filter("Lib", "SampleLib.Calculator", "[*]Moq*")
    assert matches_file_glob("src/Migrations/001_Init.cs", "", "**/Migrations/**")
    assert matches_file_glob("src/Gen.g.cs", "", "*.g.cs")

    rep = parse_coverlet_json(FIXTURES / "coverage.json")

    # SkipAutoProps drops `get_Name()` (line 7, 1 covered line, 1 covered method)
    no_auto = apply_settings(rep, CoverletSettings(skip_auto_props=True))
    assert (no_auto.summary.lines_covered, no_auto.summary.lines_valid) == (7, 10)
    assert (no_auto.summary.methods_covered, no_auto.summary.methods_valid) == (1, 2)

    # Exclude specific class `[Lib]SampleLib.UnusedHelper`
    no_unused = apply_settings(
        rep, CoverletSettings(exclude=("[Lib]SampleLib.UnusedHelper",))
    )
    assert (no_unused.summary.lines_covered, no_unused.summary.lines_valid) == (8, 10)
    assert no_unused.summary.line_pct == 80.0

    # SingleHit caps hit counts to 1
    single = apply_settings(rep, CoverletSettings(single_hit=True))
    calc_file = next(iter(single.files.values()))
    assert all(h in {0, 1} for h in calc_file.lines.values())

    # ExcludeByAttribute reads UTF-8 BOM C# source and drops decorated type/method
    src_file = tmp_path / "sample-repo" / "Lib" / "Calculator.cs"
    src_file.parent.mkdir(parents=True)
    src_file.write_bytes(
        b"\xef\xbb\xbfnamespace SampleLib;\n"
        b"[Obsolete]\npublic class UnusedHelper { public int NeverCalled(int a) => a + 1; }\n"
    )
    no_obsolete = apply_settings(
        rep,
        CoverletSettings(exclude_by_attribute=("Obsolete",)),
        repo_root=tmp_path,
    )
    assert no_obsolete.summary.lines_valid == 10


def test_threshold_gates_minimum_total_average() -> None:
    """Evaluates Coverlet thresholds across line/branch/method and minimum/total/average."""
    rep = parse_coverlet_json(FIXTURES / "coverage.json")  # 72.72 / 75.00 / 66.66

    res_pass = evaluate_thresholds(
        rep,
        CoverletSettings(
            threshold=65.0,
            threshold_types=("line", "branch", "method"),
            threshold_stat="minimum",
        ),
    )
    assert res_pass.passed is True
    assert res_pass.failures == ()

    res_fail = evaluate_thresholds(
        rep,
        CoverletSettings(
            threshold=74.0,
            threshold_types=("line", "branch", "method"),
            threshold_stat="total",
        ),
    )
    assert res_fail.passed is False
    failed_metrics = {f.metric for f in res_fail.failures}
    assert failed_metrics == {"line", "method"}

    res_avg = evaluate_thresholds(
        rep,
        CoverletSettings(
            threshold_by_type={"line": 70.0, "branch": 75.0, "method": 70.0},
            threshold_stat="average",
        ),
    )
    assert res_avg.passed is False
    assert [f.metric for f in res_avg.failures] == ["method"]


def test_cobertura_roundtrip_and_enaible_json_epistemic_guarantees() -> None:
    """Cobertura serialization roundtrips cleanly; unmeasured mode never fabricates `%`."""
    rep = parse_coverlet_json(FIXTURES / "coverage.json")
    xml_out = to_cobertura_xml(rep)
    roundtripped = parse_cobertura_xml(xml_out)
    assert roundtripped.summary == rep.summary

    payload = to_enaible_json(rep)
    assert payload["schema_version"] == "1.0"
    assert payload["mode"] == "runtime"
    assert payload["summary"]["line_pct"] == 72.72
    assert payload["files"][0]["status"] == "measured"

    unmeasured = py_coverlet.CoverageReport(mode="unmeasured", source_format="unmeasured")
    unm_payload = to_enaible_json(unmeasured)
    assert unm_payload["mode"] == "unmeasured"
    assert unm_payload["summary"]["line_pct"] is None
    assert unm_payload["summary"]["branch_pct"] is None
    assert unm_payload["summary"]["method_pct"] is None
