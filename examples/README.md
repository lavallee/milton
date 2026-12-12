# Milton Examples

Self-contained, offline examples that run against synthetic agent exhaust — no
live Claude Code, Codex, or API credentials required.

## Quickstart (`examples/quickstart/`)

Ingests synthetic Claude Code and Codex sessions into a temporary SQLite store
and prints `milton report`, `milton accounting`, and `milton efficiency`.

```console
python examples/quickstart/demo.py
```

Or from a checkout with `uv`:

```console
uv run python examples/quickstart/demo.py
```

Nothing is written outside a temporary directory, and transcript bodies stay
hashed/redacted under Milton's default `metadata` content policy.
