"""Bundled synthetic multi-agent exhaust for zero-config `--sample` runs."""

from __future__ import annotations

import tempfile
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from importlib.resources import as_file, files
from pathlib import Path

from milton.adapters import ContentPolicy, built_in_adapters
from milton.ingest import Ingestor
from milton.store import MiltonStore

SAMPLE_ADAPTERS: tuple[str, ...] = ("claude-code", "codex", "pi")


@contextmanager
def open_sample_store() -> Iterator[MiltonStore]:
    """Ingest bundled synthetic multi-agent exhaust into an isolated temporary store."""
    sample_root = files("milton.sample_data")
    with (
        ExitStack() as stack,
        tempfile.TemporaryDirectory(prefix="milton-sample-") as tmpdir,
    ):
        roots: dict[str, list[Path]] = {}
        for adapter in SAMPLE_ADAPTERS:
            adapter_path = stack.enter_context(as_file(sample_root.joinpath(adapter)))
            roots[adapter] = [adapter_path]
        store_path = Path(tmpdir) / "events.db"
        with MiltonStore(store_path) as store:
            Ingestor(store).run(
                built_in_adapters(list(SAMPLE_ADAPTERS)),
                roots=roots,
                content_policy=ContentPolicy.METADATA,
            )
            yield store
