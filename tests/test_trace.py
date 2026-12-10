import json

import pytest

from atlas.trace import Recorder, Trace, TraceError, load_trace


def test_recorder_captures_name_args_order_and_result():
    rec = Recorder(agent="bot", version="v9", input="hi")

    @rec.tool
    def add(a: int, b: int) -> int:
        return a + b

    def shout(text: str) -> str:
        return text.upper()

    shout = rec.tool(shout, name="loud")

    assert add(a=1, b=2) == 3
    assert shout(text="hey") == "HEY"
    trace = rec.finish(output="done")

    assert trace.label == "bot@v9"
    assert trace.tool_names() == ["add", "loud"]
    assert trace.calls[0].args == {"a": 1, "b": 2}
    assert trace.calls[0].result == 3
    assert [c.index for c in trace.calls] == [0, 1]
    assert trace.output == "done"


def test_recorder_records_errors_and_reraises():
    rec = Recorder()

    @rec.tool
    def boom() -> None:
        raise RuntimeError("disk full")

    with pytest.raises(RuntimeError):
        boom()
    assert rec.trace.calls[0].error == "RuntimeError: disk full"


def test_save_and_load_round_trip(tmp_path):
    rec = Recorder(agent="bot", version="v1")
    rec.tool(lambda city: {"temp": 21}, name="weather")(city="Hyderabad")
    path = rec.finish(output="21C").save(tmp_path / "nested" / "t.json")

    loaded = load_trace(path)
    assert loaded == rec.trace
    assert json.loads(path.read_text(encoding="utf-8"))["atlas_trace"] == 1


def test_minimal_trace_only_needs_tool_names(tmp_path):
    path = tmp_path / "t.json"
    path.write_text(json.dumps({"calls": [{"tool": "a"}, {"tool": "b", "args": {"x": 1}}]}))
    trace = load_trace(path)
    assert trace.tool_names() == ["a", "b"]
    assert trace.calls[1].index == 1


@pytest.mark.parametrize(
    "content, message",
    [
        ("{not json", "not valid JSON"),
        ("[1, 2]", "must be a JSON object"),
        ('{"calls": "nope"}', "'calls' must be a list"),
        ('{"calls": [{"args": {}}]}', "missing a 'tool' name"),
        ('{"calls": [{"tool": "a", "args": [1]}]}', "'args' must be an object"),
    ],
)
def test_malformed_traces_give_readable_errors(tmp_path, content, message):
    path = tmp_path / "bad.json"
    path.write_text(content)
    with pytest.raises(TraceError, match=message):
        load_trace(path)


def test_missing_file(tmp_path):
    with pytest.raises(TraceError, match="not found"):
        load_trace(tmp_path / "nope.json")


def test_from_dict_renumbers_indexes():
    trace = Trace.from_dict({"calls": [{"tool": "a", "index": 7}, {"tool": "b", "index": 3}]})
    assert [c.index for c in trace.calls] == [0, 1]
