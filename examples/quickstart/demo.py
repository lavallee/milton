"""Self-contained Milton quickstart against synthetic Claude Code & Codex exhaust.

Runs completely offline in a temporary directory and prints real CLI output for
`milton scan`, `milton report`, `milton accounting`, and `milton efficiency`.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _run(*args: str) -> None:
    cmd = [sys.executable, "-m", "milton", *args]
    printable = "milton " + " ".join(args)
    print(f"\n$ {printable}")
    result = subprocess.run(cmd, check=False, text=True, capture_output=True)
    if result.stdout:
        print(result.stdout.rstrip())
    if result.stderr:
        print(result.stderr.rstrip(), file=sys.stderr)
    if result.returncode != 0:
        raise SystemExit(result.returncode)


def main() -> int:
    claude_root = HERE / "claude-code"
    codex_root = HERE / "codex"
    with tempfile.TemporaryDirectory(prefix="milton-quickstart-") as tmp:
        root = Path(tmp)
        store = str(root / "events.db")
        findings = str(root / "findings.jsonl")

        _run("init", "--store", store, "--findings", findings)
        _run(
            "scan",
            "claude-code",
            "codex",
            "--store",
            store,
            "--source",
            f"claude-code={claude_root}",
            "--source",
            f"codex={codex_root}",
        )
        _run("accounting", "--store", store)
        _run("efficiency", "--store", store)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
