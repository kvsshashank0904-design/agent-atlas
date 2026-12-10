"""ATLAS: deterministic behavioural tests for tool-using AI agents.

The package has three small, independent parts:

- ``atlas.trace``    record what an agent did (which tools, which arguments, in what order)
- ``atlas.contract`` check a trace against rules written in YAML
- ``atlas.diff``     compare two traces to see how behaviour changed between versions

``atlas.cli`` is a thin command-line layer on top of them.
"""

from atlas.contract import Contract, ContractError, RuleResult, load_contract
from atlas.diff import TraceDiff, diff_traces
from atlas.trace import Recorder, ToolCall, Trace, TraceError, load_trace

__version__ = "0.1.0"

__all__ = [
    "Contract",
    "ContractError",
    "Recorder",
    "RuleResult",
    "ToolCall",
    "Trace",
    "TraceDiff",
    "TraceError",
    "__version__",
    "diff_traces",
    "load_contract",
    "load_trace",
]
