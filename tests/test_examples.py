"""Smoke test verifying the self-contained quickstart example stays runnable."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_quickstart_example_runs_cleanly() -> None:
    demo = REPO_ROOT / "examples" / "quickstart" / "demo.py"
    result = subprocess.run(
        [sys.executable, str(demo)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "Initialized event store:" in result.stdout
    assert "claude-code" in result.stdout
    assert "codex" in result.stdout
    assert "milton accounting" in result.stdout
    assert "milton efficiency" in result.stdout
