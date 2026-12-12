"""Tests for zero-config `--sample` mode across report, accounting, and efficiency."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from milton.cli import main
from milton.sample import SAMPLE_ADAPTERS, open_sample_store


def test_report_sample_text_and_json_without_local_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "empty-home"))

    assert main(["report", "--sample"]) == 0
    text_out = capsys.readouterr().out
    assert "Milton report" in text_out
    assert "Selected cost observations: $0.0842" in text_out
    for adapter in SAMPLE_ADAPTERS:
        assert f"{adapter}:" in text_out
    assert not (tmp_path / ".milton").exists()

    assert main(["report", "--sample", "--format", "json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema_version"] == 1
    assert payload["event_count"] == 18
    assert payload["cost_usd"] == "0.0842"
    assert sorted(payload["adapters"].keys()) == sorted(SAMPLE_ADAPTERS)
    assert payload["adapters"]["pi"]["cost_usd"] == "0.0842"
    assert payload["adapters"]["claude-code"]["cost_usd"] == "0"
    assert payload["adapters"]["codex"]["cost_usd"] == "0"
    for adapter in SAMPLE_ADAPTERS:
        assert payload["source_coverage"][adapter]["status"] == "ok"
        assert payload["source_coverage"][adapter]["sources"]["failed"] == 0
    assert not (tmp_path / ".milton").exists()


def test_accounting_sample_exposes_reported_computed_and_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)

    assert main(["accounting", "--sample"]) == 0
    text_out = capsys.readouterr().out
    assert "Milton accounting" in text_out
    assert "Selected observation total: $0.0842" in text_out

    assert main(["accounting", "--sample", "--format", "json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["amounts_usd"]["selected_observations"] == "0.0842"
    assert payload["amounts_usd"]["raw_observed"] == "0.0842"
    assert payload["amounts_usd"]["by_basis"]["reported"] == "0.0486"
    assert payload["amounts_usd"]["by_basis"]["computed"] == "0.0356"
    assert payload["observations"]["cost_events"] == 5
    assert payload["observations"]["with_amount"] == 2
    assert payload["observations"]["amount_unavailable"] == 3
    assert not (tmp_path / ".milton").exists()


def test_efficiency_sample_and_adapter_filter(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)

    assert main(["efficiency", "--sample"]) == 0
    text_out = capsys.readouterr().out
    assert "Milton Efficiency Projection" in text_out
    assert "calls=5 sessions=3" in text_out

    assert main(["efficiency", "--sample", "--format", "json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["overall"]["calls"] == 5
    assert payload["overall"]["sessions"] == 3
    assert payload["overall"]["tokens"]["cached_input"] == 68100
    assert payload["overall"]["tokens"]["reasoning"] == 210
    assert payload["overall"]["tools"]["calls"] == 2

    assert main(["efficiency", "--sample", "--adapter", "claude-code", "--format", "json"]) == 0
    filtered = json.loads(capsys.readouterr().out)
    assert filtered["overall"]["calls"] == 2
    assert filtered["overall"]["sessions"] == 1
    assert list(filtered["by_adapter"].keys()) == ["claude-code"]
    assert not (tmp_path / ".milton").exists()


def test_sample_honors_time_window_and_rejects_inverted_bounds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)

    assert (
        main(
            [
                "report",
                "--sample",
                "--since",
                "2026-07-17T15:30:00Z",
                "--format",
                "json",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert list(payload["adapters"].keys()) == ["pi"]
    assert payload["cost_usd"] == "0.0842"

    code = main(
        [
            "report",
            "--sample",
            "--since",
            "2026-07-18T00:00:00Z",
            "--until",
            "2026-07-17T00:00:00Z",
        ]
    )
    assert code == 1
    assert "--since must be earlier than --until" in capsys.readouterr().err


def test_open_sample_store_cleans_up_temp_directory() -> None:
    with open_sample_store() as store:
        store_path = store.path
        assert store_path.exists()
        report = store.report()
        assert report.event_count == 18
    assert not store_path.exists()
