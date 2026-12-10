"""Shared helpers for the tests."""

from __future__ import annotations

import pytest

from atlas.trace import ToolCall, Trace


def make_trace(*calls, version: str = "v1", output: str | None = None) -> Trace:
    """Build a trace quickly: make_trace("a", ("b", {"x": 1})) -> calls a() then b(x=1)."""
    tool_calls = []
    for i, call in enumerate(calls):
        if isinstance(call, str):
            tool_calls.append(ToolCall(index=i, tool=call))
        else:
            name, args = call[0], call[1]
            error = call[2] if len(call) > 2 else None
            tool_calls.append(ToolCall(index=i, tool=name, args=args, error=error))
    return Trace(agent="test-agent", version=version, calls=tool_calls, output=output)


@pytest.fixture
def trace_factory():
    return make_trace
