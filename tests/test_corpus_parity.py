"""7-repo .NET corpus structural parity tests validating every HANDOFF.md empirical learning."""

from __future__ import annotations

from pathlib import Path

import pytest

import py_coverlet

PUBLIC_CORPUS = Path(
    "/Users/adamjackson/Projects/work/enaible-analyzers/.repo-test-suite/public-corpus/dotnet"
)
LARGE_CORPUS = Path(
    "/Users/adamjackson/Projects/work/enaible-analyzers/.repo-test-suite/large-corpus/dotnet"
)


def _require_repo(path: Path) -> Path:
    if not path.is_dir():
        pytest.skip(f"Corpus repository not present: {path}")
    return path


@pytest.mark.corpus
def test_corpus_automapper_bom_and_test_linking() -> None:
    repo = _require_repo(PUBLIC_CORPUS / "AutoMapper")
    rep = py_coverlet.analyze_repository(repo)
    assert rep.mode == "unmeasured"
    ra = rep.repository_analysis
    assert ra is not None
    # AutoMapper has 350+ UTF-8 BOM C# files; every test parses & links cleanly!
    assert ra.bom_file_count >= 350
    test_files = ra.test_files
    linked_tests = {link.test_path for link in ra.links}
    assert len(test_files) >= 400
    assert sum(1 for t in test_files if t.path in linked_tests) / len(test_files) >= 0.95


@pytest.mark.corpus
def test_corpus_clean_architecture_bom_sample_symmetry_and_zero_boilerplate_fps() -> None:
    repo = _require_repo(PUBLIC_CORPUS / "CleanArchitecture")
    rep = py_coverlet.analyze_repository(repo)
    ra = rep.repository_analysis
    assert ra is not None
    assert ra.bom_file_count >= 200

    # Symmetric sample/src vs sample/tests classification
    sample_sources = [f for f in ra.files if f.surface_kind == "sample_source"]
    sample_tests = [f for f in ra.files if f.surface_kind == "sample_test"]
    assert len(sample_sources) > 0
    assert len(sample_tests) > 0

    # Zero spurious GlobalUsings.cs / AssemblyInfo.cs stem links!
    for link in ra.links:
        assert not link.production_path.lower().endswith(("globalusings.cs", "assemblyinfo.cs"))
        assert not link.test_path.lower().endswith(("globalusings.cs", "assemblyinfo.cs"))


@pytest.mark.corpus
def test_corpus_dapper_bom_flat_namespace_and_dotted_partials() -> None:
    repo = _require_repo(PUBLIC_CORPUS / "Dapper")
    rep = py_coverlet.analyze_repository(repo)
    ra = rep.repository_analysis
    assert ra is not None
    assert ra.bom_file_count >= 140

    all_prod_dotted = [
        f
        for f in ra.files
        if f.is_partial_dotted
        and f.surface_kind
        in {"executable", "dto_only", "interface_only", "enum_only", "delegate_only"}
    ]
    assert len(all_prod_dotted) >= 24

    exec_dotted = [
        f for f in ra.executable_production_files if f.is_partial_dotted
    ]
    assert len(exec_dotted) >= 18
    linked_prod = {link.production_path for link in ra.links}
    linked_dotted = [f for f in exec_dotted if f.path in linked_prod]
    assert len(linked_dotted) >= 16
    assert "Dapper/SqlMapper.Async.cs" in linked_prod


@pytest.mark.corpus
def test_corpus_mediatr_root_namespace_and_di_suites() -> None:
    repo = _require_repo(PUBLIC_CORPUS / "MediatR")
    rep = py_coverlet.analyze_repository(repo)
    ra = rep.repository_analysis
    assert ra is not None
    assert ra.root_namespace_override_count >= 1
    assert ra.bom_file_count >= 40
    test_files = ra.test_files
    linked_tests = {link.test_path for link in ra.links}
    assert len(test_files) >= 50
    assert sum(1 for t in test_files if t.path in linked_tests) / len(test_files) >= 0.95


@pytest.mark.corpus
def test_corpus_newtonsoft_json_enclosing_ns_testobjects_and_attributes() -> None:
    repo = _require_repo(PUBLIC_CORPUS / "Newtonsoft.Json")
    rep = py_coverlet.analyze_repository(repo)
    ra = rep.repository_analysis
    assert ra is not None

    test_files = ra.test_files
    test_fixtures = [f for f in ra.files if f.surface_kind == "test_fixture"]
    assert len(test_fixtures) >= 300  # TestObjects separated from test suites!
    linked_tests = {link.test_path for link in ra.links}
    assert len(test_files) >= 300
    assert sum(1 for t in test_files if t.path in linked_tests) / len(test_files) >= 0.95

    linked_prod = {link.production_path for link in ra.links}
    # `[JsonProperty]` -> `JsonPropertyAttribute.cs` attribute suffix resolution!
    assert any(p.endswith("JsonPropertyAttribute.cs") for p in linked_prod)


@pytest.mark.corpus
def test_corpus_jellyfin_migrations_dtos_and_coverlet_runsettings() -> None:
    repo = _require_repo(LARGE_CORPUS / "jellyfin")
    rep = py_coverlet.analyze_repository(repo)
    ra = rep.repository_analysis
    assert ra is not None

    # coverletArgs.runsettings auto-discovered and parsed!
    assert any(p.endswith("coverletArgs.runsettings") for p in ra.runsettings_files)
    assert rep.settings is not None
    assert rep.settings.skip_auto_props is True
    assert "[*]Moq*" in rep.settings.exclude

    # EF migrations + pure DTO/interface/enum denominator hygiene
    migrations = [f for f in ra.files if f.surface_kind == "migration"]
    dtos = [f for f in ra.files if f.surface_kind == "dto_only"]
    interfaces = [f for f in ra.files if f.surface_kind == "interface_only"]
    enums = [f for f in ra.files if f.surface_kind == "enum_only"]
    assert len(migrations) >= 118
    assert len(dtos) >= 300
    assert len(interfaces) >= 150
    assert len(enums) >= 120


@pytest.mark.corpus
def test_corpus_orchardcore_73_root_namespace_overrides_and_polyglot() -> None:
    repo = _require_repo(LARGE_CORPUS / "OrchardCore")
    rep = py_coverlet.analyze_repository(repo)
    ra = rep.repository_analysis
    assert ra is not None

    # Exact 73 <RootNamespace> overrides resolved across OrchardCore!
    assert ra.root_namespace_override_count == 73
    test_files = ra.test_files
    linked_tests = {link.test_path for link in ra.links}
    assert sum(1 for t in test_files if t.path in linked_tests) / len(test_files) >= 0.95
    # Polyglot Playwright / Vitest suites detected
    assert len(ra.polyglot_test_files) > 0
