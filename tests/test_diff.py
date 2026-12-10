from conftest import make_trace

from atlas.diff import diff_args, diff_traces


def kinds(d):
    return [(e.kind, e.tool) for e in d.entries]


def test_identical_traces_have_no_changes():
    a = make_trace("lookup", ("delete", {"id": 1}), output="ok")
    d = diff_traces(a, make_trace("lookup", ("delete", {"id": 1}), output="ok"))
    assert not d.has_changes
    assert kinds(d) == [("same", "lookup"), ("same", "delete")]


def test_added_and_removed():
    d = diff_traces(make_trace("lookup", "confirm", "delete"), make_trace("lookup", "delete", "email"))
    assert kinds(d) == [("same", "lookup"), ("removed", "confirm"), ("same", "delete"), ("added", "email")]
    assert d.count("added") == 1 and d.count("removed") == 1
    assert d.has_changes


def test_changed_arguments_are_listed_by_path():
    a = make_trace(("delete", {"id": 1, "opts": {"force": False}}))
    b = make_trace(("delete", {"id": 1, "opts": {"force": True}, "reason": "x"}))
    entry = diff_traces(a, b).entries[0]
    assert entry.kind == "changed"
    assert [(c.path, c.before, c.after) for c in entry.arg_changes] == [
        ("opts.force", False, True),
        ("reason", "<absent>", "x"),
    ]


def test_reordered_call_is_reported_as_moved():
    d = diff_traces(make_trace("a", "b", "c"), make_trace("b", "c", "a"))
    moved = [e for e in d.entries if e.kind == "moved"]
    assert [(e.tool, e.a_index, e.b_index) for e in moved] == [("a", 0, 2)]
    assert d.count("added") == 0 and d.count("removed") == 0


def test_moved_call_with_changed_args():
    d = diff_traces(make_trace(("a", {"x": 1}), "b", "c"), make_trace("b", "c", ("a", {"x": 2})))
    moved = next(e for e in d.entries if e.kind == "moved")
    assert moved.tool == "a"
    assert moved.arg_changes[0].path == "x"


def test_call_count_changes_and_output_change():
    d = diff_traces(make_trace("email", output="A"), make_trace("email", "email", output="B"))
    assert d.call_count_changes() == {"email": (1, 2)}
    assert d.output_changed


def test_empty_traces():
    d = diff_traces(make_trace(), make_trace())
    assert d.entries == [] and not d.has_changes


def test_diff_args_treats_lists_as_values():
    assert diff_args({"ids": [1, 2]}, {"ids": [1, 2]}) == []
    assert diff_args({"ids": [1, 2]}, {"ids": [2, 1]})[0].path == "ids"
