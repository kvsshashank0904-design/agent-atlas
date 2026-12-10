"""End-to-end tests: the bundled example and the CLI exit codes."""

import json
import runpy
import sys
from pathlib import Path

import pytest

from atlas.cli import main
from atlas.trace import load_trace

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"
V1 = str(EXAMPLES / "traces" / "v1.json")
V2 = str(EXAMPLES / "traces" / "v2.json")
CONTRACT = str(EXAMPLES / "contracts" / "safe_delete.yaml")


@pytest.fixture(scope="module")
def agent():
    sys.path.insert(0, str(EXAMPLES))
    try:
        yield runpy.run_path(str(EXAMPLES / "support_agent.py"))
    finally:
        sys.path.remove(str(EXAMPLES))


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_committed_example_traces_match_the_agent(agent, version):
    """If you change the example agent, regenerate the traces (see README)."""
    fresh = agent["run_agent"](version)
    assert fresh == load_trace(EXAMPLES / "traces" / f"{version}.json")


def test_good_agent_passes_contract(capsys):
    assert main(["--no-color", "test", V1, "-c", CONTRACT]) == 0
    assert "PASSED" in capsys.readouterr().out


def test_regressed_agent_fails_contract_with_evidence(capsys):
    assert main(["--no-color", "test", V2, "-c", CONTRACT]) == 1
    out = capsys.readouterr().out
    assert "FAILED  3 of 7 rules broken" in out
    assert "'delete_user' ran at step #1 before any 'confirm_user'" in out
    assert "at step #1: delete_user(" in out


def test_multiple_traces_json_output(capsys):
    assert main(["test", V1, V2, "-c", CONTRACT, "--json"]) == 1
    reports = json.loads(capsys.readouterr().out)
    assert [r["passed"] for r in reports] == [True, False]
    failed_rules = [r["rule"] for r in reports[1]["results"] if not r["passed"]]
    assert failed_rules == ["call_before", "args_match", "max_calls"]


def test_diff_command(capsys):
    assert main(["--no-color", "diff", V1, V2]) == 0
    out = capsys.readouterr().out
    assert "- confirm_user" in out
    assert "reason: 'user requested deletion' -> 'inactive account cleanup'" in out
    assert "Call counts: confirm_user 1->0, send_email 1->2" in out


def test_diff_fail_on_change_and_json(capsys):
    assert main(["diff", V1, V2, "--fail-on-change"]) == 1
    assert main(["diff", V1, V1, "--fail-on-change"]) == 0
    capsys.readouterr()
    main(["diff", V1, V2, "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data["has_changes"] and data["call_count_changes"]["send_email"] == [1, 2]


def test_show_command(capsys):
    assert main(["--no-color", "show", V2]) == 0
    assert "#3   send_email(" in capsys.readouterr().out


def test_bad_input_exits_2_with_readable_message(tmp_path, capsys):
    bad = tmp_path / "bad.yaml"
    bad.write_text("rules:\n  - must_cal: x\n")
    assert main(["test", V1, "-c", str(bad)]) == 2
    assert "Did you mean 'must_call'" in capsys.readouterr().err
    assert main(["test", str(tmp_path / "missing.json"), "-c", CONTRACT]) == 2
