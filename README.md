<div align="center">

<h1>py-coverlet</h1>

**Zero-dependency pure-Python 3.12+ port of Coverlet coverage analysis, `.runsettings` filtering, and .NET/C# project graph resolution.**

![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)
![Zero Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen)
![CLI: py-coverlet](https://img.shields.io/badge/cli-py--coverlet-informational)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

</div>

## Quick Install

Prerequisites:

- `Python >= 3.12`
- `pip` (or `uv`)

```bash
pip install py-coverlet
```

## Quick Start

Analyze a .NET repository (project graph, C# namespace resolution, non-executable surface classification, and mtime-deduplicated Coverlet artifacts):

```bash
py-coverlet analyze /path/to/dotnet-repo
```

Parse, merge, and gate Coverlet coverage artifacts directly:

```bash
py-coverlet report TestResults/ --format table
py-coverlet merge projectA/TestResults projectB/TestResults --format cobertura -o merged.cobertura.xml
py-coverlet check coverage.cobertura.xml --runsettings coverletArgs.runsettings --threshold 80
```

Programmatic usage:

```python
from pathlib import Path
import py_coverlet

report = py_coverlet.analyze_repository(Path("."))
payload = py_coverlet.to_enaible_json(report)
cobertura_xml = py_coverlet.to_cobertura_xml(report)
```

## What `py-coverlet` Does

`py-coverlet` provides an in-process, zero-dependency Python library and CLI for .NET/C# coverage analysis without requiring the .NET SDK at analysis time:

- **All 4 Coverlet formats (entity-safe):** Cobertura XML (`coverage.cobertura.xml`), OpenCover XML (`coverage.opencover.xml`), Coverlet native JSON (`coverage.json`), and LCOV (`coverage.info`), with exact Coverlet counter math (`0.00 pp` parity).
- **`TestResults/<guid>/` mtime deduplication & merging:** Automatically selects the newest run by mtime per test project (never alphabetically by GUID) and unions hits across multi-project solutions.
- **Cross-platform path normalization:** Normalizes Windows backslashes, drive letters, deterministic `/_/` SourceLink roots, and CI/Docker workspace prefixes (`/github/workspace/`, `/__w/1/s/`, `/src/`) to repo-relative POSIX paths.
- **`.runsettings` filter & threshold engine:** Parses `coverletArgs.runsettings` / `.runsettings` (`<Exclude>`, `<Include>`, `<ExcludeByFile>`, `<ExcludeByAttribute>`, `<SkipAutoProps>`, `<SingleHit>`) and evaluates Coverlet thresholds (`line`/`branch`/`method` across `minimum`/`total`/`average`).
- **UTF-8 BOM-safe `.sln`/`.slnx`/`.csproj`/C# graph:** Reads all C# and MSBuild files with `utf-8-sig`, honors `<RootNamespace>` overrides, `<Using Include>`, `GlobalUsings.cs`, enclosing-namespace `.Tests.` visibility, dotted partial files (`*.Async.cs`), and `[Attribute]` suffix omission without arbitrary link caps.
- **Denominator hygiene & strict epistemic separation:** Separates EF Core migrations, generated code (`*.g.cs`, `*.Designer.cs`), pure interfaces/enums/DTOs, test fixtures (`TestObjects/`), and boilerplate (`GlobalUsings.cs`, `AssemblyInfo.cs`) from executable code; reports runtime coverage `%` **only** from real runtime artifacts (`mode="runtime"`), marking unmeasured files `status="unmeasured"`.

## Go Deeper

- [docs/references/formats-and-filters.md](docs/references/formats-and-filters.md): Coverlet formats, `.runsettings` filter rules, threshold semantics, and path normalization.
- [docs/references/csharp-project-graph.md](docs/references/csharp-project-graph.md): `.sln`/`.slnx`/`.csproj` parsing, enclosing-namespace visibility, and surface classification.
- [docs/references/development-and-publishing.md](docs/references/development-and-publishing.md): Verification tiers (`checks/run.sh`), live Coverlet oracle parity, and PyPI Trusted Publishing.
- [CHANGELOG.md](CHANGELOG.md), [SECURITY.md](SECURITY.md), [LICENSE](LICENSE), and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
