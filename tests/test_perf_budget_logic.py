"""The budget check fails on a real regression and not on one noisy sample."""

import json

import pytest

from scripts import perf_budget

BASE = {"cold_start_ms": 700.0, "rss_idle_mb": 80.0}


@pytest.fixture
def budgets(tmp_path, monkeypatch):
    path = tmp_path / "budgets.json"
    path.write_text(json.dumps({"machine": "test", "tolerance": 0.2, "baseline": BASE}))
    monkeypatch.setattr(perf_budget, "BUDGETS", str(path))


def run_with(monkeypatch, *measurements):
    calls = iter(measurements)
    monkeypatch.setattr(perf_budget, "measure", lambda: next(calls))
    return perf_budget.main([])


def test_within_budget_passes_without_remeasuring(budgets, monkeypatch):
    assert run_with(monkeypatch, {"cold_start_ms": 800, "rss_idle_mb": 80}) == 0


def test_one_noisy_sample_is_remeasured_and_passes(budgets, monkeypatch, capsys):
    # 700 * 1.2 + 5 = 845 is the limit.
    assert run_with(monkeypatch, {"cold_start_ms": 925, "rss_idle_mb": 80},
                    {"cold_start_ms": 780, "rss_idle_mb": 80}) == 0
    assert "noise" in capsys.readouterr().out


def test_a_regression_over_budget_twice_fails(budgets, monkeypatch, capsys):
    assert run_with(monkeypatch, {"cold_start_ms": 925, "rss_idle_mb": 80},
                    {"cold_start_ms": 910, "rss_idle_mb": 80}) == 1
    assert "OVER BUDGET" in capsys.readouterr().out


def test_a_missing_metric_fails(budgets, monkeypatch):
    assert run_with(monkeypatch, {"rss_idle_mb": 80}, {"rss_idle_mb": 80}) == 1
