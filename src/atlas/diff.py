"""Behavioural diff: how did the agent's tool usage change between two runs?

We line up the two sequences of tool names (like ``git diff`` lines up text
lines) using Python's built-in ``difflib.SequenceMatcher``. Then:

- calls present in both, in the same place  -> ``same`` or ``changed`` (arguments differ)
- calls only in B                            -> ``added``
- calls only in A                            -> ``removed``
- a removed call whose tool reappears as an added call -> ``moved`` (reordered)
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

from atlas.trace import ToolCall, Trace

_ABSENT = "<absent>"


@dataclass
class ArgChange:
    path: str  # dotted path, e.g. "user_id" or "address.city"
    before: Any
    after: Any


@dataclass
class DiffEntry:
    kind: str  # same | changed | added | removed | moved
    tool: str
    a_index: int | None = None  # position in trace A (None if added)
    b_index: int | None = None  # position in trace B (None if removed)
    arg_changes: list[ArgChange] = field(default_factory=list)


@dataclass
class TraceDiff:
    a: Trace
    b: Trace
    entries: list[DiffEntry]

    def count(self, kind: str) -> int:
        return sum(1 for e in self.entries if e.kind == kind)

    @property
    def has_changes(self) -> bool:
        return any(e.kind != "same" for e in self.entries) or self.output_changed

    @property
    def output_changed(self) -> bool:
        return self.a.output != self.b.output

    def call_count_changes(self) -> dict[str, tuple[int, int]]:
        """Tools whose number of calls changed: ``{tool: (count_in_a, count_in_b)}``."""
        ca, cb = Counter(self.a.tool_names()), Counter(self.b.tool_names())
        return {t: (ca[t], cb[t]) for t in sorted(set(ca) | set(cb)) if ca[t] != cb[t]}


def _flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    """{"a": {"b": 1}} -> {"a.b": 1}. Lists and scalars are compared as whole values."""
    if isinstance(value, dict) and value:
        out: dict[str, Any] = {}
        for key, inner in value.items():
            out.update(_flatten(inner, f"{prefix}.{key}" if prefix else str(key)))
        return out
    return {prefix: value} if prefix else {}


def diff_args(a: dict[str, Any], b: dict[str, Any]) -> list[ArgChange]:
    fa, fb = _flatten(a), _flatten(b)
    changes = []
    for path in sorted(set(fa) | set(fb)):
        before, after = fa.get(path, _ABSENT), fb.get(path, _ABSENT)
        if before != after:
            changes.append(ArgChange(path, before, after))
    return changes


def _paired(kind_if_same: str, ca: ToolCall, cb: ToolCall) -> DiffEntry:
    changes = diff_args(ca.args, cb.args)
    kind = "changed" if changes and kind_if_same == "same" else kind_if_same
    return DiffEntry(kind, cb.tool, ca.index, cb.index, changes)


def diff_traces(a: Trace, b: Trace) -> TraceDiff:
    """Compare trace ``a`` (baseline, e.g. v1) with trace ``b`` (candidate, e.g. v2)."""
    names_a, names_b = a.tool_names(), b.tool_names()
    matcher = SequenceMatcher(a=names_a, b=names_b, autojunk=False)

    entries: list[DiffEntry] = []
    for op, a0, a1, b0, b1 in matcher.get_opcodes():
        if op == "equal":
            for ia, ib in zip(range(a0, a1), range(b0, b1), strict=False):
                entries.append(_paired("same", a.calls[ia], b.calls[ib]))
            continue
        # 'delete', 'insert' and 'replace' all become removed + added entries
        for ia in range(a0, a1):
            entries.append(DiffEntry("removed", names_a[ia], a_index=ia))
        for ib in range(b0, b1):
            entries.append(DiffEntry("added", names_b[ib], b_index=ib))

    # A tool that was removed in one place and added in another was reordered.
    for removed in [e for e in entries if e.kind == "removed"]:
        match = next((e for e in entries if e.kind == "added" and e.tool == removed.tool), None)
        if match is None:
            continue
        moved = _paired("moved", a.calls[removed.a_index], b.calls[match.b_index])
        entries[entries.index(match)] = moved
        entries.remove(removed)

    return TraceDiff(a=a, b=b, entries=entries)
