"""Authored documentation must match the repository (links, paths, routes, names)."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.skipif(
    not (ROOT / ".git").exists() or not (ROOT / "docs").is_dir(),
    reason="needs a repository checkout with docs",
)
def test_authored_docs_match_the_repository():
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/check-docs.py")],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert result.returncode == 0, result.stdout
