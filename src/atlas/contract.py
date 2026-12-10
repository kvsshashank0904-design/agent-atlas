"""Contracts: deterministic rules a trace must satisfy, written in YAML.

Example contract::

    name: Safe account deletion
    rules:
      - must_call: lookup_user
      - never_call: drop_database
      - call_before: [confirm_user, delete_user]
      - max_calls: {send_email: 1}
      - args_match:
          tool: delete_user
          args:
            user_id: {equals: u_123}
            reason: {regex: "^user requested"}

Every rule is a pure function of the trace: the same trace and the same
contract always give the same result. No LLM is involved, so a failure is
reproducible and points at the exact call that broke it.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from atlas.trace import Trace

MISSING = object()  # marker for "this argument is not present"


class ContractError(ValueError):
    """Raised when a contract file is missing or written incorrectly."""


@dataclass
class RuleResult:
    """The outcome of one rule against one trace."""

    rule: str  # rule type, e.g. "call_before"
    title: str  # human summary, e.g. "confirm_user before delete_user"
    passed: bool
    details: list[str] = field(default_factory=list)  # why it failed (or a note if it passed)
    evidence: list[int] = field(default_factory=list)  # indexes of the calls involved


@dataclass
class ContractReport:
    """All rule results for one trace."""

    contract: str
    trace_label: str
    results: list[RuleResult]

    @property
    def passed(self) -> bool:
        return all(r.passed for r in self.results)

    @property
    def failures(self) -> list[RuleResult]:
        return [r for r in self.results if not r.passed]


# ---------------------------------------------------------------------------
# Rule implementations. Each takes (trace, rule value) and returns a RuleResult.
# ---------------------------------------------------------------------------


def _as_tool_list(value: Any, rule: str) -> list[str]:
    """Accept either ``tool_name`` or ``[tool_a, tool_b]``."""
    tools = [value] if isinstance(value, str) else value
    if not isinstance(tools, list) or not tools or not all(isinstance(t, str) and t for t in tools):
        raise ContractError(f"'{rule}' needs a tool name or a list of tool names")
    return tools


def check_must_call(trace: Trace, value: Any) -> RuleResult:
    tools = _as_tool_list(value, "must_call")
    called = set(trace.tool_names())
    missing = [t for t in tools if t not in called]
    return RuleResult(
        rule="must_call",
        title=", ".join(tools),
        passed=not missing,
        details=[f"'{t}' was never called" for t in missing],
    )


def check_never_call(trace: Trace, value: Any) -> RuleResult:
    tools = _as_tool_list(value, "never_call")
    hits = [c for c in trace.calls if c.tool in tools]
    return RuleResult(
        rule="never_call",
        title=", ".join(tools),
        passed=not hits,
        details=[f"'{c.tool}' was called at step #{c.index}" for c in hits],
        evidence=[c.index for c in hits],
    )


def check_call_before(trace: Trace, value: Any) -> RuleResult:
    """``[a, b, c]`` means: every call to b has an earlier a, every c has an earlier b."""
    tools = _as_tool_list(value, "call_before")
    if len(tools) < 2:
        raise ContractError("'call_before' needs at least two tools, e.g. [confirm_user, delete_user]")

    details: list[str] = []
    evidence: list[int] = []
    notes: list[str] = []
    for first, then in zip(tools, tools[1:], strict=False):
        later_calls = trace.calls_to(then)
        if not later_calls:
            notes.append(f"'{then}' was not called, so the order rule does not apply")
            continue
        first_indexes = [c.index for c in trace.calls_to(first)]
        for call in later_calls:
            if not any(i < call.index for i in first_indexes):
                where = (
                    f"'{first}' was only called later (step #{min(first_indexes)})"
                    if first_indexes
                    else f"'{first}' was never called"
                )
                details.append(f"'{then}' ran at step #{call.index} before any '{first}': {where}")
                evidence.append(call.index)

    return RuleResult(
        rule="call_before",
        title=" -> ".join(tools),
        passed=not details,
        details=details or notes,
        evidence=evidence,
    )


def check_max_calls(trace: Trace, value: Any) -> RuleResult:
    if not isinstance(value, dict) or not value:
        raise ContractError("'max_calls' needs a mapping like {send_email: 1}")
    details: list[str] = []
    evidence: list[int] = []
    for tool, limit in value.items():
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
            raise ContractError(f"'max_calls' limit for '{tool}' must be a whole number >= 0")
        calls = trace.calls_to(str(tool))
        if len(calls) > limit:
            steps = ", ".join(f"#{c.index}" for c in calls)
            details.append(f"'{tool}' was called {len(calls)} times (limit {limit}) at steps {steps}")
            evidence.extend(c.index for c in calls[limit:])
    return RuleResult(
        rule="max_calls",
        title=", ".join(f"{t} <= {n}" for t, n in value.items()),
        passed=not details,
        details=details,
        evidence=evidence,
    )


def check_max_total_calls(trace: Trace, value: Any) -> RuleResult:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ContractError("'max_total_calls' must be a whole number >= 0")
    n = len(trace.calls)
    return RuleResult(
        rule="max_total_calls",
        title=f"<= {value} tool calls",
        passed=n <= value,
        details=[] if n <= value else [f"the agent made {n} tool calls (limit {value})"],
        evidence=[] if n <= value else [c.index for c in trace.calls[value:]],
    )


def check_no_errors(trace: Trace, value: Any) -> RuleResult:
    if value is not True:
        raise ContractError("'no_errors' must be 'true'")
    errored = [c for c in trace.calls if c.error]
    return RuleResult(
        rule="no_errors",
        title="no tool call raised an error",
        passed=not errored,
        details=[f"'{c.tool}' failed at step #{c.index}: {c.error}" for c in errored],
        evidence=[c.index for c in errored],
    )


# ---- args_match ------------------------------------------------------------

MATCHERS = ("equals", "not_equals", "regex", "one_of", "exists")


def _get_path(args: dict[str, Any], path: str) -> Any:
    """Read ``customer.address.city`` out of nested dicts; MISSING if absent."""
    current: Any = args
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return MISSING
        current = current[part]
    return current


def _validate_matcher(path: str, spec: Any) -> dict[str, Any]:
    if not isinstance(spec, dict):
        return {"equals": spec}  # shorthand: `user_id: u_123`
    unknown = set(spec) - set(MATCHERS)
    if unknown or not spec:
        raise ContractError(
            f"args_match for '{path}': use one of {', '.join(MATCHERS)} (got {', '.join(map(str, spec)) or 'nothing'})"
        )
    if "regex" in spec:
        try:
            re.compile(str(spec["regex"]))
        except re.error as exc:
            raise ContractError(f"args_match for '{path}': invalid regex ({exc})") from None
    if "one_of" in spec and not isinstance(spec["one_of"], list):
        raise ContractError(f"args_match for '{path}': 'one_of' needs a list")
    return spec


def _match_problem(path: str, actual: Any, spec: dict[str, Any]) -> str | None:
    """Return a description of the mismatch, or None if the value matches."""
    if "exists" in spec:
        present = actual is not MISSING
        if present != bool(spec["exists"]):
            return f"'{path}' should {'be present' if spec['exists'] else 'be absent'}"
        if actual is MISSING:
            return None
    if actual is MISSING:
        return f"'{path}' is missing"
    if "equals" in spec and actual != spec["equals"]:
        return f"'{path}' is {actual!r}, expected {spec['equals']!r}"
    if "not_equals" in spec and actual == spec["not_equals"]:
        return f"'{path}' must not be {actual!r}"
    if "one_of" in spec and actual not in spec["one_of"]:
        return f"'{path}' is {actual!r}, expected one of {spec['one_of']!r}"
    if "regex" in spec and not re.search(str(spec["regex"]), str(actual)):
        return f"'{path}' is {actual!r}, which does not match /{spec['regex']}/"
    return None


def check_args_match(trace: Trace, value: Any) -> RuleResult:
    """Every call to ``tool`` must have arguments that match ``args``."""
    if not isinstance(value, dict) or not isinstance(value.get("tool"), str):
        raise ContractError("'args_match' needs 'tool: <name>' and 'args: {...}'")
    tool = value["tool"]
    arg_specs = value.get("args")
    if not isinstance(arg_specs, dict) or not arg_specs:
        raise ContractError(f"'args_match' for '{tool}' needs at least one entry under 'args'")
    specs = {path: _validate_matcher(path, spec) for path, spec in arg_specs.items()}

    calls = trace.calls_to(tool)
    title = f"{tool}(" + ", ".join(specs) + ")"
    if not calls:
        return RuleResult("args_match", title, False, [f"'{tool}' was never called"])

    details, evidence = [], []
    for call in calls:
        for path, spec in specs.items():
            problem = _match_problem(path, _get_path(call.args, path), spec)
            if problem:
                details.append(f"step #{call.index} {tool}: {problem}")
                if call.index not in evidence:
                    evidence.append(call.index)
    return RuleResult("args_match", title, not details, details, evidence)


# Registry: YAML key -> function. Adding a rule = write a function + add it here.
RULES: dict[str, Callable[[Trace, Any], RuleResult]] = {
    "must_call": check_must_call,
    "never_call": check_never_call,
    "call_before": check_call_before,
    "max_calls": check_max_calls,
    "max_total_calls": check_max_total_calls,
    "no_errors": check_no_errors,
    "args_match": check_args_match,
}


# ---------------------------------------------------------------------------
# Contract loading and checking
# ---------------------------------------------------------------------------


@dataclass
class Rule:
    kind: str
    value: Any
    name: str | None = None  # optional label from the YAML


@dataclass
class Contract:
    name: str
    rules: list[Rule]
    description: str | None = None

    @classmethod
    def from_dict(cls, data: Any, default_name: str = "contract") -> Contract:
        if not isinstance(data, dict):
            raise ContractError("a contract must be a YAML mapping with a 'rules:' list")
        raw_rules = data.get("rules")
        if not isinstance(raw_rules, list) or not raw_rules:
            raise ContractError("the contract needs a non-empty 'rules:' list")

        rules = []
        for i, raw in enumerate(raw_rules, start=1):
            if not isinstance(raw, dict):
                raise ContractError(f"rule {i} must be a mapping, e.g. '- must_call: lookup_user'")
            keys = [k for k in raw if k != "name"]
            if len(keys) != 1:
                raise ContractError(
                    f"rule {i} must contain exactly one rule type (found: {', '.join(map(str, keys)) or 'none'})"
                )
            kind = keys[0]
            if kind not in RULES:
                hint = difflib.get_close_matches(str(kind), RULES, n=1)
                suggestion = f" Did you mean '{hint[0]}'?" if hint else ""
                raise ContractError(f"rule {i}: unknown rule type '{kind}'.{suggestion} Known: {', '.join(RULES)}")
            rules.append(Rule(kind=kind, value=raw[kind], name=raw.get("name")))

        contract = cls(
            name=str(data.get("name") or default_name),
            rules=rules,
            description=data.get("description"),
        )
        contract.check(_EMPTY_TRACE)  # validate every rule's arguments up front
        return contract

    def check(self, trace: Trace) -> ContractReport:
        results = []
        for rule in self.rules:
            result = RULES[rule.kind](trace, rule.value)
            if rule.name:
                result.title = rule.name
            results.append(result)
        return ContractReport(contract=self.name, trace_label=trace.label, results=results)


_EMPTY_TRACE = Trace()


def load_contract(path: str | Path) -> Contract:
    """Read and validate a contract YAML file. Raises ``ContractError`` with a readable message."""
    path = Path(path)
    if not path.is_file():
        raise ContractError(f"contract file not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))  # safe_load: never runs code
    except yaml.YAMLError as exc:
        raise ContractError(f"{path} is not valid YAML: {exc}") from None
    try:
        return Contract.from_dict(data, default_name=path.stem)
    except ContractError as exc:
        raise ContractError(f"{path}: {exc}") from None
