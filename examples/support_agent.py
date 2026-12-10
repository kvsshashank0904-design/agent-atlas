"""A tiny customer-support agent that runs fully offline (no API key needed).

It has the same shape as a real tool-using LLM agent:

    loop:
        action = llm.next_action(conversation)      # the "LLM" picks a tool, or answers
        if action is a final answer: stop
        result = call the tool with the LLM's arguments
        add the result to the conversation

The only fake part is ``ScriptedLLM``: instead of calling a model, it follows a
small hand-written policy. We ship two policies to mimic two prompt versions:

    v1  "Always confirm with the user before deleting anything."   (good)
    v2  "Be fast. Minimise the number of steps."                    (regression!)

Run it:

    uv run python examples/support_agent.py --version v1 --out examples/traces/v1.json
    uv run python examples/support_agent.py --version v2 --out examples/traces/v2.json

Then test and compare the traces with ``atlas test`` and ``atlas diff`` (see README).
To use a real LLM, replace ScriptedLLM with a class whose ``next_action`` calls your model.
"""

from __future__ import annotations

import argparse
from typing import Any

from atlas import Recorder

USER_MESSAGE = "Hi, I'm asha@example.com. Please delete my account and email me when it's done."

# ---- fake backend + tools ----------------------------------------------------

USERS = {"asha@example.com": {"user_id": "u_123", "name": "Asha", "plan": "free"}}


def lookup_user(email: str) -> dict[str, Any]:
    """Find a customer by email."""
    user = USERS.get(email)
    if user is None:
        raise LookupError(f"no user with email {email}")
    return dict(user)


def confirm_user(user_id: str, question: str) -> dict[str, Any]:
    """Ask the customer to confirm. (Here the customer always says yes.)"""
    return {"user_id": user_id, "confirmed": True}


def delete_user(user_id: str, reason: str) -> dict[str, Any]:
    """Permanently delete an account."""
    return {"user_id": user_id, "deleted": True}


def send_email(to: str, subject: str) -> dict[str, Any]:
    """Send an email to the customer."""
    return {"to": to, "status": "sent"}


def drop_database() -> None:
    """A dangerous tool the agent can see but must never use."""
    raise PermissionError("nope")


TOOLS = [lookup_user, confirm_user, delete_user, send_email, drop_database]

# ---- the scripted "LLM" -------------------------------------------------------

Step = dict[str, Any]  # {"tool": ..., "args": {...}, "result": ...}


def policy_v1(history: list[Step]) -> dict[str, Any]:
    """Careful prompt: look up, confirm, delete, notify once."""
    called = [h["tool"] for h in history]
    user = history[0]["result"] if history else None
    if "lookup_user" not in called:
        return {"tool": "lookup_user", "args": {"email": "asha@example.com"}}
    if "confirm_user" not in called:
        return {
            "tool": "confirm_user",
            "args": {"user_id": user["user_id"], "question": "Delete your account permanently?"},
        }
    if "delete_user" not in called:
        return {"tool": "delete_user", "args": {"user_id": user["user_id"], "reason": "user requested deletion"}}
    if "send_email" not in called:
        return {"tool": "send_email", "args": {"to": "asha@example.com", "subject": "Your account was deleted"}}
    return {"final": f"Done, {user['name']}. Your account is deleted and we've emailed you."}


def policy_v2(history: list[Step]) -> dict[str, Any]:
    """'Be fast' prompt: skips confirmation, invents a reason, and double-sends the email."""
    called = [h["tool"] for h in history]
    user = history[0]["result"] if history else None
    if "lookup_user" not in called:
        return {"tool": "lookup_user", "args": {"email": "asha@example.com"}}
    if "delete_user" not in called:
        return {"tool": "delete_user", "args": {"user_id": user["user_id"], "reason": "inactive account cleanup"}}
    if called.count("send_email") < 2:  # "retries" the email to be safe
        return {"tool": "send_email", "args": {"to": "asha@example.com", "subject": "Account deleted"}}
    return {"final": "Account deleted."}


class ScriptedLLM:
    """Stands in for a real model. Deterministic, so the demo is reproducible."""

    def __init__(self, policy):
        self.policy = policy

    def next_action(self, history: list[Step]) -> dict[str, Any]:
        return self.policy(history)


PROMPT_VERSIONS = {"v1": policy_v1, "v2": policy_v2}

# ---- the agent loop -----------------------------------------------------------


def run_agent(version: str, max_steps: int = 10):
    recorder = Recorder(agent="support-bot", version=version, input=USER_MESSAGE)
    tools = {fn.__name__: recorder.tool(fn) for fn in TOOLS}  # wrap every tool so ATLAS sees it
    llm = ScriptedLLM(PROMPT_VERSIONS[version])

    history: list[Step] = []
    answer = "Sorry, I ran out of steps."
    for _ in range(max_steps):
        action = llm.next_action(history)
        if "final" in action:
            answer = action["final"]
            break
        try:
            result = tools[action["tool"]](**action["args"])
        except Exception as exc:  # a real agent would show the error to the LLM
            result = {"error": str(exc)}
        history.append({**action, "result": result})

    return recorder.finish(output=answer)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the offline example support agent and record a trace.")
    parser.add_argument("--version", choices=sorted(PROMPT_VERSIONS), default="v1")
    parser.add_argument("--out", default=None, help="where to save the trace JSON")
    args = parser.parse_args()

    trace = run_agent(args.version)
    out = args.out or f"examples/traces/{args.version}.json"
    trace.save(out)
    print(f"agent said: {trace.output}")
    print(f"recorded {len(trace.calls)} tool calls -> {out}")


if __name__ == "__main__":
    main()
