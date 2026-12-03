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
            stream.write(json.dumps({**common, "run": run, "attempts": [member]}) + "\n")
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
    assert report["receipt_counts"] == {"answered-by-code": 1, "answered-by-model": 3}
    assert report["coverage"]["verified_model_answers"] == 1
    assert report["coverage"]["without_winner_call_coordinate"] == 1
    assert report["coverage"]["unverified_winner"] == 1
    effort = report["verified_answers_only"]
    assert effort["call_outcomes"] == {"ok": 2, "timeout": 1}
    assert effort["calls_per_answer"] == 3.0
    assert effort["input_tokens"] == 40
    assert effort["winner_input_tokens"] == 20
    assert effort["p95_elapsed_ms"] == 200
    assert Decimal(effort["somm_recorded_usd_by_kind"]["notional"]) == Decimal("0.02")
