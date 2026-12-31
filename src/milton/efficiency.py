"""Deterministic token and tool efficiency projection across Somm and harnesses."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

from milton.accounting import select_token_events
from milton.model import (
    CallStatus,
    CostPayload,
    EventKind,
    JsonValue,
    NormalizedEvent,
    SessionPayload,
    ToolCallPayload,
    format_datetime,
)

EFFICIENCY_SCHEMA_VERSION = 1
DEFAULT_OVERSIZED_TOOL_CHARS = 10_000
DEFAULT_TOP_LIMIT = 10


def _input_includes_cached(provider: str | None, adapter: str) -> bool:
    """OpenAI/Codex report cached input as a subset of input_tokens; Anthropic separates them."""

    norm_provider = (provider or "").strip().lower()
    if norm_provider == "openai":
        return True
    if norm_provider == "anthropic":
        return False
    return adapter == "codex"


def _token_parts(payload: CostPayload, adapter: str) -> tuple[int, int, int, int, int, int]:
    """Return (uncached_in, cached_in, cache_write, total_in, output, reasoning)."""

    raw_in = payload.input_tokens or 0
    cached_in = payload.cached_input_tokens or 0
    cache_write = payload.cache_write_tokens or 0
    output = payload.output_tokens or 0
    reasoning = payload.reasoning_tokens or 0
    if _input_includes_cached(payload.provider, adapter):
        uncached_in = max(0, raw_in - cached_in)
        total_in = max(raw_in, cached_in) + cache_write
    else:
        uncached_in = raw_in
        total_in = raw_in + cached_in + cache_write
    return (uncached_in, cached_in, cache_write, total_in, output, reasoning)


def _ratio(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator, 6)


def _tool_output_chars(event: NormalizedEvent, payload: ToolCallPayload) -> int | None:
    """Size of a tool result without its inline images."""

    meta = event.attributes.get("output_metadata")
    if isinstance(meta, dict):
        chars = meta.get("chars")
        if isinstance(chars, int) and chars >= 0:
            image_chars = meta.get("image_chars")
            return max(0, chars - image_chars) if isinstance(image_chars, int) else chars
    if isinstance(payload.output, str):
        return len(payload.output)
    return None


def _tool_images(event: NormalizedEvent) -> int:
    meta = event.attributes.get("output_metadata")
    images = meta.get("images") if isinstance(meta, dict) else None
    return images if isinstance(images, int) else 0


@dataclass(frozen=True, slots=True)
class EfficiencyBucket:
    calls: int
    sessions: int
    uncached_input_tokens: int
    cached_input_tokens: int
    cache_write_tokens: int
    total_input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    fresh_tokens: int
    cache_read_ratio: float | None
    reasoning_share: float | None
    tool_calls: int
    tool_failures: int
    tool_failure_rate: float | None
    tool_output_chars: int
    oversized_tool_calls: int
    tool_images: int

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "calls": self.calls,
            "sessions": self.sessions,
            "tokens": {
                "uncached_input": self.uncached_input_tokens,
                "cached_input": self.cached_input_tokens,
                "cache_write": self.cache_write_tokens,
                "total_input": self.total_input_tokens,
                "output": self.output_tokens,
                "reasoning": self.reasoning_tokens,
                "fresh_burn": self.fresh_tokens,
            },
            "cache_read_ratio": self.cache_read_ratio,
            "reasoning_share": self.reasoning_share,
            "tools": {
                "calls": self.tool_calls,
                "failures": self.tool_failures,
                "failure_rate": self.tool_failure_rate,
                "output_chars": self.tool_output_chars,
                "oversized_calls": self.oversized_tool_calls,
                "images": self.tool_images,
            },
        }


@dataclass(frozen=True, slots=True)
class ModelEfficiencyRow:
    adapter: str
    model: str
    bucket: EfficiencyBucket

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "adapter": self.adapter,
            "model": self.model,
            **self.bucket.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class SessionEfficiencyRow:
    session_id: str
    adapter: str
    project: str | None
    models: tuple[str, ...]
    turns: int
    bucket: EfficiencyBucket

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "session_id": self.session_id,
            "adapter": self.adapter,
            "project": self.project,
            "models": list(self.models),
            "turns": self.turns,
            **self.bucket.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class ToolEfficiencyRow:
    adapter: str
    tool_name: str
    calls: int
    failures: int
    failure_rate: float | None
    output_chars: int
    max_output_chars: int
    oversized_calls: int
    images: int

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "adapter": self.adapter,
            "tool_name": self.tool_name,
            "calls": self.calls,
            "failures": self.failures,
            "failure_rate": self.failure_rate,
            "output_chars": self.output_chars,
            "max_output_chars": self.max_output_chars,
            "oversized_calls": self.oversized_calls,
            "images": self.images,
        }


@dataclass(frozen=True, slots=True)
class EfficiencyProjection:
    first_event_at: datetime | None
    last_event_at: datetime | None
    adapter_filter: str | None
    oversized_tool_chars: int
    overall: EfficiencyBucket
    by_adapter: dict[str, EfficiencyBucket] = field(default_factory=dict)
    by_model: tuple[ModelEfficiencyRow, ...] = field(default_factory=tuple)
    top_sessions: tuple[SessionEfficiencyRow, ...] = field(default_factory=tuple)
    top_tools: tuple[ToolEfficiencyRow, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "schema_version": EFFICIENCY_SCHEMA_VERSION,
            "period": {
                "start": format_datetime(self.first_event_at) if self.first_event_at else None,
                "end": format_datetime(self.last_event_at) if self.last_event_at else None,
            },
            "adapter_filter": self.adapter_filter,
            "oversized_tool_chars": self.oversized_tool_chars,
            "overall": self.overall.to_dict(),
            "by_adapter": {
                name: bucket.to_dict() for name, bucket in sorted(self.by_adapter.items())
            },
            "by_model": [row.to_dict() for row in self.by_model],
            "top_sessions": [row.to_dict() for row in self.top_sessions],
            "top_tools": [row.to_dict() for row in self.top_tools],
        }

    def to_text(self) -> str:
        lines: list[str] = ["Milton Efficiency Projection"]
        if self.first_event_at and self.last_event_at:
            lines.append(
                f"Period: {format_datetime(self.first_event_at)}"
                f" .. {format_datetime(self.last_event_at)}"
            )
        if self.adapter_filter:
            lines.append(f"Adapter filter: {self.adapter_filter}")
        ov = self.overall
        cr = f"{ov.cache_read_ratio * 100:.1f}%" if ov.cache_read_ratio is not None else "n/a"
        rs = f"{ov.reasoning_share * 100:.1f}%" if ov.reasoning_share is not None else "n/a"
        lines.append(
            f"Overall: calls={ov.calls} sessions={ov.sessions} "
            f"fresh={ov.fresh_tokens:,} cached={ov.cached_input_tokens:,} "
            f"cache_hit={cr} out={ov.output_tokens:,} reasoning={ov.reasoning_tokens:,} ({rs})"
        )
        lines.append(
            f"Tools: calls={ov.tool_calls} failures={ov.tool_failures} "
            f"oversized(>={self.oversized_tool_chars:,}c)={ov.oversized_tool_calls} "
            f"output_chars={ov.tool_output_chars:,}"
        )
        if self.by_adapter:
            lines.append("")
            lines.append("By adapter:")
            for name, bucket in sorted(
                self.by_adapter.items(), key=lambda item: (-item[1].fresh_tokens, item[0])
            ):
                acr = (
                    f"{bucket.cache_read_ratio * 100:.1f}%"
                    if bucket.cache_read_ratio is not None
                    else "n/a"
                )
                lines.append(
                    f"  {name:14s} calls={bucket.calls:6d} sess={bucket.sessions:4d} "
                    f"fresh={bucket.fresh_tokens:12,d} cache_hit={acr:>5s} "
                    f"out={bucket.output_tokens:10,d} tool_fail={bucket.tool_failures:4d} "
                    f"oversized={bucket.oversized_tool_calls:4d}"
                )
        if self.by_model:
            lines.append("")
            lines.append("Top models by fresh token burn:")
            for row in self.by_model[:15]:
                b = row.bucket
                mcr = (
                    f"{b.cache_read_ratio * 100:.1f}%" if b.cache_read_ratio is not None else "n/a"
                )
                lines.append(
                    f"  {row.adapter:12s} {row.model:30s} calls={b.calls:6d} "
                    f"fresh={b.fresh_tokens:12,d} cache_hit={mcr:>5s} "
                    f"out={b.output_tokens:10,d} reas={b.reasoning_tokens:9,d}"
                )
        if self.top_sessions:
            lines.append("")
            lines.append("Top sessions by fresh token burn:")
            for srow in self.top_sessions:
                b = srow.bucket
                scr = (
                    f"{b.cache_read_ratio * 100:.1f}%" if b.cache_read_ratio is not None else "n/a"
                )
                proj = srow.project or "-"
                lines.append(
                    f"  {srow.session_id} {srow.adapter:11s} proj={proj:18s} "
                    f"fresh={b.fresh_tokens:10,d} cache_hit={scr:>5s} "
                    f"turns={srow.turns:4d} tools={b.tool_calls:4d} "
                    f"oversized={b.oversized_tool_calls:3d}"
                )
        if self.top_tools:
            lines.append("")
            lines.append("Top tools by output volume:")
            for trow in self.top_tools:
                fr = f"{trow.failure_rate * 100:.1f}%" if trow.failure_rate is not None else "n/a"
                lines.append(
                    f"  {trow.adapter:12s} {trow.tool_name:24s} calls={trow.calls:6d} "
                    f"fail={trow.failures:4d} ({fr:>5s}) "
                    f"oversized={trow.oversized_calls:4d} chars={trow.output_chars:12,d}"
                    + (f" images={trow.images:,d}" if trow.images else "")
                )
        return "\n".join(lines)


@dataclass(slots=True)
class _Accumulator:
    calls: int = 0
    sessions: set[str] = field(default_factory=set)
    uncached_in: int = 0
    cached_in: int = 0
    cache_write: int = 0
    total_in: int = 0
    output: int = 0
    reasoning: int = 0
    tool_calls: int = 0
    tool_failures: int = 0
    tool_output_chars: int = 0
    oversized_tool_calls: int = 0
    tool_images: int = 0

    def add_cost(
        self,
        *,
        uncached_in: int,
        cached_in: int,
        cache_write: int,
        total_in: int,
        output: int,
        reasoning: int,
        session_id: str | None,
    ) -> None:
        self.calls += 1
        self.uncached_in += uncached_in
        self.cached_in += cached_in
        self.cache_write += cache_write
        self.total_in += total_in
        self.output += output
        self.reasoning += reasoning
        if session_id:
            self.sessions.add(session_id)

    def add_tool(
        self,
        *,
        failed: bool,
        output_chars: int | None,
        images: int,
        oversized_threshold: int,
        session_id: str | None,
    ) -> None:
        self.tool_calls += 1
        self.tool_images += images
        if failed:
            self.tool_failures += 1
        if output_chars is not None:
            self.tool_output_chars += output_chars
            if output_chars >= oversized_threshold:
                self.oversized_tool_calls += 1
        if session_id:
            self.sessions.add(session_id)

    def freeze(self) -> EfficiencyBucket:
        fresh = self.uncached_in + self.cache_write + self.output
        return EfficiencyBucket(
            calls=self.calls,
            sessions=len(self.sessions),
            uncached_input_tokens=self.uncached_in,
            cached_input_tokens=self.cached_in,
            cache_write_tokens=self.cache_write,
            total_input_tokens=self.total_in,
            output_tokens=self.output,
            reasoning_tokens=self.reasoning,
            fresh_tokens=fresh,
            cache_read_ratio=_ratio(self.cached_in, self.total_in),
            reasoning_share=_ratio(self.reasoning, self.output),
            tool_calls=self.tool_calls,
            tool_failures=self.tool_failures,
            tool_failure_rate=_ratio(self.tool_failures, self.tool_calls),
            tool_output_chars=self.tool_output_chars,
            oversized_tool_calls=self.oversized_tool_calls,
            tool_images=self.tool_images,
        )


@dataclass(slots=True)
class _ToolAccumulator:
    calls: int = 0
    failures: int = 0
    output_chars: int = 0
    max_output_chars: int = 0
    oversized_calls: int = 0
    images: int = 0


def build_efficiency(
    events: Iterable[NormalizedEvent],
    *,
    adapter: str | None = None,
    oversized_tool_chars: int = DEFAULT_OVERSIZED_TOOL_CHARS,
    top_sessions: int = DEFAULT_TOP_LIMIT,
    top_tools: int = DEFAULT_TOP_LIMIT,
) -> EfficiencyProjection:
    """Build a deterministic token- and tool-efficiency projection over normalized events."""

    all_events = [event for event in events if adapter is None or event.source.adapter == adapter]
    first_at: datetime | None = None
    last_at: datetime | None = None
    session_meta: dict[str, tuple[str, str | None]] = {}
    session_turns: dict[str, int] = {}
    session_models: dict[str, set[str]] = {}

    overall = _Accumulator()
    by_adapter: dict[str, _Accumulator] = {}
    by_model: dict[tuple[str, str], _Accumulator] = {}
    by_session: dict[str, _Accumulator] = {}
    by_tool: dict[tuple[str, str], _ToolAccumulator] = {}

    for event in all_events:
        if first_at is None or event.occurred_at < first_at:
            first_at = event.occurred_at
        if last_at is None or event.occurred_at > last_at:
            last_at = event.occurred_at
        if event.kind is EventKind.SESSION and isinstance(event.payload, SessionPayload):
            sid = event.session_id or event.event_id
            session_meta[sid] = (event.source.adapter, event.payload.project)
        elif event.kind is EventKind.TURN and event.session_id:
            session_turns[event.session_id] = session_turns.get(event.session_id, 0) + 1
        elif event.kind is EventKind.TOOL_CALL and isinstance(event.payload, ToolCallPayload):
            ev_adapter = event.source.adapter
            failed = event.payload.status is CallStatus.FAILED
            out_chars = _tool_output_chars(event, event.payload)
            images = _tool_images(event)
            overall.add_tool(
                failed=failed,
                output_chars=out_chars,
                images=images,
                oversized_threshold=oversized_tool_chars,
                session_id=event.session_id,
            )
            by_adapter.setdefault(ev_adapter, _Accumulator()).add_tool(
                failed=failed,
                output_chars=out_chars,
                images=images,
                oversized_threshold=oversized_tool_chars,
                session_id=event.session_id,
            )
            if event.session_id:
                session_meta.setdefault(event.session_id, (ev_adapter, None))
                by_session.setdefault(event.session_id, _Accumulator()).add_tool(
                    failed=failed,
                    output_chars=out_chars,
                    images=images,
                    oversized_threshold=oversized_tool_chars,
                    session_id=event.session_id,
                )
            tname = (event.payload.tool_name or "unknown").strip() or "unknown"
            tacc = by_tool.setdefault((ev_adapter, tname), _ToolAccumulator())
            tacc.calls += 1
            tacc.images += images
            if failed:
                tacc.failures += 1
            if out_chars is not None:
                tacc.output_chars += out_chars
                if out_chars > tacc.max_output_chars:
                    tacc.max_output_chars = out_chars
                if out_chars >= oversized_tool_chars:
                    tacc.oversized_calls += 1

    for event in select_token_events(all_events):
        payload = event.payload
        if not isinstance(payload, CostPayload):  # pragma: no cover - select_token_events filters
            continue
        ev_adapter = event.source.adapter
        model = (payload.model or "unknown").strip() or "unknown"
        uncached_in, cached_in, cache_write, total_in, output, reasoning = _token_parts(
            payload, ev_adapter
        )
        overall.add_cost(
            uncached_in=uncached_in,
            cached_in=cached_in,
            cache_write=cache_write,
            total_in=total_in,
            output=output,
            reasoning=reasoning,
            session_id=event.session_id,
        )
        by_adapter.setdefault(ev_adapter, _Accumulator()).add_cost(
            uncached_in=uncached_in,
            cached_in=cached_in,
            cache_write=cache_write,
            total_in=total_in,
            output=output,
            reasoning=reasoning,
            session_id=event.session_id,
        )
        by_model.setdefault((ev_adapter, model), _Accumulator()).add_cost(
            uncached_in=uncached_in,
            cached_in=cached_in,
            cache_write=cache_write,
            total_in=total_in,
            output=output,
            reasoning=reasoning,
            session_id=event.session_id,
        )
        if event.session_id:
            session_meta.setdefault(event.session_id, (ev_adapter, None))
            session_models.setdefault(event.session_id, set()).add(model)
            by_session.setdefault(event.session_id, _Accumulator()).add_cost(
                uncached_in=uncached_in,
                cached_in=cached_in,
                cache_write=cache_write,
                total_in=total_in,
                output=output,
                reasoning=reasoning,
                session_id=event.session_id,
            )

    model_rows = tuple(
        sorted(
            (
                ModelEfficiencyRow(adapter=k[0], model=k[1], bucket=acc.freeze())
                for k, acc in by_model.items()
            ),
            key=lambda r: (-r.bucket.fresh_tokens, -r.bucket.calls, r.adapter, r.model),
        )
    )
    session_rows = tuple(
        sorted(
            (
                SessionEfficiencyRow(
                    session_id=sid,
                    adapter=session_meta.get(sid, ("unknown", None))[0],
                    project=session_meta.get(sid, ("unknown", None))[1],
                    models=tuple(sorted(session_models.get(sid, set()))),
                    turns=session_turns.get(sid, 0),
                    bucket=acc.freeze(),
                )
                for sid, acc in by_session.items()
            ),
            key=lambda r: (-r.bucket.fresh_tokens, -r.bucket.tool_output_chars, r.session_id),
        )[: max(0, top_sessions)]
    )
    tool_rows = tuple(
        sorted(
            (
                ToolEfficiencyRow(
                    adapter=k[0],
                    tool_name=k[1],
                    calls=acc.calls,
                    failures=acc.failures,
                    failure_rate=_ratio(acc.failures, acc.calls),
                    output_chars=acc.output_chars,
                    max_output_chars=acc.max_output_chars,
                    oversized_calls=acc.oversized_calls,
                    images=acc.images,
                )
                for k, acc in by_tool.items()
            ),
            key=lambda r: (-r.output_chars, -r.oversized_calls, -r.calls, r.adapter, r.tool_name),
        )[: max(0, top_tools)]
    )

    return EfficiencyProjection(
        first_event_at=first_at,
        last_event_at=last_at,
        adapter_filter=adapter,
        oversized_tool_chars=oversized_tool_chars,
        overall=overall.freeze(),
        by_adapter={name: acc.freeze() for name, acc in sorted(by_adapter.items())},
        by_model=model_rows,
        top_sessions=session_rows,
        top_tools=tool_rows,
    )
