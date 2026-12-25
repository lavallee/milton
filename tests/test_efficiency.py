"""Tests for Milton's deterministic token and tool efficiency projection."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from milton.adapters.base import ContentPolicy, protected_json, protected_tool_output
from milton.cli import main
from milton.efficiency import build_efficiency
from milton.model import (
    CallStatus,
    CostAccuracy,
    CostBasis,
    CostKeyScope,
    CostKind,
    CostObservationRole,
    CostPayload,
    EventKind,
    JsonValue,
    NormalizedEvent,
    SessionPayload,
    SourceRef,
    ToolCallPayload,
    TurnPayload,
    coverage_for,
)
from milton.store import MiltonStore


def _ts(minute: int) -> datetime:
    return datetime(2026, 12, 6, 12, minute, 0, tzinfo=UTC)


def _ev(
    event_id: str,
    minute: int,
    adapter: str,
    native_id: str,
    payload: SessionPayload | CostPayload | TurnPayload | ToolCallPayload,
    *,
    session_id: str | None = None,
    attributes: dict[str, JsonValue] | None = None,
) -> NormalizedEvent:
    kind_map = {
        SessionPayload: EventKind.SESSION,
        CostPayload: EventKind.COST,
        TurnPayload: EventKind.TURN,
        ToolCallPayload: EventKind.TOOL_CALL,
    }
    return NormalizedEvent(
        event_id=event_id,
        kind=kind_map[type(payload)],
        occurred_at=_ts(minute),
        recorded_at=_ts(minute),
        source=SourceRef(adapter=adapter, native_id=native_id),
        payload=payload,
        coverage=coverage_for(payload),
        session_id=session_id,
        attributes=attributes or {},
    )


def _sample_events() -> list[NormalizedEvent]:
    codex_session = _ev(
        "evt_sess_codex",
        0,
        "codex",
        "session:c1",
        SessionPayload(
            project="alden",
            working_directory="/tmp/alden",
            status="completed",
            harness="codex",
        ),
        session_id="evt_sess_codex",
    )
    # OpenAI/Codex reports cached_input_tokens as a subset of input_tokens:
    # 1000 input (800 cached -> 200 uncached), 100 output (40 reasoning).
    codex_cost = _ev(
        "evt_cost_codex_1",
        1,
        "codex",
        "usage:c1:1",
        CostPayload(
            amount_usd=None,
            input_tokens=1000,
            output_tokens=100,
            cached_input_tokens=800,
            cache_write_tokens=None,
            reasoning_tokens=40,
            provider="openai",
            model="gpt-6.2-sol",
            accounting_key="codex.usage=c1:1",
            accounting_key_scope=CostKeyScope.SOURCE,
        ),
        session_id="evt_sess_codex",
    )
    # Duplicate rollup row that must be excluded by select_token_events.
    codex_rollup = _ev(
        "evt_cost_codex_rollup",
        2,
        "codex",
        "usage:c1:rollup",
        CostPayload(
            amount_usd=None,
            input_tokens=5000,
            output_tokens=500,
            cached_input_tokens=4000,
            provider="openai",
            model="gpt-6.2-sol",
            observation_role=CostObservationRole.ROLLUP,
        ),
        session_id="evt_sess_codex",
    )
    codex_turn = _ev(
        "evt_turn_codex_1",
        1,
        "codex",
        "turn:c1:1",
        TurnPayload(role="assistant", content=None, content_chars=200),
        session_id="evt_sess_codex",
    )
    codex_tool_big = _ev(
        "evt_tool_codex_1",
        2,
        "codex",
        "tool:c1:1",
        ToolCallPayload(
            tool_name="exec",
            status=CallStatus.SUCCEEDED,
            input=None,
            output=None,
            error=None,
        ),
        session_id="evt_sess_codex",
        attributes={"output_metadata": {"chars": 15000}},
    )
    codex_tool_fail = _ev(
        "evt_tool_codex_2",
        3,
        "codex",
        "tool:c1:2",
        ToolCallPayload(
            tool_name="exec",
            status=CallStatus.FAILED,
            input=None,
            output=None,
            error="exit 1",
        ),
        session_id="evt_sess_codex",
        attributes={"output_metadata": {"chars": 500}},
    )

    # Anthropic/Claude Code reports input_tokens separately from cache_read & cache_write:
    # 50 uncached + 900 cached + 50 cache_write = 1000 total_in, 200 output.
    claude_session = _ev(
        "evt_sess_claude",
        4,
        "claude-code",
        "session:cl1",
        SessionPayload(
            project="milton",
            working_directory="/tmp/milton",
            status="completed",
            harness="claude-code",
        ),
        session_id="evt_sess_claude",
    )
    claude_cost = _ev(
        "evt_cost_claude_1",
        5,
        "claude-code",
        "usage:cl1:1",
        CostPayload(
            amount_usd=None,
            input_tokens=50,
            output_tokens=200,
            cached_input_tokens=900,
            cache_write_tokens=50,
            reasoning_tokens=None,
            provider="anthropic",
            model="claude-opus-5-5",
            accounting_key="anthropic.request=req_1",
            accounting_key_scope=CostKeyScope.SHARED,
        ),
        session_id="evt_sess_claude",
    )
    # Shared-key Somm duplicate of the same request must collapse to one token event.
    somm_dup = _ev(
        "evt_cost_somm_dup",
        5,
        "somm",
        "cost:dup_1",
        CostPayload(
            amount_usd=None,
            input_tokens=50,
            output_tokens=200,
            cached_input_tokens=900,
            cache_write_tokens=50,
            provider="anthropic",
            model="claude-opus-5-5",
            basis=CostBasis.COMPUTED,
            kind=CostKind.UNKNOWN,
            accuracy=CostAccuracy.ESTIMATED,
            authority="somm",
            accounting_key="anthropic.request=req_1",
            accounting_key_scope=CostKeyScope.SHARED,
        ),
        session_id=None,
    )
    return [
        codex_session,
        codex_cost,
        codex_rollup,
        codex_turn,
        codex_tool_big,
        codex_tool_fail,
        claude_session,
        claude_cost,
        somm_dup,
    ]


def test_build_efficiency_provider_conventions_and_dedup() -> None:
    proj = build_efficiency(_sample_events(), oversized_tool_chars=10_000)

    # Deduplicated: 1 codex + 1 shared anthropic (somm wins precedence over claude-code).
    assert proj.overall.calls == 2
    assert proj.overall.uncached_input_tokens == 250  # 200 (codex) + 50 (anthropic)
    assert proj.overall.cached_input_tokens == 1700  # 800 + 900
    assert proj.overall.cache_write_tokens == 50
    assert proj.overall.total_input_tokens == 2000  # 1000 + 1000
    assert proj.overall.output_tokens == 300  # 100 + 200
    assert proj.overall.reasoning_tokens == 40
    assert proj.overall.fresh_tokens == 600  # 250 + 50 + 300
    assert proj.overall.cache_read_ratio == pytest.approx(0.85)
    assert proj.overall.reasoning_share == pytest.approx(40 / 300, rel=1e-5)

    # Tool-call metrics
    assert proj.overall.tool_calls == 2
    assert proj.overall.tool_failures == 1
    assert proj.overall.tool_failure_rate == pytest.approx(0.5)
    assert proj.overall.tool_output_chars == 15500
    assert proj.overall.oversized_tool_calls == 1

    codex = proj.by_adapter["codex"]
    assert codex.cache_read_ratio == pytest.approx(0.8)
    assert codex.uncached_input_tokens == 200
    assert codex.reasoning_share == pytest.approx(0.4)

    assert proj.top_sessions[0].session_id == "evt_sess_codex"
    assert proj.top_sessions[0].project == "alden"
    assert proj.top_sessions[0].turns == 1
    assert proj.top_sessions[0].bucket.oversized_tool_calls == 1

    assert proj.top_tools[0].tool_name == "exec"
    assert proj.top_tools[0].max_output_chars == 15000
    assert proj.top_tools[0].oversized_calls == 1


def test_tool_images_do_not_count_as_output_text() -> None:
    text = {"type": "text", "text": "x" * 50}
    image = {"type": "image", "source": {"type": "base64", "data": "A" * 40_000}}
    codex_image = {"type": "input_image", "image_url": "data:image/png;base64," + "A" * 40_000}

    def tool(name: str, output: object) -> NormalizedEvent:
        _, _, meta = protected_tool_output(output, ContentPolicy.METADATA)
        return _ev(
            f"evt_{name}",
            1,
            "claude-code",
            f"tool:{name}",
            ToolCallPayload(
                tool_name=name, status=CallStatus.SUCCEEDED, input=None, output=None, error=None
            ),
            session_id="evt_s",
            attributes={"output_metadata": meta},
        )

    proj = build_efficiency(
        [
            tool("Read", [text, image, codex_image]),
            tool("Bash", "y" * 20_000),
        ]
    )
    rows = {row.tool_name: row for row in proj.top_tools}
    assert rows["Read"].images == 2
    assert rows["Read"].oversized_calls == 0
    assert 50 <= rows["Read"].output_chars < 200
    assert rows["Bash"].images == 0
    assert rows["Bash"].oversized_calls == 1
    assert proj.overall.tool_images == 2
    assert proj.overall.oversized_tool_calls == 1
    assert "images=2" in proj.to_text()


@pytest.mark.parametrize(
    "value", ["plain", None, [{"type": "text", "text": "a"}], {"type": "image"}]
)
def test_text_tool_output_metadata_is_unchanged(value: object) -> None:
    assert protected_tool_output(value, ContentPolicy.METADATA) == protected_json(
        value, ContentPolicy.METADATA
    )


def test_efficiency_cli_json_and_text(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store_path = tmp_path / "events.db"
    with MiltonStore(store_path) as store:
        store.append_events(_sample_events())

    rc = main(["efficiency", "--store", str(store_path), "--format", "json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema_version"] == 1
    assert payload["overall"]["calls"] == 2
    assert payload["overall"]["tokens"]["fresh_burn"] == 600
    assert payload["top_tools"][0]["tool_name"] == "exec"

    rc_text = main(
        ["efficiency", "--store", str(store_path), "--adapter", "codex", "--format", "text"]
    )
    assert rc_text == 0
    out = capsys.readouterr().out
    assert "Milton Efficiency Projection" in out
    assert "Adapter filter: codex" in out
    assert "gpt-6.2-sol" in out


def test_fleet_snapshot_and_serve_include_efficiency(tmp_path: Path) -> None:
    from milton.fleet import build_snapshot
    from milton.serve import _render_host

    store_path = tmp_path / "events.db"
    with MiltonStore(store_path) as store:
        store.append_events(_sample_events())

    snapshot = build_snapshot(store_path, since=None)
    eff = snapshot["efficiency"]
    assert isinstance(eff, dict)
    overall = eff["overall"]
    assert isinstance(overall, dict)
    tokens = overall["tokens"]
    assert isinstance(tokens, dict)
    assert overall["calls"] == 2
    assert tokens["fresh_burn"] == 600

    html = _render_host("lisbon", {"status": "ok"}, snapshot)
    assert "Efficiency on this host" in html
    assert "Fresh token burn" in html
    assert "85.0%" in html
