import os
import signal
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from milton.activity import build_activity
from milton.adapters import ContentPolicy, PiAdapter
from milton.adapters.base import AdapterRecord, ReadStats, SourceRead
from milton.crosswalk import CrosswalkRecord, ExternalIdentity, JoinMethod, JoinState
from milton.errors import RecordConflictError, ValidationError
from milton.ingest import Ingestor
from milton.model import (
    CostPayload,
    NormalizedEvent,
    OutcomePayload,
    OutcomeStatus,
    SessionPayload,
    SourceRef,
    canonical_json,
    format_datetime,
)
from milton.pricing import PriceTable
from milton.relations import RelationKind, RelationMethod, RelationRecord, TypedRef
from milton.store import MiltonStore, events_since

NOW = datetime(2026, 7, 17, 12, tzinfo=UTC)


def cost_event(native_id: str = "cost-1") -> NormalizedEvent:
    return NormalizedEvent.create(
        source=SourceRef("codex", native_id),
        occurred_at=NOW,
        recorded_at=NOW,
        payload=CostPayload(
            amount_usd=Decimal("0.42"),
            input_tokens=1000,
            output_tokens=250,
            cached_input_tokens=None,
            provider="openai",
            model="example",
        ),
    )


def test_event_ingestion_is_idempotent_but_rejects_conflicts(tmp_path: Path) -> None:
    with MiltonStore(tmp_path / "events.db") as store:
        event = cost_event()
        assert store.append_event(event)
        assert not store.append_event(event)
        assert store.get_event(event.event_id) == event

        conflicting = replace(
            event,
            payload=replace(event.payload, output_tokens=251),  # type: ignore[arg-type]
        )
        with pytest.raises(RecordConflictError, match="conflicting content"):
            store.append_event(conflicting)


def test_report_accounts_for_cost_and_coverage_gaps(tmp_path: Path) -> None:
    with MiltonStore(tmp_path / "events.db") as store:
        store.append_event(cost_event())
        store.append_event(cost_event("cost-2"))
        report = store.report()

    assert report.event_count == 2
    assert report.total_cost_usd == Decimal("0.84")
    assert report.adapters["codex"].input_tokens == 2000
    assert report.adapters["codex"].gaps == {
        "cost.accounting_key:unavailable": 2,
        "cost.authority:unavailable": 2,
        "cost.cache_write_tokens:unavailable": 2,
        "cost.cached_input_tokens:unavailable": 2,
        "cost.pricing_version:unavailable": 2,
        "cost.reasoning_tokens:unavailable": 2,
    }
    assert "cost.cached_input_tokens:unavailable (2)" in report.to_text()


def test_crosswalk_refutations_are_retained(tmp_path: Path) -> None:
    asserted = CrosswalkRecord.create(
        left=ExternalIdentity("codex.session", "abc"),
        right=ExternalIdentity("git.commit", "deadbeef"),
        confidence=0.9,
        method=JoinMethod.TEMPORAL,
        evidence_event_ids=("evt_one",),
        recorded_at=NOW,
    )
    refuted = asserted.refute(
        note="human checked the commit",
        evidence_event_ids=("evt_two",),
        recorded_at=NOW + timedelta(seconds=1),
    )

    with MiltonStore(tmp_path / "events.db") as store:
        assert store.append_crosswalk(asserted)
        assert store.append_crosswalk(refuted)
        history = list(store.crosswalk_history(asserted.link_id))

    assert [item.state for item in history] == [JoinState.ASSERTED, JoinState.REFUTED]
    assert history[-1].supersedes == history[0].record_id


def test_activity_projection_traverses_george_fab_and_harness_identity(tmp_path: Path) -> None:
    george = NormalizedEvent.create(
        source=SourceRef("george", "entry-1"),
        occurred_at=NOW,
        recorded_at=NOW,
        payload=OutcomePayload("george.done", OutcomeStatus.SUCCEEDED, "todo-1"),
    )
    fab = NormalizedEvent.create(
        source=SourceRef("fab", "job-1"),
        occurred_at=NOW,
        recorded_at=NOW,
        payload=SessionPayload("widgets", None, "submitted", "codex"),
    )
    codex = NormalizedEvent.create(
        source=SourceRef("codex", "thread-1"),
        occurred_at=NOW,
        recorded_at=NOW,
        payload=SessionPayload("widgets", "/work/widgets", None, "codex"),
    )
    cost = NormalizedEvent.create(
        source=SourceRef("codex", "cost-thread-1"),
        occurred_at=NOW,
        recorded_at=NOW,
        payload=CostPayload(Decimal("0.50"), 100, 20, 5, "openai", "example"),
        session_id=codex.event_id,
    )
    george_to_fab = CrosswalkRecord.create(
        left=ExternalIdentity("george.entry", "entry-1"),
        right=ExternalIdentity("fab.job", "job-1"),
        confidence=1,
        method=JoinMethod.EXPLICIT,
        recorded_at=NOW,
    )
    fab_to_codex = CrosswalkRecord.create(
        left=ExternalIdentity("fab.job", "job-1"),
        right=ExternalIdentity("codex.session", "thread-1"),
        confidence=1,
        method=JoinMethod.EXPLICIT,
        recorded_at=NOW,
    )

    with MiltonStore(tmp_path / "events.db") as store:
        store.append_events((george, fab, codex, cost))
        store.append_crosswalk(george_to_fab)
        store.append_crosswalk(fab_to_codex)
        snapshot = build_activity(store, ExternalIdentity("george.entry", "entry-1"))

        assert snapshot.report.total_cost_usd == Decimal("0.50")
        assert snapshot.report.event_count == 4
        assert {item.namespace for item in snapshot.related_identities} == {
            "george.entry",
            "fab.job",
            "codex.session",
        }
        assert len(snapshot.links) == 2
        assert snapshot.relations == ()
        assert "Trace links:" in snapshot.to_text()

        produced = RelationRecord.create(
            subject=TypedRef("george.entry", "entry-1"),
            predicate=RelationKind.PRODUCED,
            object=TypedRef("fab.job", "job-1"),
            confidence=1,
            method=RelationMethod.EXPLICIT,
            recorded_at=NOW,
        )
        store.append_relation(produced)
        with_relation = build_activity(store, ExternalIdentity("george.entry", "entry-1"))
        assert with_relation.relations == (produced,)
        assert "Directed relations:" in with_relation.to_text()

        store.append_crosswalk(
            fab_to_codex.refute(
                note="receipt was associated with the wrong job",
                recorded_at=NOW + timedelta(seconds=1),
            )
        )
        revised = build_activity(store, ExternalIdentity("george.entry", "entry-1"))
        assert revised.report.total_cost_usd == 0
        assert {item.namespace for item in revised.related_identities} == {
            "george.entry",
            "fab.job",
        }
        assert len(revised.links) == 1


def test_event_family_finds_children_when_window_omits_parent(tmp_path: Path) -> None:
    omitted_parent_id = "evt_omitted"
    child = NormalizedEvent.create(
        source=SourceRef("fab", "terminal:job-1"),
        occurred_at=NOW,
        recorded_at=NOW,
        payload=OutcomePayload("fab.job", OutcomeStatus.SUCCEEDED, "job-1"),
        session_id=omitted_parent_id,
    )
    with MiltonStore(tmp_path / "events.db") as store:
        store.append_event(child)
        assert store.event_family((omitted_parent_id,)) == (child,)


def test_report_filters_time_and_exposes_zero_event_adapter_coverage(tmp_path: Path) -> None:
    with MiltonStore(tmp_path / "events.db") as store:
        store.append_event(cost_event("before"))
        after = replace(
            cost_event("after"),
            occurred_at=NOW + timedelta(days=1),
            recorded_at=NOW + timedelta(days=1),
        )
        store.append_event(after)
        store.record_adapter_run(
            adapter="opencode",
            status="ok",
            content_policy="metadata",
            since_at=None,
            sources_discovered=1,
            sources_read=1,
            sources_unchanged=0,
            sources_outside_window=0,
            sources_failed=0,
            source_records=0,
            malformed_records=0,
            events_inserted=0,
            crosswalks_inserted=0,
            ingested_at=format_datetime(NOW),
        )
        report = store.report(since=format_datetime(NOW + timedelta(hours=12)))

    assert report.event_count == 1
    assert report.source_coverage["opencode"].status == "ok"
    assert report.source_coverage["opencode"].sources_read == 1
    assert "opencode: ok; 1 read" in report.to_text()


@pytest.mark.parametrize("failure", ["conflict", "reader", "open"])
def test_ingest_batches_preserve_prefix_and_retry_while_other_sources_continue(
    tmp_path: Path,
    failure: str,
) -> None:
    class BrokenSource(PiAdapter):
        def read(
            self,
            source: Path,
            *,
            content_policy: ContentPolicy = ContentPolicy.METADATA,
            since: datetime | None = None,
            until: datetime | None = None,
        ) -> SourceRead:
            if source.stem == "a" and failure == "open":
                raise OSError("unreadable")

            def records() -> Iterator[AdapterRecord]:
                if source.stem == "b":
                    yield cost_event("neighbor")
                    return
                for index in range(258):
                    yield cost_event(str(index))
                if failure == "reader":
                    raise OSError("read interrupted")
                yield replace(cost_event("257"), occurred_at=NOW + timedelta(seconds=1))

            return SourceRead(records(), ReadStats())

    for name in ("a", "b"):
        (tmp_path / f"{name}.jsonl").touch()
    with MiltonStore(tmp_path / "store.db") as store:
        ingestor = Ingestor(store)
        first = ingestor.run([BrokenSource()], roots={"pi": [tmp_path]}).adapters[0]
        assert first.sources_failed == 1 and first.sources_read == 1
        assert first.events_inserted == (1 if failure == "open" else 259)
        assert len(list(store.events())) == first.events_inserted
        second = ingestor.run([BrokenSource()], roots={"pi": [tmp_path]}).adapters[0]
        assert second.sources_failed == 1 and second.sources_unchanged == 1
        assert second.events_inserted == 0
        assert second.replayed == (0 if failure == "open" else 258)


def _directory_state(directory: Path) -> dict[str, tuple[bytes, int]]:
    return {
        item.name: (item.read_bytes(), item.stat().st_mtime_ns)
        for item in directory.iterdir()
        if item.is_file()
    }


@pytest.fixture
def snapshot_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "tmp"
    root.mkdir()
    monkeypatch.setenv("TMPDIR", str(root))
    monkeypatch.setattr(tempfile, "tempdir", None)
    return root


_HOLD_OPEN = """
import sys
from milton.store import MiltonStore
store = MiltonStore(sys.argv[1], read_only=True)
print("open", flush=True)
sys.stdin.read()
"""


def _hold_open(path: Path) -> subprocess.Popen[str]:
    source = str(Path(__file__).parents[1] / "src")
    process = subprocess.Popen(
        [sys.executable, "-c", _HOLD_OPEN, str(path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONPATH": source},
    )
    assert process.stdout is not None
    assert process.stdout.readline() == "open\n"
    return process


@pytest.mark.skipif(sys.platform == "win32", reason="needs flock")
@pytest.mark.parametrize("kill_signal", [signal.SIGTERM, signal.SIGKILL])
def test_killed_reader_is_reclaimed_but_live_and_unowned_copies_are_kept(
    tmp_path: Path, snapshot_root: Path, kill_signal: signal.Signals
) -> None:
    path = tmp_path / "events.db"
    with MiltonStore(path) as store:
        store.append_event(cost_event())
    legacy = snapshot_root / "milton-readonly-legacy"
    legacy.mkdir()
    (legacy / "events.db").write_bytes(b"made by an earlier version")

    killed = _hold_open(path)
    (abandoned,) = set(snapshot_root.iterdir()) - {legacy}
    killed.send_signal(kill_signal)
    killed.communicate()
    assert (abandoned / "events.db").exists()

    live = _hold_open(path)
    try:
        assert not abandoned.exists()
        (in_use,) = set(snapshot_root.iterdir()) - {legacy}
        with MiltonStore(path, read_only=True) as reader:
            assert len(list(reader.events())) == 1
            assert (in_use / "events.db").exists()
        assert set(snapshot_root.iterdir()) == {legacy, in_use}
    finally:
        live.communicate(input="")
    assert set(snapshot_root.iterdir()) == {legacy}


def test_immutable_read_uses_the_source_and_leaves_no_files(
    tmp_path: Path, snapshot_root: Path
) -> None:
    # Characters that mean something in a SQLite URI must stay part of the path.
    directory = tmp_path / "a?b#c%20d"
    path = directory / "events.db"
    with MiltonStore(path) as store:
        store.append_event(cost_event())
    before = _directory_state(directory)
    with MiltonStore(path, read_only=True, immutable=True) as reader:
        assert len(list(reader.events())) == 1
        assert list(snapshot_root.iterdir()) == []
        assert _directory_state(directory) == before
    assert _directory_state(directory) == before


def test_immutable_read_includes_wal_content(tmp_path: Path, snapshot_root: Path) -> None:
    directory = tmp_path / "source"
    path = directory / "events.db"
    with MiltonStore(path) as writer:
        writer.append_event(cost_event())
        before = _directory_state(directory)
        assert before["events.db-wal"][0]
        with MiltonStore(path, read_only=True, immutable=True) as reader:
            assert len(list(reader.events())) == 1
        assert _directory_state(directory) == before
    assert list(snapshot_root.iterdir()) == []


def test_immutable_requires_read_only(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="read_only"):
        MiltonStore(tmp_path / "events.db", immutable=True)
    assert not (tmp_path / "events.db").exists()


def test_append_events_from_matches_append_event(tmp_path: Path) -> None:
    shared, clash, fresh = cost_event("shared"), cost_event("clash"), cost_event("fresh")
    changed = replace(clash, recorded_at=clash.recorded_at + timedelta(minutes=1))
    with MiltonStore(tmp_path / "source.db") as source:
        source.append_events([shared, changed, fresh])
        with MiltonStore(tmp_path / "target.db") as target:
            target.append_events([shared, clash])
            assert target.append_events_from(source) == (1, 1, 1)
            # The existing record wins over a conflicting one.
            assert target.get_event(clash.event_id) == clash
            assert {event.event_id for event in target.events()} == {
                shared.event_id,
                clash.event_id,
                fresh.event_id,
            }


def test_append_events_from_counts_a_native_identity_clash(tmp_path: Path) -> None:
    event = cost_event("same-native-id")
    with (
        MiltonStore(tmp_path / "source.db") as source,
        MiltonStore(tmp_path / "target.db") as target,
    ):
        source.append_event(event)
        target.append_event(event)
        target._connection.execute("UPDATE events SET event_id = 'other'")
        target._connection.commit()
        assert target.append_events_from(source) == (0, 0, 1)


@pytest.mark.parametrize("old_side", ["source.db", "target.db"])
def test_append_events_from_matches_an_older_document(tmp_path: Path, old_side: str) -> None:
    event = cost_event()
    raw = event.to_dict()
    payload = raw["payload"]
    assert isinstance(payload, dict)
    for added_later in ("basis", "kind", "accounting_key"):
        payload.pop(added_later, None)
    old = canonical_json(raw)
    assert old != canonical_json(event.to_dict())
    for name in ("source.db", "target.db"):
        with MiltonStore(tmp_path / name) as store:
            store.append_event(event)
            if name == old_side:
                store._connection.execute("UPDATE events SET document_json = ?", (old,))
                store._connection.commit()
    with (
        MiltonStore(tmp_path / "source.db") as source,
        MiltonStore(tmp_path / "target.db") as target,
    ):
        assert target.append_events_from(source) == (0, 1, 0)


def test_append_events_from_rejects_an_unreadable_collision(tmp_path: Path) -> None:
    event = cost_event()
    with (
        MiltonStore(tmp_path / "source.db") as source,
        MiltonStore(tmp_path / "target.db") as target,
    ):
        source.append_event(event)
        target.append_event(event)
        unreadable = canonical_json({**event.to_dict(), "schema_version": 2})
        source._connection.execute("UPDATE events SET document_json = ?", (unreadable,))
        source._connection.commit()
        with pytest.raises(ValidationError):
            target.append_events_from(source)


def test_preloaded_events_match_the_store_window(tmp_path: Path) -> None:
    # A whole second is shorter text than a fractional one, and text order puts
    # it later. The in-memory window must agree with the SQL either way.
    with MiltonStore(tmp_path / "events.db") as store:
        for index, offset in enumerate((-1.0, 0.0, 0.5, 1.0)):
            at = NOW + timedelta(seconds=offset)
            store.append_event(replace(cost_event(f"cost-{index}"), occurred_at=at))
        loaded = tuple(store.events())
        for since in (None, format_datetime(NOW), format_datetime(NOW + timedelta(seconds=0.5))):
            assert events_since(loaded, since) == tuple(store.events(since=since))
            for prices in (None, PriceTable.builtin()):
                assert (
                    store.outcome_attribution(since=since, notional=prices, events=loaded).to_dict()
                    == store.outcome_attribution(since=since, notional=prices).to_dict()
                )
