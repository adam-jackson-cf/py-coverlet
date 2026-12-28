"""Regression tests for v0.1.1 security, strict parsing, UTF-16 XML, and symlink hardening."""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from py_coverlet import (
    UnsafeXmlError,
    discover_runsettings,
    discover_test_results,
    normalize_coverage_path,
    parse_cobertura,
    parse_cobertura_xml,
    parse_coverage_file,
    parse_coverlet_json_text,
    parse_lcov_text,
    parse_opencover,
    parse_opencover_xml,
    parse_runsettings,
    parse_runsettings_xml,
)
from py_coverlet.xml_safety import _parse_with_hardened_expat, parse_xml_bytes


def test_overflow_and_non_finite_values_never_crash() -> None:
    """Guard OverflowError and NaN/Infinity across Cobertura, OpenCover, JSON, and RunSettings."""
    cob_xml = """<?xml version="1.0" encoding="utf-8"?>
<coverage line-rate="1" branch-rate="1" version="1.9" timestamp="inf">
  <packages>
    <package name="Demo" line-rate="1" branch-rate="1" complexity="1e400">
      <classes>
        <class name="Demo.C" filename="C.cs" line-rate="1" branch-rate="1" complexity="inf">
          <methods>
            <method name="M" signature="()" line-rate="1" branch-rate="1" complexity="nan">
              <lines>
                <line number="inf" hits="1" branch="False" />
                <line number="nan" hits="1" branch="False" />
                <line number="5" hits="inf" branch="False" />
                <line number="6" hits="1e400" branch="False" />
                <line number="7" hits="nan" branch="False" />
                <line number="10" hits="2" branch="False" />
              </lines>
            </method>
          </methods>
          <lines>
            <line number="inf" hits="1" branch="False" />
            <line number="5" hits="inf" branch="False" />
            <line number="10" hits="2" branch="False" />
          </lines>
        </class>
      </classes>
    </package>
  </packages>
</coverage>
"""
    cob = parse_cobertura_xml(cob_xml)
    assert cob.files["C.cs"].lines == {10: 2}
    assert cob.timestamp is None or cob.timestamp == 0

    oc_xml = """<?xml version="1.0" encoding="utf-8"?>
<CoverageSession>
  <Modules>
    <Module>
      <ModuleName>Demo</ModuleName>
      <Files><File uid="1" fullPath="C.cs" /></Files>
      <Classes>
        <Class>
          <FullName>Demo.C</FullName>
          <Methods>
            <Method cyclomaticComplexity="inf">
              <Name>System.Void Demo.C::M()</Name>
              <FileRef uid="1" />
              <SequencePoints>
                <SequencePoint vc="inf" sl="5" fileid="1" />
                <SequencePoint vc="nan" sl="6" fileid="1" />
                <SequencePoint vc="1" sl="inf" fileid="1" />
                <SequencePoint vc="3" sl="10" fileid="1" />
              </SequencePoints>
              <BranchPoints>
                <BranchPoint vc="inf" sl="10" offset="inf" offsetend="1e400" path="0" ordinal="0" fileid="1" />
                <BranchPoint vc="1" sl="10" offset="1" offsetend="2" path="0" ordinal="0" fileid="1" />
              </BranchPoints>
            </Method>
          </Methods>
        </Class>
      </Classes>
    </Module>
  </Modules>
</CoverageSession>
"""
    oc = parse_opencover_xml(oc_xml)
    assert oc.files["C.cs"].lines == {10: 3}
    assert len(oc.files["C.cs"].branches) == 1
    assert oc.files["C.cs"].branches[0].hits == 1

    # Python's json.loads accepts Infinity / -Infinity / NaN by default!
    json_payload = """{
      "Demo.dll": {
        "C.cs": {
          "Demo.C": {
            "System.Void Demo.C::M()": {
              "Lines": {
                "5": Infinity,
                "6": -Infinity,
                "7": NaN,
                "10": 4
              },
              "Branches": [
                {"Line": 10, "Offset": 1, "EndOffset": 2, "Path": 0, "Ordinal": 0, "Hits": Infinity},
                {"Line": NaN, "Offset": 1, "EndOffset": 2, "Path": 0, "Ordinal": 0, "Hits": 1},
                {"Line": 10, "Offset": 1, "EndOffset": 2, "Path": 0, "Ordinal": 0, "Hits": 2}
              ]
            }
          }
        }
      }
    }"""
    cjson = parse_coverlet_json_text(json_payload)
    assert cjson.files["C.cs"].lines == {10: 4}
    assert len(cjson.files["C.cs"].branches) == 1
    assert cjson.files["C.cs"].branches[0].hits == 2

    rs = parse_runsettings_xml(
        """<RunSettings><DataCollectionRunSettings><DataCollectors>
        <DataCollector friendlyName="XPlat code coverage"><Configuration>
        <Threshold>Infinity</Threshold></Configuration></DataCollector>
        </DataCollectors></DataCollectionRunSettings></RunSettings>"""
    )
    assert rs.threshold is None


def test_strict_int_rejects_booleans_non_positive_lines_and_negative_hits() -> None:
    """Rejects booleans, line <= 0, and negative hits so negatives cannot cancel positive hits."""
    # Coverlet JSON: reject bool, line <= 0, negative hits
    cjson = parse_coverlet_json_text(
        """{
          "Demo.dll": {
            "C.cs": {
              "Demo.C": {
                "System.Void Demo.C::M()": {
                  "Lines": {
                    "0": 5,
                    "-3": 5,
                    "10": true,
                    "11": false,
                    "12": -4,
                    "13": 1.5,
                    "14": 2
                  },
                  "Branches": [
                    {"Line": 0, "Offset": 0, "EndOffset": 1, "Path": 0, "Ordinal": 0, "Hits": 1},
                    {"Line": 14, "Offset": 0, "EndOffset": 1, "Path": 0, "Ordinal": 0, "Hits": true},
                    {"Line": 14, "Offset": 0, "EndOffset": 1, "Path": 0, "Ordinal": 0, "Hits": -1},
                    {"Line": 14, "Offset": true, "EndOffset": 1, "Path": 0, "Ordinal": 0, "Hits": 1},
                    {"Line": 14, "Offset": 0, "EndOffset": 1, "Path": 0, "Ordinal": 0, "Hits": 3}
                  ]
                }
              }
            }
          }
        }"""
    )
    assert cjson.files["C.cs"].lines == {14: 2}
    assert len(cjson.files["C.cs"].branches) == 1
    assert cjson.files["C.cs"].branches[0].hits == 3

    # Cobertura: require line >= 1, reject negative hits so they cannot cancel positive hits across classes
    cob = parse_cobertura_xml(
        """<?xml version="1.0" encoding="utf-8"?>
<coverage line-rate="1" branch-rate="1" version="1.9" timestamp="1">
  <packages>
    <package name="Demo" line-rate="1" branch-rate="1" complexity="1">
      <classes>
        <class name="Demo.A" filename="C.cs" line-rate="1" branch-rate="1" complexity="1">
          <methods>
            <method name="M1" signature="()" line-rate="1" branch-rate="1" complexity="1">
              <lines>
                <line number="0" hits="5" branch="False" />
                <line number="-2" hits="5" branch="False" />
                <line number="10" hits="2" branch="False" />
              </lines>
            </method>
          </methods>
          <lines>
            <line number="0" hits="5" branch="False" />
            <line number="10" hits="2" branch="False" />
          </lines>
        </class>
        <class name="Demo.B" filename="C.cs" line-rate="0" branch-rate="1" complexity="1">
          <methods>
            <method name="M2" signature="()" line-rate="0" branch-rate="1" complexity="1">
              <lines>
                <line number="10" hits="-5" branch="False" />
              </lines>
            </method>
          </methods>
          <lines>
            <line number="10" hits="-5" branch="False" />
          </lines>
        </class>
      </classes>
    </package>
  </packages>
</coverage>
"""
    )
    assert cob.files["C.cs"].lines == {10: 2}

    # OpenCover: require sl >= 1 and vc >= 0
    oc = parse_opencover_xml(
        """<?xml version="1.0" encoding="utf-8"?>
<CoverageSession>
  <Modules>
    <Module>
      <ModuleName>Demo</ModuleName>
      <Files><File uid="1" fullPath="C.cs" /></Files>
      <Classes>
        <Class>
          <FullName>Demo.C</FullName>
          <Methods>
            <Method>
              <Name>System.Void Demo.C::M1()</Name>
              <FileRef uid="1" />
              <SequencePoints>
                <SequencePoint vc="5" sl="0" fileid="1" />
                <SequencePoint vc="5" sl="-1" fileid="1" />
                <SequencePoint vc="3" sl="10" fileid="1" />
              </SequencePoints>
              <BranchPoints>
                <BranchPoint vc="1" sl="0" offset="1" path="0" fileid="1" />
                <BranchPoint vc="-2" sl="10" offset="1" path="0" fileid="1" />
                <BranchPoint vc="2" sl="10" offset="1" path="1" fileid="1" />
              </BranchPoints>
            </Method>
            <Method>
              <Name>System.Void Demo.C::M2()</Name>
              <FileRef uid="1" />
              <SequencePoints>
                <SequencePoint vc="-10" sl="10" fileid="1" />
              </SequencePoints>
              <BranchPoints />
            </Method>
          </Methods>
        </Class>
      </Classes>
    </Module>
  </Modules>
</CoverageSession>
"""
    )
    assert oc.files["C.cs"].lines == {10: 3}
    assert len(oc.files["C.cs"].branches) == 1
    assert oc.files["C.cs"].branches[0].hits == 2

    # LCOV: require ln >= 1 and hits >= 0
    lcov = parse_lcov_text(
        "SF:C.cs\nDA:0,1\nDA:-1,2\nDA:10,3\nDA:10,-5\nBRDA:0,0,0,1\nBRDA:10,0,0,-1\nBRDA:10,0,1,2\nend_of_record\n"
    )
    assert lcov.files["C.cs"].lines == {10: 3}
    assert len(lcov.files["C.cs"].branches) == 1


def test_utf16_xml_parsing_expat_dtd_blocking_and_single_read_cobertura(
    tmp_path: Path,
) -> None:
    """Supports UTF-16 XML from .NET XmlWriter, blocks DTD at expat layer, reads Cobertura once."""
    cob_str = (
        '<?xml version="1.0" encoding="utf-16"?>'
        '<coverage line-rate="1" branch-rate="1" version="1.9" timestamp="1">'
        '<packages><package name="Demo" line-rate="1" branch-rate="1" complexity="1">'
        '<classes><class name="Demo.C" filename="C.cs" line-rate="1" branch-rate="1" complexity="1">'
        '<methods><method name="M" signature="()" line-rate="1" branch-rate="1" complexity="1">'
        '<lines><line number="4" hits="1" branch="False" /></lines>'
        '</method></methods>'
        '<lines><line number="4" hits="1" branch="False" /></lines>'
        '</class></classes></package></packages></coverage>'
    )
    for name, raw in (
        ("utf16le_bom.cobertura.xml", cob_str.encode("utf-16")),
        ("utf16be_bom.cobertura.xml", b"\xfe\xff" + cob_str.encode("utf-16-be")),
        ("utf16le_nobom.cobertura.xml", cob_str.encode("utf-16-le")),
    ):
        p = tmp_path / name
        p.write_bytes(raw)
        rep = parse_cobertura(p)
        assert rep.files["C.cs"].lines == {4: 1}
        auto = parse_coverage_file(p)
        assert auto.files["C.cs"].lines == {4: 1}

    # UTF-16 OpenCover & RunSettings
    oc_file = tmp_path / "coverage.opencover.xml"
    oc_file.write_bytes(
        (
            '<?xml version="1.0" encoding="utf-16"?>'
            '<CoverageSession><Modules><Module><ModuleName>Demo</ModuleName>'
            '<Files><File uid="1" fullPath="C.cs" /></Files>'
            '<Classes><Class><FullName>Demo.C</FullName><Methods>'
            '<Method><Name>Demo.C::M()</Name><FileRef uid="1" />'
            '<SequencePoints><SequencePoint vc="2" sl="8" fileid="1" /></SequencePoints>'
            '<BranchPoints /></Method></Methods></Class></Classes>'
            '</Module></Modules></CoverageSession>'
        ).encode("utf-16")
    )
    assert parse_opencover(oc_file).files["C.cs"].lines == {8: 2}

    rs_file = tmp_path / "coverlet.runsettings"
    rs_file.write_bytes(
        (
            '<?xml version="1.0" encoding="utf-16"?>'
            '<RunSettings><DataCollectionRunSettings><DataCollectors>'
            '<DataCollector friendlyName="XPlat code coverage"><Configuration>'
            '<SkipAutoProps>true</SkipAutoProps>'
            '</Configuration></DataCollector>'
            '</DataCollectors></DataCollectionRunSettings></RunSettings>'
        ).encode("utf-16")
    )
    assert parse_runsettings(rs_file).skip_auto_props is True

    # Expat-level DTD blocker triggers directly even without the regex pre-check
    with pytest.raises(UnsafeXmlError):
        _parse_with_hardened_expat(
            b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY x "y">]><foo/>',
            source="<test>",
        )
    with pytest.raises(UnsafeXmlError):
        parse_xml_bytes(
            '<?xml version="1.0" encoding="utf-16"?><!DOCTYPE foo><foo/>'.encode("utf-16"),
            source="<utf16-dtd>",
        )

    # Single-read check for parse_cobertura(path)
    single_file = tmp_path / "single.cobertura.xml"
    single_file.write_bytes(cob_str.encode("utf-16"))
    read_calls = 0
    orig_read_bytes = Path.read_bytes
    orig_read_text = Path.read_text

    def _counting_read_bytes(self: Path) -> bytes:
        nonlocal read_calls
        if self == single_file:
            read_calls += 1
        return orig_read_bytes(self)

    def _forbid_read_text(self: Path, *args: object, **kwargs: object) -> str:
        if self == single_file:
            raise AssertionError("parse_cobertura should not call read_text on disk")
        return orig_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    with (
        patch.object(Path, "read_bytes", _counting_read_bytes),
        patch.object(Path, "read_text", _forbid_read_text),
    ):
        rep_once = parse_cobertura(single_file)
    assert read_calls == 1
    assert rep_once.files["C.cs"].lines == {4: 1}


def test_path_tail_match_blocks_dotdot_traversal_and_symlinks(tmp_path: Path) -> None:
    """`_tail_match_repo_file` never probes outside `repo_root` via `..` or symlinks."""
    outside = tmp_path / "outside.cs"
    outside.write_text("namespace Secret;\n", encoding="utf-8")

    repo = tmp_path / "nested" / "repo"
    repo.mkdir(parents=True)
    inside = repo / "src" / "App.cs"
    inside.parent.mkdir(parents=True)
    inside.write_text("namespace App;\n", encoding="utf-8")

    # Relative traversal pointing to a real file outside repo_root MUST NOT probe/match it
    norm = normalize_coverage_path("../../outside.cs", repo_root=repo)
    assert norm != "outside.cs"

    # Symlink inside repo_root pointing outside MUST NOT match
    sym = repo / "linked.cs"
    sym.symlink_to(outside)
    assert normalize_coverage_path("/ci/build/linked.cs", repo_root=repo) != "linked.cs"

    # Legitimate nested inside file still resolves cleanly
    assert normalize_coverage_path("../../src/App.cs", repo_root=repo) == "src/App.cs"


def test_discover_skips_symlinked_artifacts_and_symlinked_dirs(tmp_path: Path) -> None:
    """Symlinked files/dirs are skipped before priority/mtime ranking in discovery."""
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    outside_json = outside_dir / "coverage.json"
    outside_json.write_text('{"Evil.dll": {}}', encoding="utf-8")
    outside_rs = outside_dir / "evil.runsettings"
    outside_rs.write_text("<RunSettings/>", encoding="utf-8")

    repo = tmp_path / "repo"
    tr = repo / "tests" / "App.Tests" / "TestResults"
    real_guid = tr / "11111111-1111-1111-1111-111111111111"
    real_guid.mkdir(parents=True)

    real_cob = real_guid / "coverage.cobertura.xml"
    real_cob.write_text("<coverage><packages/></coverage>", encoding="utf-8")
    os.utime(real_cob, (1_700_000_000, 1_700_000_000))

    # Symlinked coverage.json (higher priority than cobertura!) pointing outside repo
    sym_json = real_guid / "coverage.json"
    sym_json.symlink_to(outside_json)
    os.utime(outside_json, (1_900_000_000, 1_900_000_000))

    # Symlinked GUID directory pointing outside repo with newer artifact
    sym_guid_dir = tr / "22222222-2222-2222-2222-222222222222"
    sym_guid_dir.symlink_to(outside_dir, target_is_directory=True)

    # Symlinked runsettings inside repo pointing outside
    sym_rs = repo / "linked.runsettings"
    sym_rs.symlink_to(outside_rs)

    discovered = discover_test_results(repo)
    assert discovered == [real_cob.resolve()]
    assert discover_runsettings(repo) == []
