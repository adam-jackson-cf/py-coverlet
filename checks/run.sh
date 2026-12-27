#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

TIER="edit"
LIVE_ORACLE=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --tier)
      TIER="${2:-edit}"
      shift 2
      ;;
    --live-oracle)
      LIVE_ORACLE=1
      shift
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

echo "[py-coverlet] Running ruff lint (tier=${TIER})..."
uv run ruff check src tests

echo "[py-coverlet] Running mypy --strict (tier=${TIER})..."
uv run mypy --strict src/py_coverlet tests

echo "[py-coverlet] Running pytest suite (tier=${TIER})..."
if [[ "${TIER}" == "edit" ]]; then
  uv run pytest -q -m "not live_oracle and not corpus"
elif [[ "${TIER}" == "commit" ]]; then
  uv run pytest -v -m "not live_oracle"
else
  uv run pytest -v
fi

if [[ "${LIVE_ORACLE}" -eq 1 && "${TIER}" != "ci" ]]; then
  echo "[py-coverlet] Running live Coverlet oracle parity suite..."
  uv run pytest -v -m live_oracle tests/test_live_oracle.py
fi

if [[ "${TIER}" == "commit" || "${TIER}" == "ci" ]]; then
  echo "[py-coverlet] Building wheel + sdist and validating PyPI metadata (twine check --strict)..."
  TMP_DIST="$(mktemp -d)"
  TMP_VENV_WHL="$(mktemp -d)"
  TMP_VENV_SDIST="$(mktemp -d)"
  trap 'rm -rf "${TMP_DIST}" "${TMP_VENV_WHL}" "${TMP_VENV_SDIST}"' EXIT

  uv build --out-dir "${TMP_DIST}"
  uv run twine check --strict "${TMP_DIST}"/*

  echo "[py-coverlet] Verifying wheel and sdist archive contents..."
  TMP_DIST="${TMP_DIST}" uv run python - <<'PY'
import os
import tarfile
import zipfile
from pathlib import Path

dist_dir = Path(os.environ["TMP_DIST"])
whl = next(dist_dir.glob("py_coverlet-*.whl"))
with zipfile.ZipFile(whl) as zf:
    names = set(zf.namelist())
    assert "py_coverlet/py.typed" in names, "Missing py.typed in wheel"
    assert any(n.endswith("licenses/LICENSE") for n in names), "Missing LICENSE in wheel"
    assert any(
        n.endswith("licenses/THIRD_PARTY_NOTICES.md") for n in names
    ), "Missing THIRD_PARTY_NOTICES.md in wheel"
    assert not any("HANDOFF.md" in n for n in names), "HANDOFF.md leaked into wheel"

sdist = next(dist_dir.glob("py_coverlet-*.tar.gz"))
with tarfile.open(sdist, "r:gz") as tf:
    names = tf.getnames()
    assert any(n.endswith("/LICENSE") for n in names), "Missing LICENSE in sdist"
    assert any(
        n.endswith("/THIRD_PARTY_NOTICES.md") for n in names
    ), "Missing THIRD_PARTY_NOTICES.md in sdist"
    assert any(n.endswith("/README.md") for n in names), "Missing README.md in sdist"
    assert any(n.endswith("/CHANGELOG.md") for n in names), "Missing CHANGELOG.md in sdist"
    assert any(n.endswith("/SECURITY.md") for n in names), "Missing SECURITY.md in sdist"
    assert not any("HANDOFF.md" in n for n in names), "HANDOFF.md leaked into sdist"
print("Archive verification passed:", whl.name, sdist.name)
PY

  WHEEL_PATH="$(ls "${TMP_DIST}"/py_coverlet-*.whl | head -n 1)"
  SDIST_PATH="$(ls "${TMP_DIST}"/py_coverlet-*.tar.gz | head -n 1)"

  echo "[py-coverlet] Running isolated --no-deps wheel + CLI smoke test..."
  uv venv --no-project "${TMP_VENV_WHL}" >/dev/null 2>&1
  uv pip install --python "${TMP_VENV_WHL}/bin/python" --no-deps "${WHEEL_PATH}" >/dev/null
  "${TMP_VENV_WHL}/bin/py-coverlet" --version
  "${TMP_VENV_WHL}/bin/python" - <<'PY'
from pathlib import Path
import py_coverlet

rep = py_coverlet.parse_coverlet_json(Path("tests/fixtures/coverage.json"))
assert rep.mode == "runtime"
assert (rep.summary.line_pct, rep.summary.branch_pct, rep.summary.method_pct) == (
    72.72,
    75.0,
    66.66,
)
xml_str = py_coverlet.to_cobertura_xml(rep)
assert "<coverage" in xml_str
payload = py_coverlet.to_enaible_json(rep)
assert payload["schema_version"] == "1.0"
assert payload["summary"]["line_pct"] == 72.72
print(f"Zero-dep wheel smoke passed: py-coverlet v{py_coverlet.__version__}")
PY

  echo "[py-coverlet] Running isolated --no-deps sdist + CLI smoke test..."
  uv venv --no-project "${TMP_VENV_SDIST}" >/dev/null 2>&1
  uv pip install --python "${TMP_VENV_SDIST}/bin/python" --no-deps "${SDIST_PATH}" >/dev/null
  "${TMP_VENV_SDIST}/bin/py-coverlet" --version
  "${TMP_VENV_SDIST}/bin/python" -c 'import py_coverlet; assert py_coverlet.__version__'
fi

echo "[py-coverlet] All checks passed (tier=${TIER})."
