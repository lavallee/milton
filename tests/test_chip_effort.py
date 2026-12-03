import gzip
import json
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from milton.cli import main


def test_chipsocket_effort_requires_a_verified_winner_and_counts_its_retry_work(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    receipts = tmp_path / "receipts.jsonl.gz"
    common = {
        "schema": "chip.socket-receipt/v0alpha1",
        "socket": "gabe.same_event",
        "semanticOutcome": "answered",
        "terminalReason": "answered-by-model",
        "answeredBy": "model:judge",
        "timing": {"totalMs": 200},
    }
    with gzip.open(receipts, "wt") as stream:
        for run, call in [("linked", "winner"), ("legacy", None), ("wrong-project", "wrong")]:
            member: dict[str, object] = {"member": "model:judge", "outcome": "value"}
            if call:
                member["meta"] = {"call_id": call, "model": "qwen"}
            attempts = [member]
            if run == "linked":
                attempts.insert(0, {"member": "model:jev", "outcome": "abstained"})
            stream.write(json.dumps({**common, "run": run, "attempts": attempts}) + "\n")
        for run, source_run in (("reused", "original"), ("self-source", "self-source")):
            field = {
                "member": "model:jev",
                "outcome": "value",
                "costUsd": 0,
                "meta": {"cost_basis": "cached-decision", "source_run": source_run},
            }
            stream.write(
                json.dumps({**common, "run": run, "answeredBy": "model:jev", "attempts": [field]})
                + "\n"
            )
        stream.write(
            json.dumps(
                {
                    **common,
                    "run": "closed",
                    "terminalReason": "answered-by-code",
                }
            )
            + "\n"
        )
    ledger = tmp_path / "calls.sqlite"
    with sqlite3.connect(ledger) as connection:
        connection.executescript("""
            CREATE TABLE calls (id TEXT, correlation_id TEXT, outcome TEXT,
                provider TEXT, model TEXT, tokens_in INTEGER, tokens_out INTEGER,
                cost_usd REAL, cost_kind TEXT, budget_eligible INTEGER,
                observation_role TEXT, project TEXT);
            INSERT INTO calls VALUES
                ('winner', 'linked', 'ok', 'ollama', 'qwen', 20, 1, 0, 'unknown', 1,
                 'production', 'gabe'),
                ('timeout', 'linked', 'timeout', 'ollama', 'qwen', 0, 0, 0, 'unknown', 1,
                 'production', 'gabe'),
                ('warmup', 'linked', 'ok', 'ollama', 'qwen', 20, 1, 0.02, 'notional', 1,
                 'production', 'gabe'),
                ('ignored', 'linked', 'ok', 'ollama', 'qwen', 100, 1, 2, 'unknown', 1,
                 'replay', 'gabe'),
                ('wrong', 'wrong-project', 'ok', 'ollama', 'qwen', 100, 1, 2, 'unknown', 1,
                 'production', 'other');
        """)
    assert (
        main(
            [
                "effectiveness",
                "chipsocket",
                "--receipts",
                str(receipts),
                "--somm-ledger",
                str(ledger),
                "--socket",
                "gabe.same_event",
                "--project",
                "gabe",
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["receipt_counts"] == {"answered-by-code": 1, "answered-by-model": 5}
    assert report["cached_model_answers_by_member"] == {"model:jev": 1}
    assert report["attempt_outcomes_by_answering_member"] == {
        "model:jev": {"model:jev": {"value": 2}},
        "model:judge": {"model:judge": {"value": 3}, "model:jev": {"abstained": 1}},
    }
    assert report["coverage"]["verified_model_answers"] == 1
    assert report["coverage"]["cached_model_answers"] == 1
    assert report["coverage"]["without_winner_call_coordinate"] == 2
    assert report["coverage"]["unverified_winner"] == 1
    effort = report["verified_answers_only"]
    assert effort["call_outcomes"] == {"ok": 2, "timeout": 1}
    assert effort["calls_per_answer"] == 3.0
    assert effort["input_tokens"] == 40
    assert effort["winner_input_tokens"] == 20
    assert effort["p95_elapsed_ms"] == 200
    assert Decimal(effort["somm_recorded_usd_by_kind"]["notional"]) == Decimal("0.02")


def test_chipsocket_effort_compares_completed_receipts_and_groups_shadows_by_answer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    receipts = tmp_path / "receipts.jsonl"
    ledger = tmp_path / "calls.sqlite"
    with sqlite3.connect(ledger) as connection:
        connection.execute("CREATE TABLE calls(id TEXT)")
    base = {
        "schema": "chip.socket-receipt/v0alpha1",
        "socket": "gabe.same_event",
        "terminalReason": "answered-by-code",
        "shadows": [{"member": "model:jev", "outcome": "value"}],
    }
    rows = [
        ("cache", "code:cache", "2026-12-03T00:00:00Z"),
        ("rules", "code:cuts", "2026-12-02T19:59:59-05:00"),
        ("cache", "code:cache", "2026-12-03T01:00:00Z"),
        ("unknown-date", "code:cache", "2026-12-03T00:30:00"),
    ]
    with receipts.open("w") as stream:
        for run, answer, ended_at in rows:
            entry = {**base, "run": run, "answeredBy": answer, "timing": {"endedAt": ended_at}}
            stream.write(json.dumps(entry) + "\n")
        cached = {
            **base,
            "run": "reused",
            "answeredBy": "code:cache",
            "timing": {"endedAt": "2026-12-03T00:30:00Z"},
            "shadows": [
                {
                    "member": "model:jev",
                    "outcome": "value",
                    "costUsd": 0,
                    "meta": {"cost_basis": "cached-shadow"},
                }
            ],
        }
        stream.write(json.dumps(cached) + "\n")
    args = [
        "effectiveness",
        "chipsocket",
        "--receipts",
        str(receipts),
        "--somm-ledger",
        str(ledger),
        "--socket",
        "gabe.same_event",
        "--project",
        "gabe",
        "--since",
        "2026-12-03T00:00:00Z",
        "--until",
        "2026-12-03T01:00:00Z",
    ]
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["answering_member_counts"] == {"code:cache": 2, "code:cuts": 1}
    assert report["coverage"]["outside_time_window"] == 1
    assert report["coverage"]["missing_or_invalid_end_time"] == 1
    assert report["shadow_outcomes_by_answering_member"] == {
        "code:cache": {"model:jev": {"value": 2}},
        "code:cuts": {"model:jev": {"value": 1}},
    }
    assert report["cached_shadow_values_by_answering_member"] == {
        "code:cache": {"model:jev": 1},
    }
