"""Command-line interface: ``atlas test``, ``atlas diff`` and ``atlas show``.

This file only parses arguments and prints results. All the logic lives in
``trace.py``, ``contract.py`` and ``diff.py`` so it can be used as a library too.

Exit codes (so CI can rely on them):
    0  everything passed / nothing to report
    1  a contract rule failed (or, with ``diff --fail-on-change``, behaviour changed)
    2  bad input: missing file, invalid JSON/YAML, unknown rule, ...
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from typing import Any

from atlas import __version__
from atlas.contract import ContractError, ContractReport, load_contract
from atlas.diff import TraceDiff, diff_traces
from atlas.trace import ToolCall, Trace, TraceError, load_trace

EXIT_OK, EXIT_FAIL, EXIT_ERROR = 0, 1, 2


# ---- tiny colour helper (no dependency needed) ------------------------------


class Style:
    def __init__(self, enabled: bool):
        self.enabled = enabled

    def _wrap(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.enabled else text

    def green(self, t: str) -> str:
        return self._wrap("32", t)

    def red(self, t: str) -> str:
        return self._wrap("31", t)

    def yellow(self, t: str) -> str:
        return self._wrap("33", t)

    def dim(self, t: str) -> str:
        return self._wrap("2", t)

    def bold(self, t: str) -> str:
        return self._wrap("1", t)


def _use_colour(no_colour_flag: bool) -> bool:
    if no_colour_flag or os.environ.get("NO_COLOR"):
        return False
    if not sys.stdout.isatty():
        return False
    if sys.platform == "win32":
        os.system("")  # well-known trick: switches the Windows console into ANSI-colour mode
    return True


def _short(value: Any, limit: int = 60) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str) if not isinstance(value, str) else repr(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def format_call(call: ToolCall) -> str:
    args = ", ".join(f"{k}={_short(v, 40)}" for k, v in call.args.items())
    return f"{call.tool}({args})"


# ---- atlas test -------------------------------------------------------------


def print_report(report: ContractReport, trace: Trace, s: Style) -> None:
    print(
        f"{s.bold('ATLAS')} contract {s.bold(repr(report.contract))} "
        f"on trace {s.bold(trace.label)} {s.dim(f'({len(trace.calls)} tool calls)')}"
    )
    print()
    width = max(len(r.rule) for r in report.results)
    for r in report.results:
        badge = s.green("PASS") if r.passed else s.red("FAIL")
        print(f"  {badge}  {r.rule.ljust(width)}  {r.title}")
        if not r.passed:
            for line in r.details:
                print(f"        {s.red('x')} {line}")
            for index in r.evidence:
                print(s.dim(f"          at step #{index}: {format_call(trace.calls[index])}"))
    print()
    failed = len(report.failures)
    total = len(report.results)
    if failed:
        print(s.red(s.bold(f"  FAILED  {failed} of {total} rules broken")))
    else:
        print(s.green(s.bold(f"  PASSED  all {total} rules hold")))
    print()


def report_to_json(report: ContractReport) -> dict[str, Any]:
    return {
        "contract": report.contract,
        "trace": report.trace_label,
        "passed": report.passed,
        "results": [asdict(r) for r in report.results],
    }


def cmd_test(args: argparse.Namespace, s: Style) -> int:
    contracts = [load_contract(p) for p in args.contract]
    traces = [load_trace(p) for p in args.traces]

    reports = [(t, c.check(t)) for t in traces for c in contracts]
    if args.json:
        print(json.dumps([report_to_json(r) for _, r in reports], indent=2, default=str))
    else:
        for trace, report in reports:
            print_report(report, trace, s)
        if len(reports) > 1:
            n_failed = sum(not r.passed for _, r in reports)
            summary = f"{len(reports) - n_failed} passed, {n_failed} failed ({len(reports)} trace x contract checks)"
            print(s.red(summary) if n_failed else s.green(summary))
    return EXIT_OK if all(r.passed for _, r in reports) else EXIT_FAIL


# ---- atlas diff -------------------------------------------------------------


def print_diff(d: TraceDiff, s: Style) -> None:
    print(f"{s.bold('ATLAS diff')}  {d.a.label} {s.dim('->')} {d.b.label}")
    print()
    if not d.entries:
        print(s.dim("  (neither trace has any tool calls)"))

    def pos(i: int | None) -> str:
        return f"#{i}" if i is not None else "-"

    print(s.dim(f"  {'A':>4} {'B':>4}"))
    markers = {
        "same": (" ", s.dim, ""),
        "changed": ("~", s.yellow, "args changed"),
        "added": ("+", s.green, "added"),
        "removed": ("-", s.red, "removed"),
        "moved": (">", s.yellow, "moved"),
    }
    for e in d.entries:
        mark, colour, label = markers[e.kind]
        if e.kind == "moved":
            label = f"moved (was #{e.a_index}, now #{e.b_index})" + (", args changed" if e.arg_changes else "")
        line = f"  {pos(e.a_index):>4} {pos(e.b_index):>4}  {mark} {e.tool.ljust(22)} {label}".rstrip()
        print(colour(line) if e.kind != "same" else line)
        for ch in e.arg_changes:
            print(s.dim(f"              {ch.path}: ") + f"{_short(ch.before)} {s.dim('->')} {_short(ch.after)}")

    print()
    parts = [
        f"{d.count('added')} added",
        f"{d.count('removed')} removed",
        f"{d.count('moved')} moved",
        f"{d.count('changed')} args changed",
        f"{d.count('same')} unchanged",
    ]
    print(f"  {s.bold('Summary:')} " + ", ".join(parts))
    counts = d.call_count_changes()
    if counts:
        print(f"  {s.bold('Call counts:')} " + ", ".join(f"{t} {a}->{b}" for t, (a, b) in counts.items()))
    if d.output_changed:
        print(f"  {s.bold('Final output changed:')}")
        print(s.dim(f"    A: {_short(d.a.output, 100)}"))
        print(s.dim(f"    B: {_short(d.b.output, 100)}"))
    if not d.has_changes:
        print(s.green("  No behavioural change."))
    print()


def diff_to_json(d: TraceDiff) -> dict[str, Any]:
    return {
        "a": d.a.label,
        "b": d.b.label,
        "has_changes": d.has_changes,
        "output_changed": d.output_changed,
        "entries": [asdict(e) for e in d.entries],
        "call_count_changes": {t: list(v) for t, v in d.call_count_changes().items()},
    }


def cmd_diff(args: argparse.Namespace, s: Style) -> int:
    d = diff_traces(load_trace(args.trace_a), load_trace(args.trace_b))
    if args.json:
        print(json.dumps(diff_to_json(d), indent=2, default=str))
    else:
        print_diff(d, s)
    return EXIT_FAIL if (args.fail_on_change and d.has_changes) else EXIT_OK


# ---- atlas show -------------------------------------------------------------


def cmd_show(args: argparse.Namespace, s: Style) -> int:
    trace = load_trace(args.trace)
    print(f"{s.bold('ATLAS trace')}  {trace.label}  {s.dim(f'({len(trace.calls)} tool calls)')}")
    if trace.input:
        print(f"  {s.dim('input: ')} {trace.input}")
    print()
    for call in trace.calls:
        status = s.red(f"  ERROR {call.error}") if call.error else ""
        print(f"  #{call.index:<3} {format_call(call)}{status}")
        if call.result is not None and not call.error:
            print(s.dim(f"        -> {_short(call.result, 90)}"))
    if trace.output:
        print()
        print(f"  {s.dim('output:')} {trace.output}")
    print()
    return EXIT_OK


# ---- entry point --------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="atlas",
        description="Deterministic behavioural tests for tool-using AI agents. Think pytest, for agent traces.",
    )
    parser.add_argument("--version", action="version", version=f"atlas {__version__}")
    parser.add_argument("--no-color", action="store_true", help="disable coloured output")
    sub = parser.add_subparsers(dest="command", required=True)

    p_test = sub.add_parser("test", help="check one or more traces against YAML contracts")
    p_test.add_argument("traces", nargs="+", help="trace JSON file(s)")
    p_test.add_argument("-c", "--contract", action="append", required=True, help="contract YAML (repeatable)")
    p_test.add_argument("--json", action="store_true", help="print machine-readable JSON")
    p_test.set_defaults(func=cmd_test)

    p_diff = sub.add_parser("diff", help="show how behaviour changed between two traces")
    p_diff.add_argument("trace_a", help="baseline trace (e.g. agent v1)")
    p_diff.add_argument("trace_b", help="candidate trace (e.g. agent v2)")
    p_diff.add_argument("--json", action="store_true", help="print machine-readable JSON")
    p_diff.add_argument("--fail-on-change", action="store_true", help="exit 1 if behaviour changed (for CI)")
    p_diff.set_defaults(func=cmd_diff)

    p_show = sub.add_parser("show", help="print a trace as a readable timeline")
    p_show.add_argument("trace", help="trace JSON file")
    p_show.set_defaults(func=cmd_show)
    return parser


def main(argv: list[str] | None = None) -> int:
    # Windows consoles may default to a legacy code page; make sure output never crashes.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    args = build_parser().parse_args(argv)
    style = Style(_use_colour(args.no_color))
    try:
        return args.func(args, style)
    except (TraceError, ContractError) as exc:
        print(f"atlas: error: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
