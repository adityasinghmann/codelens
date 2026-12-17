"""The scripts that produce published numbers: they must not misreport."""

import json

import pytest

from scripts import benchmark_repo, ci_report


def test_benchmark_repo_counts_what_was_indexed(make_repo, capsys):
    repo = make_repo({"a.py": "def first_thing():\n    return 1\n",
                      "b.py": "def second_thing():\n    return 2\n"})
    benchmark_repo.main([repo, "--json"])
    report = json.loads(capsys.readouterr().out)
    assert (report["files"], report["lines"], report["chunks"]) == (2, 4, 2)
    assert report["unchanged_pass_rewrote"] == 0
    assert report["symbol_queries"] == 2 and report["exact_name_first"] == 1.0


def test_benchmark_repo_refuses_a_path_that_is_not_there(tmp_path):
    with pytest.raises(SystemExit):
        benchmark_repo.main([str(tmp_path / "missing")])


def test_ci_report_splits_long_output_without_losing_lines():
    lines = [f"line {i} " + "x" * 90 for i in range(200)]
    parts = ci_report.parts("\n".join(lines))
    assert len(parts) > 1 and all(len(p) <= ci_report.LIMIT for p in parts)
    assert "".join(parts).splitlines() == lines


def test_ci_report_fails_on_empty_output(monkeypatch, capsys):
    import io
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert ci_report.main(["Nothing"]) == 1
    assert "::error::" in capsys.readouterr().out
