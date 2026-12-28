# Changelog

All notable changes to `py-coverlet` will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.4.1] - 2026-12-28

### Fixed
- **Fail-closed file size limits (zero silent mid-file truncation):** Added `FileSizeLimitError(ValueError)` and updated `read_bounded_bytes`, `read_text_utf8_sig`, `read_xml_text`, `parse_csharp_file`, `parse_csproj`, `parse_solution_projects`, and `discover_dotnet_projects` to raise `FileSizeLimitError` instead of silently truncating oversized `.cs`, `.sln`, `.slnx`, `.csproj`, `Directory.Build.props`, or XML files.
- **Explicit structured warnings in repository analysis:** `analyze_repository` skips oversized files rather than parsing truncated content and records explicit `file_size_limit_exceeded:` warnings in `report.warnings` and `to_enaible_json(...)["warnings"]`.
- **Header sniffing decoupled from full-file limit:** `detect_coverage_format` uses `read_prefix_bytes` so valid multi-megabyte Coverlet XML artifacts are detected cleanly without truncation or false limit errors.

## [0.4.0] - 2026-12-28

### Added
- **Opt-in runtime coverage runner (`collect_coverage` & `analyze_repository(..., run_tests=True)`):** Invokes `dotnet test --collect:"XPlat Code Coverage"` into a temporary `--results-directory` (never polluting the target repository), bounded by `timeout_seconds`, failing closed with structured `warnings` and `mode="unmeasured"` whenever `dotnet` is missing, times out, fails, or produces no artifacts. Also exposed via `py-coverlet analyze --run-tests --timeout`.
- **Uniform `CoverageMode` alignment & report warnings:** Expanded `CoverageMode` to `Literal["runtime", "static_reachability", "hybrid", "unmeasured"]` and added `warnings: tuple[str, ...]` to `CoverageReport` and `to_enaible_json(...)` while keeping strict epistemic guarantees (`summary.*_pct` are `None` for `"static_reachability"` and `"unmeasured"`).

## [0.3.0] - 2026-12-28

### Added
- **Props loading hooks on `parse_csproj` & `discover_dotnet_projects`:** Added `load_props: bool = True` and `allowed_props_files` (predicate callback or path collection) so callers with custom exclusion/boundary policies control which `Directory.Build.props` files are loaded.
- **Complete `.sln` / `.slnx` project & build-skip support in `parse_solution_projects`:** Included `.fsproj` and `.vbproj` alongside `.csproj`, honored `.slnx` `<Build Project="false"/>` directives (including `Solution="*|Any CPU"` and configuration/platform wildcard matching) and `.sln` `ProjectConfigurationPlatforms` build-skip directives, with optional `include_non_built`, `configuration`, and `platform` parameters.
- Exported `PropsAllowFilter` and `strip_csharp_comments_and_strings`.

### Fixed
- **MSBuild TFM override semantics:** Child `.csproj` (and nested `Directory.Build.props`) `<TargetFramework>` / `<TargetFrameworks>` declarations now override inherited TFMs instead of appending, while still appending when `$(TargetFramework)` / `$(TargetFrameworks)` is explicitly referenced.
- **Comment & string literal stripping in `compute_csharp_reachability`:** Stripped C# line/block comments and string literals from `test_sources` and cached test identifiers before matching production symbols so commented-out code or string literals never produce false reachability links.

## [0.2.0] - 2026-12-28

### Added
- **In-memory C# parsing & static reachability API:** Exported `parse_csharp_source(text, rel_path, *, project=None)` and `compute_csharp_reachability(prod_files, test_files, *, projects=(), test_sources=None, global_usings=None)` so downstream consumers with centralized file walkers (such as `enaible-analyzers`) can analyze already-discovered `.cs` text in memory with zero extra filesystem traversal.

### Fixed
- **Symlink containment & bounded reads across project/repo discovery:** Enforced `resolve(strict=True).is_relative_to(resolved_root)` and non-symlink checks across `discover_dotnet_projects`, `analyze_repository`, `parse_csproj`, `parse_solution_projects`, and `parse_csharp_file`, with bounded reads (`DEFAULT_MAX_SOURCE_BYTES` / `DEFAULT_MAX_PROJECT_BYTES`).
- **Project role English-word guard:** Guarded `_classify_project_role` against English words ending in `tests`/`test` (`contests`, `protests`, `attests`, `detests`, `latest`, etc.) when neither `IsTestProject=true` nor a test package is present.

## [0.1.1] - 2026-12-28

### Fixed
- **Non-finite / overflow safety:** Guarded `OverflowError`, `NaN`, and `Infinity` across `_parse_int` in Cobertura, OpenCover, LCOV, Coverlet JSON, and `.runsettings` threshold parsing.
- **Strict integer & non-negative validation:** Rejected booleans (`True`/`False`), non-positive line numbers (`<= 0`), and negative hit/visit counts (`< 0`) across Coverlet JSON, Cobertura, OpenCover, and LCOV so corrupted negative counters cannot cancel positive hits across merged classes/methods.
- **XML parser hardening & single-read Cobertura:** Added native UTF-16 LE/BE XML support (matching `.NET XmlWriter` output), installed expat-level `StartDoctypeDeclHandler`/`EntityDeclHandler`/`UnparsedEntityDeclHandler`/`ExternalEntityRefHandler` DTD blockers in `xml_safety.py`, and removed the redundant double read in `parse_cobertura`.
- **Path containment & symlink safety:** Prevented `..` traversal and symlink escapes in `_tail_match_repo_file`, and skipped symlinked directories and artifact files in `discover_test_results` / `discover_runsettings` prior to priority and mtime ranking.

## [0.1.0] - 2026-12-27

### Added
- Zero-dependency Python 3.12+ parsers for all four Coverlet artifact formats:
  - Entity-safe Cobertura XML (`coverage.cobertura.xml`)
  - Entity-safe OpenCover XML (`coverage.opencover.xml`)
  - Coverlet native JSON (`coverage.json`)
  - LCOV (`coverage.info`)
- Entity-safe `.runsettings` / `coverletArgs.runsettings` parser and Coverlet filter engine
  (`<Exclude>`, `<Include>`, `<ExcludeByFile>`, `<ExcludeByAttribute>`, `<SkipAutoProps>`,
  `<SingleHit>`, and threshold gates for `line`/`branch`/`method` across `minimum`/`total`/`average`).
- `TestResults/<guid>/` mtime-deduplicated artifact discovery and multi-project coverage merging.
- Cross-platform path normalization for Windows paths, drive letters, deterministic `/_/`
  prefixes, and CI/Docker workspace prefixes.
- `utf-8-sig` (BOM-safe) `.sln` / `.slnx` / `.csproj` / `Directory.Build.props` project graph
  parser with `<RootNamespace>`, `<AssemblyName>`, `<Using Include>`, and `<ProjectReference>`
  resolution.
- Real C# namespace, enclosing-namespace (`.Tests.`), `GlobalUsings.cs`, dotted partial file
  (`*.Async.cs`), and `[Attribute]` suffix resolution without arbitrary link caps.
- Non-executable surface classifier for EF Core migrations, generated code (`*.g.cs`,
  `*.Designer.cs`, `// <auto-generated />`), pure interfaces/enums/DTOs, test fixtures
  (`TestObjects/`), boilerplate (`GlobalUsings.cs`, `AssemblyInfo.cs`), symmetric `sample/`
  handling, and polyglot/DI/ASP.NET test signals.
- Strict epistemic separation: runtime coverage `%` is reported only from real coverage
  artifacts (`mode="runtime"`), never fabricated from static link counts.
- Cobertura XML serializer, Enaible JSON serializer (`to_enaible_json`), and zero-dependency
  CLI (`py-coverlet` / `python -m py_coverlet`) with `report`, `merge`, `check`, and `analyze`.
- Hermetic and live `dotnet test` differential parity test suite plus 7-repo .NET corpus
  structural parity harness.
