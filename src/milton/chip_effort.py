"""Measure model work behind accepted ChipSocket answers using exact Somm coordinates."""

from __future__ import annotations

import gzip
import json
import math
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from milton.adapters._sqlite import connect_readonly
from milton.errors import MiltonError
from milton.model import JsonValue

SCHEMA = "milton.chipsocket-effort/v1"
RECEIPT_SCHEMA = "chip.socket-receipt/v0alpha1"


@dataclass(frozen=True, slots=True)
class _Winner:
    call_id: str | None
    cached: bool
    provider: str | None
    model: str | None
    elapsed_ms: float | None


def chip_effort(
    files: Sequence[Path],
    ledger: Path,
    *,
    socket: str,
    project: str,
    since: datetime | None = None,
    until: datetime | None = None,
) -> dict[str, JsonValue]:
    coverage: Counter[str] = Counter()
    terminals: Counter[str] = Counter()
    model_routes: Counter[str] = Counter()
    answering_members: Counter[str] = Counter()
    outcomes_by_answering_member: dict[str, dict[str, dict[str, Counter[str]]]] = {
        lane: defaultdict(lambda: defaultdict(Counter)) for lane in ("attempts", "shadows")
    }
    cached_model_answers: Counter[str] = Counter()
    cached_shadow_values: dict[str, Counter[str]] = defaultdict(Counter)
    member_outcomes: dict[str, dict[str, Counter[str]]] = {
        "attempts": defaultdict(Counter),
        "shadows": defaultdict(Counter),
    }
    winners: dict[str, _Winner] = {}
    seen: set[str] = set()
    for path in files:
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                try:
                    receipt = json.loads(line)
                except json.JSONDecodeError:
                    coverage["unreadable_lines"] += 1
                    continue
                if (
                    not isinstance(receipt, dict)
                    or receipt.get("schema") != RECEIPT_SCHEMA
                    or receipt.get("socket") != socket
                ):
                    coverage["out_of_scope_receipts"] += 1
                    continue
                if since is not None or until is not None:
                    ended_at = _ended_at(receipt)
                    if ended_at is None:
                        coverage["missing_or_invalid_end_time"] += 1
                        continue
                    if (since is not None and ended_at < since) or (
                        until is not None and ended_at >= until
                    ):
                        coverage["outside_time_window"] += 1
                        continue
                run = _text(receipt.get("run"))
                if not run:
                    coverage["missing_run"] += 1
                    continue
                if run in seen:
                    raise MiltonError(f"duplicate ChipSocket run {run}")
                seen.add(run)
                terminal = _text(receipt.get("terminalReason")) or "unknown"
                terminals[terminal] += 1
                answering_member = _text(receipt.get("answeredBy")) or "unknown"
                answering_members[answering_member] += 1
                for lane, counts in member_outcomes.items():
                    entries = receipt.get(lane)
                    if isinstance(entries, list):
                        for entry in entries:
                            if (
                                isinstance(entry, dict)
                                and (member := _text(entry.get("member")))
                                and member.startswith("model:")
                            ):
                                outcome = _text(entry.get("outcome")) or "unknown"
                                counts[member][outcome] += 1
                                outcomes_by_answering_member[lane][answering_member][member][
                                    outcome
                                ] += 1
                                if lane == "shadows":
                                    meta = entry.get("meta")
                                    if (
                                        outcome == "value"
                                        and isinstance(meta, dict)
                                        and meta.get("cost_basis") == "cached-shadow"
                                    ):
                                        cached_shadow_values[answering_member][member] += 1
                if receipt.get("semanticOutcome") != "answered" or terminal != "answered-by-model":
                    continue
                model_routes[answering_member] += 1
                winner = _winner(receipt, run)
                if winner is None:
                    continue
                if winner.cached:
                    cached_model_answers[answering_member] += 1
                else:
                    winners[run] = winner

    try:
        with closing(connect_readonly(ledger)) as connection:
            calls = _calls(connection, project, sorted(winners))
    except sqlite3.Error as error:
        raise MiltonError(f"unable to read Somm decision call ledger: {error}") from error

    all_tokens = [0, 0]
    winner_tokens = [0, 0]
    outcomes: Counter[str] = Counter()
    recorded_cost: dict[str, Decimal] = defaultdict(Decimal)
    latencies: list[float] = []
    model_answers = sum(model_routes.values())
    cached_answers = sum(cached_model_answers.values())
    joined = 0
    for run, winner in winners.items():
        rows = calls.get(run, [])
        matching = [
            row
            for row in rows
            if row["id"] == winner.call_id
            and row["outcome"] == "ok"
            and (winner.provider is None or row["provider"] == winner.provider)
            and (winner.model is None or row["model"] == winner.model)
        ]
        if len(matching) != 1:
            coverage["unverified_winner"] += 1
            continue
        accepted = matching[0]
        joined += 1
        if winner.elapsed_ms is not None:
            latencies.append(winner.elapsed_ms)
        for index, token_column in enumerate(("tokens_in", "tokens_out")):
            all_tokens[index] += sum(row[token_column] for row in rows)
            winner_tokens[index] += accepted[token_column]
        for row in rows:
            outcomes[row["outcome"]] += 1
            if row["budget_eligible"] and row["cost_usd"] is not None:
                recorded_cost[row["cost_kind"] or "unknown"] += Decimal(str(row["cost_usd"]))

    count = sum(outcomes.values())
    latencies.sort()
    return {
        "schema": SCHEMA,
        "socket": socket,
        "somm_project": project,
        "receipt_end_time_window": {
            "since_inclusive": since.isoformat() if since is not None else None,
            "until_exclusive": until.isoformat() if until is not None else None,
        },
        "receipt_counts": dict(terminals),
        "answering_member_counts": dict(answering_members),
        "model_answer_routes": dict(model_routes),
        **{
            f"{label}_outcomes_by_answering_member": {
                answer: {member: dict(states) for member, states in members.items()}
                for answer, members in outcomes_by_answering_member[lane].items()
            }
            for label, lane in (("attempt", "attempts"), ("shadow", "shadows"))
        },
        "cached_model_answers_by_member": dict(cached_model_answers),
        "cached_shadow_values_by_answering_member": {
            answer: dict(members) for answer, members in cached_shadow_values.items()
        },
        "model_member_outcomes": {
            lane: {member: dict(states) for member, states in counts.items()}
            for lane, counts in member_outcomes.items()
        },
        "coverage": {
            **coverage,
            "model_answers": model_answers,
            "cached_model_answers": cached_answers,
            "without_winner_call_coordinate": model_answers - len(winners) - cached_answers,
            "verified_model_answers": joined,
            "with_elapsed_ms": len(latencies),
        },
        "verified_answers_only": {
            "correlated_calls": count,
            "additional_calls_beyond_winners": count - joined,
            "calls_per_answer": count / joined if joined else None,
            "call_outcomes": dict(outcomes),
            "input_tokens": all_tokens[0],
            "output_tokens": all_tokens[1],
            "winner_input_tokens": winner_tokens[0],
            "winner_output_tokens": winner_tokens[1],
            "p95_elapsed_ms": latencies[math.ceil(len(latencies) * 0.95) - 1]
            if latencies
            else None,
            "somm_recorded_usd_by_kind": {
                kind: str(amount) for kind, amount in recorded_cost.items()
            },
        },
    }


def _calls(
    connection: sqlite3.Connection,
    project: str,
    runs: Sequence[str],
) -> dict[str, list[sqlite3.Row]]:
    # Query the selective run index instead of walking the full production-role index.
    connection.row_factory = sqlite3.Row
    groups: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for offset in range(0, len(runs), 300):
        batch = runs[offset : offset + 300]
        placeholders = ",".join("?" for _ in batch)
        for row in connection.execute(
            f"""
            SELECT id, correlation_id, outcome, provider, model, tokens_in, tokens_out,
                   cost_usd, cost_kind, budget_eligible
            FROM calls
            WHERE correlation_id IN ({placeholders}) AND project = ?
              AND +observation_role = 'production'
            """,
            (*batch, project),
        ):
            groups[row["correlation_id"]].append(row)
    return groups


def _winner(receipt: dict[str, Any], run: str) -> _Winner | None:
    winner = _text(receipt.get("answeredBy"))
    attempts = receipt.get("attempts")
    if winner is None or not isinstance(attempts, list):
        return None
    matching = [
        attempt
        for attempt in attempts
        if isinstance(attempt, dict)
        and attempt.get("member") == winner
        and attempt.get("outcome") == "value"
    ]
    if len(matching) != 1 or not isinstance(meta := matching[0].get("meta"), dict):
        return None
    call_id = _text(meta.get("call_id"))
    source_run = _text(meta.get("source_run"))
    cached = (
        call_id is None
        and meta.get("cost_basis") == "cached-decision"
        and source_run is not None
        and source_run != run
    )
    if call_id is None and not cached:
        return None
    timing = receipt.get("timing")
    elapsed_ms = timing.get("totalMs") if isinstance(timing, dict) else None
    return _Winner(
        call_id,
        cached,
        _text(meta.get("provider")),
        _text(meta.get("model")),
        float(elapsed_ms)
        if isinstance(elapsed_ms, (float, int))
        and not isinstance(elapsed_ms, bool)
        and math.isfinite(elapsed_ms)
        and elapsed_ms >= 0
        else None,
    )


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _ended_at(receipt: dict[str, Any]) -> datetime | None:
    timing = receipt.get("timing")
    value = _text(timing.get("endedAt")) if isinstance(timing, dict) else None
    if value is None:
        return None
    try:
        ended_at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return ended_at if ended_at.tzinfo is not None else None
