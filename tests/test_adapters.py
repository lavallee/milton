import json
import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from milton.adapters import ClaudeCodeAdapter, CodexAdapter, ContentPolicy, built_in_adapters
from milton.crosswalk import CrosswalkRecord
from milton.ingest import Ingestor
from milton.model import (
    CostPayload,
    CoverageStatus,
    EventKind,
    ModelCallPayload,
    NormalizedEvent,
    SessionPayload,
    ToolCallPayload,
    TurnPayload,
)
from milton.store import MiltonStore

FIXTURES = Path(__file__).parent / "fixtures"


def test_codex_adapter_normalizes_real_rollout_shapes_without_content() -> None:
    source = FIXTURES / "codex" / "rollout-2026-07-17T10-00-00-session-1.jsonl"
    read = CodexAdapter().read(source)
    events = [record for record in read.records if isinstance(record, NormalizedEvent)]

    assert [event.kind for event in events].count(EventKind.SESSION) == 1
    assert [event.kind for event in events].count(EventKind.TURN) == 2
    assert [event.kind for event in events].count(EventKind.MODEL_CALL) == 1
    assert [event.kind for event in events].count(EventKind.TOOL_CALL) == 1
    assert [event.kind for event in events].count(EventKind.COST) == 1
    assert [event.kind for event in events].count(EventKind.OUTCOME) == 1
    assert read.stats.malformed_records == 1
    assert read.stats.skipped_records == 1

    turn_events = [event for event in events if isinstance(event.payload, TurnPayload)]
    turns = [
        payload for event in turn_events if isinstance((payload := event.payload), TurnPayload)
    ]
    assert all(payload.content is None for payload in turns)
    assert all(event.coverage["content"] is CoverageStatus.REDACTED for event in turn_events)
    assert all(payload.content_sha256 for payload in turns)

    tool = next(event for event in events if isinstance(event.payload, ToolCallPayload))
    assert isinstance(tool.payload, ToolCallPayload)
    assert tool.payload.input is None
    assert tool.payload.output is None
    assert tool.coverage["input"] is CoverageStatus.REDACTED
    assert tool.attributes is not None
    assert tool.attributes["input_metadata"] != tool.attributes["output_metadata"]

    cost = next(payload for event in events if isinstance((payload := event.payload), CostPayload))
    assert cost.input_tokens == 100
    assert cost.reasoning_tokens == 5
    assert cost.amount_usd is None


def test_codex_full_content_is_explicit_opt_in() -> None:
    source = FIXTURES / "codex" / "rollout-2026-07-17T10-00-00-session-1.jsonl"
    events = [
        record
        for record in CodexAdapter().read(source, content_policy=ContentPolicy.FULL).records
        if isinstance(record, NormalizedEvent)
    ]

    turns = [payload for event in events if isinstance((payload := event.payload), TurnPayload)]
    assert [turn.content for turn in turns] == ["private user request", "private assistant reply"]
    tool = next(
        payload for event in events if isinstance((payload := event.payload), ToolCallPayload)
    )
    assert tool.input == '{"cmd":"private command"}'
    assert tool.output == "private output"


def test_codex_fork_keeps_child_identity_and_links_embedded_parent(tmp_path: Path) -> None:
    sessions_root = tmp_path / "sessions"
    day = sessions_root / "2026" / "07" / "17"
    day.mkdir(parents=True)
    parent_source = day / "rollout-2026-07-17T09-00-00-parent.jsonl"
    parent_rows = [
        {
            "timestamp": "2026-07-17T09:00:00Z",
            "type": "session_meta",
            "payload": {"id": "parent", "cwd": "/work/widgets"},
        },
        {
            "timestamp": "2026-07-17T09:15:00Z",
            "type": "event_msg",
            "payload": {"type": "task_started", "turn_id": "parent-turn"},
        },
    ]
    parent_source.write_text("\n".join(json.dumps(row) for row in parent_rows) + "\n")

    source = day / "rollout-2026-07-17T10-00-00-child.jsonl"
    rows = [
        {
            "timestamp": "2026-07-17T10:00:00Z",
            "type": "session_meta",
            "payload": {
                "id": "child",
                "session_id": "parent",
                "parent_thread_id": "parent",
                "cwd": "/work/widgets",
            },
        },
        {
            "timestamp": "2026-07-17T09:00:00Z",
            "type": "session_meta",
            "payload": {"id": "parent", "cwd": "/work/widgets"},
        },
        {
            "timestamp": "2026-07-17T09:30:00Z",
            "type": "response_item",
            "payload": {
                "type": "message",
                "id": "parent-message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "parent history"}],
            },
        },
        {
            "timestamp": "2026-07-17T10:00:00Z",
            "type": "event_msg",
            "payload": {"type": "task_started", "turn_id": "parent-turn"},
        },
        {
            "timestamp": "2026-07-17T10:00:01Z",
            "type": "event_msg",
            "payload": {"type": "task_started", "turn_id": "child-turn"},
        },
        {
            "timestamp": "2026-07-17T10:01:00Z",
            "type": "response_item",
            "payload": {
                "type": "message",
                "id": "child-message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "child work"}],
            },
        },
    ]
    source.write_text("\n".join(json.dumps(row) for row in rows) + "\n")

    records = list(CodexAdapter().read(source).records)
    events = [record for record in records if isinstance(record, NormalizedEvent)]
    joins = [record for record in records if isinstance(record, CrosswalkRecord)]

    assert [event.source.native_id for event in events] == [
        "child",
        "message:child-message",
        "model:child-message",
    ]
    assert len(joins) == 1
    assert {joins[0].left.value, joins[0].right.value} == {"child", "parent"}

    compacted_source = day / "rollout-2026-07-17T10-00-01-child.jsonl"
    compacted_rows = [rows[0], *rows[2:]]
    compacted_source.write_text("\n".join(json.dumps(row) for row in compacted_rows) + "\n")
    compacted_events = [
        record
        for record in CodexAdapter().read(compacted_source).records
        if isinstance(record, NormalizedEvent)
    ]
    assert [event.source.native_id for event in compacted_events] == [
        "child",
        "message:child-message",
        "model:child-message",
    ]


ROLLOUT = "rollout-2026-07-17T10-00-00-session-1.jsonl"
needs_zstd = pytest.mark.skipif(shutil.which("zstd") is None, reason="needs the zstd command")


def _codex_home(tmp_path: Path) -> tuple[Path, Path, Path]:
    sessions, archived = tmp_path / "sessions", tmp_path / "archived_sessions"
    day = sessions / "2026" / "07" / "17"
    day.mkdir(parents=True)
    archived.mkdir()
    source = day / ROLLOUT
    shutil.copy(FIXTURES / "codex" / ROLLOUT, source)
    return sessions, archived, source


def _compress(source: Path) -> Path:
    subprocess.run(["zstd", "-q", "--rm", str(source)], check=True)
    return source.with_name(f"{source.name}.zst")


@needs_zstd
def test_codex_rescan_after_compression_and_archiving_only_replays(tmp_path: Path) -> None:
    sessions, archived, source = _codex_home(tmp_path)
    roots = {"codex": [sessions, archived]}
    with MiltonStore(tmp_path / "events.db") as store:
        ingestor = Ingestor(store)
        first = ingestor.run([CodexAdapter()], roots=roots).adapters[0]
        assert first.events_inserted > 0

        compressed = _compress(source)
        second = ingestor.run([CodexAdapter()], roots=roots).adapters[0]
        shutil.move(compressed, archived / compressed.name)
        third = ingestor.run([CodexAdapter()], roots=roots).adapters[0]

    for rescan in (second, third):
        assert (rescan.sources_read, rescan.sources_failed) == (1, 0)
        assert rescan.events_inserted == 0
        assert rescan.replayed == first.events_inserted + first.crosswalks_inserted


@needs_zstd
def test_codex_discovers_one_file_per_rollout(tmp_path: Path) -> None:
    sessions, archived, source = _codex_home(tmp_path)
    shutil.copy(source, archived / ROLLOUT)
    _compress(archived / ROLLOUT)
    assert list(CodexAdapter().discover([archived, sessions])) == [source]


@needs_zstd
def test_codex_compressed_rollout_outside_the_window_is_not_read(tmp_path: Path) -> None:
    sessions, _, source = _codex_home(tmp_path)
    compressed = _compress(source)
    os.utime(compressed, (0, 0))
    with MiltonStore(tmp_path / "events.db") as store:
        summary = Ingestor(store).run(
            [CodexAdapter()], roots={"codex": [sessions]}, since=datetime(2026, 7, 1, tzinfo=UTC)
        )
    assert summary.adapters[0].sources_outside_window == 1


@needs_zstd
def test_codex_truncated_compressed_rollout_fails_and_is_retried(tmp_path: Path) -> None:
    sessions, _, source = _codex_home(tmp_path)
    compressed = _compress(source)
    content = compressed.read_bytes()
    compressed.write_bytes(content[: len(content) // 2])
    with MiltonStore(tmp_path / "events.db") as store:
        for _ in range(2):
            summary = Ingestor(store).run([CodexAdapter()], roots={"codex": [sessions]})
            assert summary.adapters[0].sources_failed == 1


@needs_zstd
@pytest.mark.parametrize("archive", [False, True])
def test_codex_fork_finds_a_compressed_parent(tmp_path: Path, archive: bool) -> None:
    day = tmp_path / "sessions" / "2026" / "07" / "17"
    day.mkdir(parents=True)

    def row(time: str, kind: str, **payload: object) -> str:
        return json.dumps({"timestamp": f"2026-07-17T{time}Z", "type": kind, "payload": payload})

    parent = day / "rollout-2026-07-17T09-00-00-parent.jsonl"
    parent.write_text(
        row("09:00:00", "session_meta", id="parent")
        + "\n"
        + row("09:15:00", "event_msg", type="task_started", turn_id="parent-turn")
        + "\n"
    )
    compressed = _compress(parent)
    if archive:
        (tmp_path / "archived_sessions").mkdir()
        shutil.move(compressed, tmp_path / "archived_sessions" / compressed.name)

    child = day / "rollout-2026-07-17T10-00-00-child.jsonl"
    text = [{"type": "output_text", "text": "hi"}]
    child.write_text(
        "\n".join(
            [
                row("10:00:00", "session_meta", id="child", parent_thread_id="parent"),
                row("10:00:00", "event_msg", type="task_started", turn_id="parent-turn"),
                row(
                    "10:00:00", "response_item", type="message", id="old", role="user", content=text
                ),
                row("10:00:01", "event_msg", type="task_started", turn_id="child-turn"),
                row(
                    "10:01:00", "response_item", type="message", id="new", role="user", content=text
                ),
            ]
        )
        + "\n"
    )
    events = [r for r in CodexAdapter().read(child).records if isinstance(r, NormalizedEvent)]
    assert [event.source.native_id for event in events] == ["child", "message:new"]


def test_claude_adapter_deduplicates_streamed_message_usage() -> None:
    source = FIXTURES / "claude_code" / "session-1.jsonl"
    read = ClaudeCodeAdapter().read(source)
    events = [record for record in read.records if isinstance(record, NormalizedEvent)]

    model_calls = [
        payload for event in events if isinstance((payload := event.payload), ModelCallPayload)
    ]
    costs = [payload for event in events if isinstance((payload := event.payload), CostPayload)]
    tools = [payload for event in events if isinstance((payload := event.payload), ToolCallPayload)]
    turns = [payload for event in events if isinstance((payload := event.payload), TurnPayload)]

    assert len(model_calls) == 1
    assert len(costs) == 1
    assert len(tools) == 1
    assert len(turns) == 2
    assert costs[0].cached_input_tokens == 30
    assert costs[0].cache_write_tokens == 40
    assert read.stats.malformed_records == 1
    assert all(turn.content is None for turn in turns)
    assert tools[0].input is None
    assert tools[0].output is None


def test_adapter_discovery_accepts_a_file_or_tree() -> None:
    codex = CodexAdapter()
    source = FIXTURES / "codex" / "rollout-2026-07-17T10-00-00-session-1.jsonl"
    assert list(codex.discover([source])) == [source]
    assert list(codex.discover([FIXTURES / "codex"])) == [source]


def test_claude_discovery_excludes_workflow_journals(tmp_path: Path) -> None:
    transcript = tmp_path / "session.jsonl"
    journal = tmp_path / "journal.jsonl"
    transcript.touch()
    journal.touch()

    assert list(ClaudeCodeAdapter().discover([tmp_path])) == [transcript]


def test_claude_subagents_have_distinct_session_identities(tmp_path: Path) -> None:
    sources: list[Path] = []
    for agent_id in ("agent-a", "agent-b"):
        source = tmp_path / f"{agent_id}.jsonl"
        source.write_text(
            '{"type":"user","uuid":"'
            + agent_id
            + '","sessionId":"parent-session","agentId":"'
            + agent_id
            + '","timestamp":"2026-07-17T14:00:00Z",'
            '"isSidechain":true,"message":{"role":"user","content":"hello"}}\n',
            encoding="utf-8",
        )
        sources.append(source)

    sessions: list[NormalizedEvent] = []
    for source in sources:
        sessions.extend(
            event
            for event in ClaudeCodeAdapter().read(source).records
            if isinstance(event, NormalizedEvent) and isinstance(event.payload, SessionPayload)
        )

    assert len({event.event_id for event in sessions}) == 2
    assert {event.source.native_id for event in sessions} == {
        "parent-session:agent:agent-a",
        "parent-session:agent:agent-b",
    }
    assert all(event.attributes["parent_session_id"] == "parent-session" for event in sessions)


def test_codex_active_tool_is_deferred_until_output_is_immutable(tmp_path: Path) -> None:
    source = tmp_path / "rollout-active.jsonl"
    session = {
        "timestamp": "2026-07-17T14:00:00Z",
        "type": "session_meta",
        "payload": {
            "id": "active-session",
            "cwd": "/work/widgets",
            "model_provider": "openai",
        },
    }
    call = {
        "timestamp": "2026-07-17T14:00:01Z",
        "type": "response_item",
        "payload": {
            "type": "custom_tool_call",
            "call_id": "call-1",
            "name": "exec",
            "input": '{"cmd":"private"}',
        },
    }
    source.write_text(
        "\n".join(json.dumps(row) for row in (session, call)) + "\n",
        encoding="utf-8",
    )
    first_events = [
        record
        for record in CodexAdapter().read(source).records
        if isinstance(record, NormalizedEvent)
    ]
    assert not any(isinstance(event.payload, ToolCallPayload) for event in first_events)

    output = {
        "timestamp": "2026-07-17T14:00:02Z",
        "type": "response_item",
        "payload": {
            "type": "custom_tool_call_output",
            "call_id": "call-1",
            "output": "private result",
        },
    }
    source.write_text(
        source.read_text(encoding="utf-8") + json.dumps(output) + "\n",
        encoding="utf-8",
    )
    second_events = [
        record
        for record in CodexAdapter().read(source).records
        if isinstance(record, NormalizedEvent)
    ]
    assert (
        len([event for event in second_events if isinstance(event.payload, ToolCallPayload)]) == 1
    )

    with MiltonStore(tmp_path / "events.db") as store:
        inserted, replayed = store.append_events(first_events)
        assert (inserted, replayed) == (1, 0)
        inserted, replayed = store.append_events(second_events)
        assert (inserted, replayed) == (1, 1)


def test_claude_adapter_skips_untimestamped_request_blobs(tmp_path: Path) -> None:
    source = tmp_path / "session-blob.jsonl"
    lines = (FIXTURES / "claude_code" / "session-1.jsonl").read_text().splitlines()
    blob = {
        "type": "api-request-blob",
        "hash": "abc123",
        "sessionId": "session-1",
        "message": {"role": "user", "content": "request body"},
    }
    untimestamped_turn = {"type": "assistant", "message": {"role": "assistant", "content": []}}
    source.write_text("\n".join([*lines, json.dumps(blob), json.dumps(untimestamped_turn)]) + "\n")
    baseline = ClaudeCodeAdapter().read(FIXTURES / "claude_code" / "session-1.jsonl")
    list(baseline.records)

    read = ClaudeCodeAdapter().read(source)
    list(read.records)

    assert read.stats.skipped_records == baseline.stats.skipped_records + 1
    # A real interaction without a timestamp is still malformed, not skipped.
    assert read.stats.malformed_records == baseline.stats.malformed_records + 1


def test_claude_subagents_sharing_a_prompt_uuid_do_not_collide(tmp_path: Path) -> None:
    root = tmp_path / "project" / "parent-session" / "subagents"
    root.mkdir(parents=True)
    for agent in ("agent-one", "agent-two"):
        record = {
            "type": "user",
            "uuid": "shared-prompt-uuid",
            "sessionId": "parent-session",
            "agentId": agent,
            "isSidechain": True,
            "timestamp": "2026-11-18T19:29:38.378Z",
            "cwd": "/work/project",
            "message": {"role": "user", "content": "Investigate the failing test."},
        }
        (root / f"{agent}.jsonl").write_text(json.dumps(record) + "\n")

    with MiltonStore(tmp_path / "events.db") as store:
        summary = Ingestor(store).run(
            built_in_adapters(["claude-code"]),
            roots={"claude-code": [tmp_path / "project"]},
            content_policy=ContentPolicy.METADATA,
        )
        turns = [event for event in store.events() if event.kind.value == "turn"]

    assert not summary.failed
    assert sorted(event.source.native_id for event in turns) == [
        "message:parent-session:agent:agent-one:shared-prompt-uuid",
        "message:parent-session:agent:agent-two:shared-prompt-uuid",
    ]
