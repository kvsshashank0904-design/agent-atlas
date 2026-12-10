# ATLAS: pytest for AI agents

**Write down what your tool-using agent must and must never do, then catch it the moment a prompt or model change breaks it. Deterministic, offline, CI-ready.**

[![CI](https://github.com/kvsshashank0904-design/agent-atlas/actions/workflows/ci.yml/badge.svg)](https://github.com/kvsshashank0904-design/agent-atlas/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

[![ATLAS demo: a broken agent version fails its contract](https://raw.githubusercontent.com/kvsshashank0904-design/agent-atlas/main/docs/demo.png)](https://kvsshashank0904-design.github.io/videos/atlas-demo.webm)

▶ **[Watch the 48-second demo](https://kvsshashank0904-design.github.io/videos/atlas-demo.webm)**

---

## The problem

You tweak your agent's prompt to "be faster". The demo still looks fine. But in production the agent now **deletes accounts without asking for confirmation** and **emails customers twice**. Nobody notices until a customer complains.

LLM agents fail at *behaviour*: wrong tool, wrong order, wrong arguments, too many calls. Most eval tools grade the final *text*, often with another LLM as the judge. ATLAS checks the **actions** instead:

```yaml
# contracts/safe_delete.yaml
name: Safe account deletion
rules:
  - must_call: [lookup_user, delete_user, send_email]
  - never_call: drop_database
  - call_before: [lookup_user, confirm_user, delete_user]
  - args_match:
      tool: delete_user
      args:
        user_id: u_123
        reason: {regex: "^user requested"}
  - max_calls: {send_email: 1}
```

```text
$ atlas test traces/v2.json --contract contracts/safe_delete.yaml

ATLAS contract 'Safe account deletion' on trace support-bot@v2 (4 tool calls)

  PASS  must_call        lookup_user, delete_user, send_email
  PASS  never_call       drop_database
  FAIL  call_before      confirm before deleting
        x 'delete_user' ran at step #1 before any 'confirm_user': 'confirm_user' was never called
          at step #1: delete_user(user_id='u_123', reason='inactive account cleanup')
  FAIL  args_match       delete the right user, for the right reason
        x step #1 delete_user: 'reason' is 'inactive account cleanup', which does not match /^user requested/
  FAIL  max_calls        no duplicate emails
        x 'send_email' was called 2 times (limit 1) at steps #2, #3
  ...
  FAILED  3 of 7 rules broken          # exit code 1 -> your CI goes red
```

## 30-second quickstart

Needs [uv](https://docs.astral.sh/uv/). No API key, no network: the example agent uses a scripted fake LLM.

```bash
git clone https://github.com/kvsshashank0904-design/agent-atlas.git && cd agent-atlas
uv sync

# 1. Test the good agent (v1): passes, exit code 0
uv run atlas test examples/traces/v1.json --contract examples/contracts/safe_delete.yaml

# 2. Test the regressed agent (v2): fails, exit code 1, shows which rule broke and where
uv run atlas test examples/traces/v2.json --contract examples/contracts/safe_delete.yaml

# 3. See exactly what changed in behaviour between the two versions
uv run atlas diff examples/traces/v1.json examples/traces/v2.json

# (optional) re-run the example agent yourself to regenerate the traces
uv run python examples/support_agent.py --version v2
```

`atlas diff` output:

```text
ATLAS diff  support-bot@v1 -> support-bot@v2

     A    B
    #0   #0    lookup_user
    #1    -  - confirm_user           removed
    #2   #1  ~ delete_user            args changed
              reason: 'user requested deletion' -> 'inactive account cleanup'
    #3   #2  ~ send_email             args changed
              subject: 'Your account was deleted' -> 'Account deleted'
     -   #3  + send_email             added

  Summary: 1 added, 1 removed, 0 moved, 2 args changed, 1 unchanged
  Call counts: confirm_user 1->0, send_email 1->2
```

## How it works

```
 your agent ──(Recorder wraps each tool)──► trace.json ──┬──► atlas test  + contract.yaml ──► PASS/FAIL + exit code
                                                         └──► atlas diff  trace_v1 vs trace_v2 ──► behaviour changes
```

1. **Record.** Wrap your tool functions with `atlas.Recorder`. Every call is logged with tool name, arguments, order, result and error, then saved as plain JSON.
2. **Contract.** Write rules in YAML. Each rule is a small pure Python function: `(trace, rule) -> pass/fail + the step numbers that prove it`.
3. **Test / diff.** Run in a terminal or in CI. A broken rule exits with code `1`.

The whole engine is under 1,000 lines (docstrings included), split into one file per idea: [`trace.py`](https://github.com/kvsshashank0904-design/agent-atlas/blob/main/src/atlas/trace.py), [`contract.py`](https://github.com/kvsshashank0904-design/agent-atlas/blob/main/src/atlas/contract.py), [`diff.py`](https://github.com/kvsshashank0904-design/agent-atlas/blob/main/src/atlas/diff.py), [`cli.py`](https://github.com/kvsshashank0904-design/agent-atlas/blob/main/src/atlas/cli.py).

## Record your own agent

```python
from atlas import Recorder

rec = Recorder(agent="support-bot", version="v3", input=user_message)

@rec.tool
def delete_user(user_id: str, reason: str) -> dict:
    ...

search = rec.tool(search, name="web_search")   # or wrap an existing function

answer = run_my_agent(tools=[delete_user, search])   # your normal agent loop
rec.finish(output=answer).save("traces/v3.json")
```

Not using Python? A trace is just JSON. Produce it from any language:

```json
{
  "agent": "support-bot",
  "version": "v3",
  "calls": [
    {"tool": "lookup_user", "args": {"email": "asha@example.com"}},
    {"tool": "delete_user", "args": {"user_id": "u_123", "reason": "user requested deletion"}}
  ]
}
```

## Contract rules

| Rule | Example | Fails when |
|---|---|---|
| `must_call` | `must_call: [lookup_user, send_email]` | a listed tool is never called |
| `never_call` | `never_call: drop_database` | a listed tool is called (points at the step) |
| `call_before` | `call_before: [confirm_user, delete_user]` | any `delete_user` has no earlier `confirm_user` (chains of 3+ allowed) |
| `max_calls` | `max_calls: {send_email: 1}` | a tool is called more times than allowed |
| `max_total_calls` | `max_total_calls: 6` | the agent makes too many tool calls in total |
| `args_match` | see above | any call to the tool has arguments that don't match |
| `no_errors` | `no_errors: true` | any tool call raised an error |

`args_match` matchers: `equals` (or just a plain value), `not_equals`, `regex`, `one_of`, `exists`. Nested arguments use dots: `address.city`. Any rule can have a `name:` used in the output.

Typos are caught before anything runs: `must_cal` gives `unknown rule type 'must_cal'. Did you mean 'must_call'?` (exit code `2`).

## Use it in CI

```yaml
- run: uv run atlas test traces/*.json --contract contracts/safe_delete.yaml
- run: uv run atlas diff traces/baseline.json traces/candidate.json --fail-on-change   # optional
```

Exit codes: `0` all rules hold · `1` a rule failed (or behaviour changed, with `--fail-on-change`) · `2` invalid input. Add `--json` for machine-readable output. This repo dogfoods itself: [`.github/workflows/ci.yml`](https://github.com/kvsshashank0904-design/agent-atlas/blob/main/.github/workflows/ci.yml) runs the unit tests and checks that v1 passes and v2 fails.

## Why deterministic, with no LLM judge?

- **Reproducible.** The same trace and contract always give the same verdict, so a red build means something changed, not that the judge had a bad day.
- **Explainable.** Every failure names the rule and the exact step (`at step #1: delete_user(...)`), not a score from 1 to 10.
- **Free and offline.** No API key and no per-test cost. It runs in milliseconds, so you can run it on every commit.
- **Right tool for the job.** "Did it confirm before deleting?" is a yes/no question about actions, and it should not need a model's opinion. LLM judges still help for fuzzy text quality, and ATLAS is meant to sit next to them.

## Roadmap

- [x] **v0.1**: recorder, YAML contracts (7 rule types), `atlas test`, `atlas diff`, `atlas show`, JSON output, CI exit codes
- [ ] Run a contract over many traces of the same task and report the pass rate with a confidence interval (agents are non-deterministic)
- [ ] Optional steps and partial-order trajectories (`[search_customer?, search_invoice]`)
- [ ] Output checks: JSON-schema validation of the final answer
- [ ] Importers: OpenTelemetry GenAI spans, OpenAI / Anthropic tool-call logs, LangGraph
- [ ] `atlas init` scaffolding and a pytest plugin (`assert_contract(trace, "safe_delete.yaml")`)
- [ ] HTML report with a side-by-side timeline diff

Design notes are in [`docs/01-architecture.md`](https://github.com/kvsshashank0904-design/agent-atlas/blob/main/docs/01-architecture.md).

## Development

```bash
uv sync
uv run pytest        # 59 tests
uv run ruff check
```

> **Windows with Smart App Control:** if `uv run atlas` fails with *"An Application Control policy has blocked this file"*, Windows is blocking the generated `atlas.exe` launcher. Create the venv with the official Python instead (`py -m venv .venv`, then `uv sync`), and use `uv run python -m atlas ...` and `uv run python -m pytest`, which behave identically.

### Recording the demo

Install [VHS](https://github.com/charmbracelet/vhs) and run `vhs docs/demo.tape`. It writes `docs/demo.gif`. On Windows, [ScreenToGif](https://www.screentogif.com/) recording the three quickstart commands also works.

## License

MIT
