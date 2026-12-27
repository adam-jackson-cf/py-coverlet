# Development, Verification Tiers, and Publishing

## Local Setup

```bash
uv sync
```

To run live differential parity tests against real upstream Coverlet, install the `.NET SDK` (e.g. `mise use -g dotnet@10.0.405` or `brew install --cask dotnet-sdk`).

## Verification Tiers (`checks/run.sh`)

```bash
# Fast hermetic edit loop: ruff, mypy --strict, and hermetic unit/golden tests
./checks/run.sh --tier edit

# Commit gate: adds 7-repo corpus parity + wheel/sdist build, twine --strict, and --no-deps smoke tests
./checks/run.sh --tier commit

# Full CI gate: includes live `dotnet test` Coverlet oracle parity across synthetic & real repos
./checks/run.sh --tier ci
```

You can also run only the live upstream Coverlet oracle suite:

```bash
./checks/run.sh --tier edit --live-oracle
```

## PyPI Publishing

Releases publish automatically via PyPI Trusted Publishing (`.github/workflows/release.yml`) when a GitHub release `vX.Y.Z` matching `py_coverlet.__version__` is published, or manually to TestPyPI/PyPI via `workflow_dispatch`.
