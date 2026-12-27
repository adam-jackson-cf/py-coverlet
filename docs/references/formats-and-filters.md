# Supported Formats, Filters, and Threshold Semantics

## Coverlet Artifact Formats

`py-coverlet` parses all four official Coverlet output formats using only the Python standard library, with strict XML entity safety (blocking `<!DOCTYPE` and `<!ENTITY` payloads before parsing) and UTF-8 BOM (`utf-8-sig`) support:

| Format | Parser API | Default File Pattern | Notes |
|---|---|---|---|
| **Cobertura XML** | `parse_cobertura(path)` | `coverage.cobertura.xml` | Disambiguates overloaded conversion operators (e.g. `op_Explicit`) sharing `(name, signature)` |
| **OpenCover XML** | `parse_opencover(path)` | `coverage.opencover.xml` | Preserves per-branch `offset`, `offsetend`, `path`, `ordinal`, and `isGetter`/`isSetter` |
| **Coverlet JSON** | `parse_coverlet_json(path)` | `coverage.json` | Normalizes `<Assembly>.dll` module names and exact branch point records |
| **LCOV** | `parse_lcov(path)` | `coverage.info` / `lcov.info` | Parses `SF`, `FN`/`FNDA`, `DA`, and `BRDA` records |

Auto-detection is available via `parse_coverage_file(path, repo_root=...)`.

## Counter Math Parity

Coverlet truncates percentages to 2 decimal places (`floor(covered / valid * 10000) / 100`). `py-coverlet` implements this exact truncation so `line_pct`, `branch_pct`, and `method_pct` match Coverlet's summary table to **0.00 pp**.

## `TestResults/<guid>/` Mtime Deduplication & Merging

When `dotnet test --collect:"XPlat Code Coverage"` runs repeatedly, VSTest leaves older `TestResults/<guid>/` directories on disk. Selecting alphabetically by GUID frequently picks stale runs.

`discover_test_results(repo_root)`:
1. Groups `<test-proj>/TestResults/<guid>/coverage.*` runs by their parent `TestResults` directory.
2. Selects **only the newest `<guid>` directory by mtime** per test project.
3. Deduplicates multi-format output inside a single GUID run (preferring `coverage.json` > `coverage.opencover.xml` > `coverage.cobertura.xml` > `coverage.info` unless `prefer_format` is specified).
4. Unions hits across all test projects via `merge_reports(...)`.

## `.runsettings` & Filter Semantics

`parse_runsettings(path)` parses `<DataCollector friendlyName="XPlat code coverage"><Configuration>...</Configuration>` (case-insensitive) including real-world configs such as `jellyfin`'s `coverletArgs.runsettings`:

- `<Exclude>` / `<Include>`: Coverlet `[Assembly-Filter]Type-Filter` wildcards (`*`, `?`).
- `<ExcludeByFile>`: POSIX & `**/` glob patterns against normalized and original paths.
- `<ExcludeByAttribute>`: Defaults to `ExcludeFromCodeCoverage`, `GeneratedCode`, `CompilerGenerated` and matches C# source attributes (with or without the `Attribute` suffix) while preserving Roslyn async/iterator state machines just as Coverlet does.
- `<SkipAutoProps>`: Excludes single-line `get_`/`set_` auto-property accessors.
- `<SingleHit>`: Caps line and branch hit counters at `1`.
- Threshold gates: Evaluates `Threshold`, `ThresholdType` (`line`, `branch`, `method`), and `ThresholdStat` (`minimum`, `total`, `average`).
