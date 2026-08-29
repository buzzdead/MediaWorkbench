#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$project_root"

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src \
  python -m unittest discover -s tests
desktop-file-validate packaging/io.github.buzzdead.MediaWorkbench.desktop
appstreamcli validate --no-net packaging/io.github.buzzdead.MediaWorkbench.metainfo.xml
bash -n packaging/arch/mediaworkbench-git/PKGBUILD
bash -n packaging/arch/mediaworkbench/PKGBUILD
python -m build --wheel --no-isolation
if python -m zipfile -l dist/mediaworkbench-*.whl | grep -q "io.github.mediaworkbench"; then
  echo "Release wheel contains stale pre-GitHub application identity files." >&2
  exit 1
fi

echo "MediaWorkbench release checks passed."
