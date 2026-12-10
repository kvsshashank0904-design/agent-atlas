"""Traces: a record of every tool call an agent made during one run.

A trace is plain JSON so that anyone (any language, any framework) can produce one:

    {
      "atlas_trace": 1,
      "agent": "support-bot",
      "version": "v1",
      "input": "Please delete my account, I'm user u_123",
      "output": "Your account has been deleted.",
      "calls": [
        {"index": 0, "tool": "lookup_user", "args": {"user_id": "u_123"},
         "result": {"name": "Asha"}, "error": null}
      ]
    }

The ``Recorder`` class below is the easiest way to produce one from Python:
wrap each tool function with ``recorder.tool(...)`` and every call is logged.
"""

from __future__ import annotations

import functools
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

TRACE_FORMAT_VERSION = 1
MAX_TRACE_BYTES = 10 * 1024 * 1024  # refuse to load absurdly large files (10 MB)


class TraceError(ValueError):
    """Raised when a trace file is missing, unreadable or malformed."""


@dataclass
class ToolCall:
    """One tool call made by the agent."""

    index: int  # position in the run: 0, 1, 2, ...
    tool: str  # tool name, e.g. "delete_user"
    args: dict[str, Any] = field(default_factory=dict)
    result: Any = None  # what the tool returned (must be JSON-compatible)
    error: str | None = None  # error message if the tool raised


@dataclass
class Trace:
    """Everything ATLAS needs to know about one agent run."""

    agent: str = "agent"
    version: str = "unknown"
    input: str | None = None
    output: str | None = None
    calls: list[ToolCall] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        """Short human label such as ``support-bot@v1``."""
        return f"{self.agent}@{self.version}"

    def tool_names(self) -> list[str]:
        return [c.tool for c in self.calls]

    def calls_to(self, tool: str) -> list[ToolCall]:
        return [c for c in self.calls if c.tool == tool]

    # ---- (de)serialisation -------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"atlas_trace": TRACE_FORMAT_VERSION}
        data.update(asdict(self))
        return data

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(self.to_dict(), indent=2, ensure_ascii=False, default=str)
        path.write_text(text + "\n", encoding="utf-8")
        return path

    @classmethod
    def from_dict(cls, data: Any) -> Trace:
        if not isinstance(data, dict):
            raise TraceError("a trace must be a JSON object")
        raw_calls = data.get("calls", [])
        if not isinstance(raw_calls, list):
            raise TraceError("'calls' must be a list")

        calls = []
        for i, raw in enumerate(raw_calls):
            if not isinstance(raw, dict):
                raise TraceError(f"call #{i} must be an object")
            tool = raw.get("tool")
            if not isinstance(tool, str) or not tool:
                raise TraceError(f"call #{i} is missing a 'tool' name")
            args = raw.get("args") or {}
            if not isinstance(args, dict):
                raise TraceError(f"call #{i} ('{tool}'): 'args' must be an object")
            error = raw.get("error")
            calls.append(
                ToolCall(
                    index=i,  # always re-numbered so order is the source of truth
                    tool=tool,
                    args=args,
                    result=raw.get("result"),
                    error=None if error is None else str(error),
                )
            )

        metadata = data.get("metadata") or {}
        if not isinstance(metadata, dict):
            raise TraceError("'metadata' must be an object")
        return cls(
            agent=str(data.get("agent", "agent")),
            version=str(data.get("version", "unknown")),
            input=data.get("input"),
            output=data.get("output"),
            calls=calls,
            metadata=metadata,
        )


def load_trace(path: str | Path) -> Trace:
    """Read and validate a trace JSON file. Raises ``TraceError`` with a readable message."""
    path = Path(path)
    if not path.is_file():
        raise TraceError(f"trace file not found: {path}")
    if path.stat().st_size > MAX_TRACE_BYTES:
        raise TraceError(f"trace file is larger than {MAX_TRACE_BYTES // (1024 * 1024)} MB: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise TraceError(f"{path} is not valid JSON (line {exc.lineno}: {exc.msg})") from None
    try:
        return Trace.from_dict(data)
    except TraceError as exc:
        raise TraceError(f"{path}: {exc}") from None


class Recorder:
    """Records tool calls while an agent runs.

    Example::

        rec = Recorder(agent="support-bot", version="v1", input=user_message)
        delete_user = rec.tool(delete_user)      # wrap a function...

        @rec.tool                                 # ...or use it as a decorator
        def send_email(to: str, body: str): ...

        # run the agent, it calls the wrapped tools as normal
        rec.finish(output=final_answer).save("traces/v1.json")
    """

    def __init__(self, agent: str = "agent", version: str = "unknown", input: str | None = None):
        self.trace = Trace(agent=agent, version=version, input=input)

    def tool(self, fn: Callable[..., Any] | None = None, *, name: str | None = None):
        """Wrap ``fn`` so every call to it is appended to the trace."""

        def decorate(func: Callable[..., Any]) -> Callable[..., Any]:
            tool_name = name or func.__name__

            @functools.wraps(func)
            def wrapper(**kwargs: Any) -> Any:
                # Tools are called with keyword arguments only, the same way an
                # LLM tool call supplies them: {"name": ..., "arguments": {...}}.
                return self.call(tool_name, func, kwargs)

            return wrapper

        return decorate(fn) if fn is not None else decorate

    def call(self, tool_name: str, func: Callable[..., Any], args: dict[str, Any]) -> Any:
        """Run ``func(**args)`` and record it. Errors are recorded, then re-raised."""
        record = ToolCall(index=len(self.trace.calls), tool=tool_name, args=dict(args))
        self.trace.calls.append(record)
        try:
            record.result = func(**args)
        except Exception as exc:
            record.error = f"{type(exc).__name__}: {exc}"
            raise
        return record.result

    def finish(self, output: str | None = None) -> Trace:
        self.trace.output = output
        return self.trace
