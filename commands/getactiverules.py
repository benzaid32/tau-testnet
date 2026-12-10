"""Read-only view of the rules the engine is actually running (issue #42).

Usage: getactiverules [account] [height]

The accumulated rules string is append-only, so it contains units a later rule
has displaced. This command rebuilds a throwaway evaluator from the committed
journal and asks that evaluator for its own specification, then pairs it with
the clause registry (or its committed history at an older height).

A node that cannot reconstruct says so; it never falls back to the stored text.
"""
import re

import api_response
from tau_rules_view import RulesViewUnavailable, active_rules_view

_ACCOUNT = re.compile(r"^(?:0x)?([0-9a-fA-F]{2,128})$")


def _parse(raw_command: str):
    parts = raw_command.split()
    if len(parts) > 3:
        return None, None, "Usage: getactiverules [account] [height]"
    account = None
    height = None
    for arg in parts[1:]:
        if arg.isdigit():
            if height is not None:
                return None, None, "Usage: getactiverules [account] [height]"
            height = int(arg)
            continue
        match = _ACCOUNT.match(arg)
        if match is None or account is not None:
            return None, None, "Usage: getactiverules [account] [height]"
        account = match.group(1).lower()
    return account, height, None


def execute(raw_command: str, container):
    account, height, error = _parse(raw_command)
    if error is not None:
        return api_response.error_response(
            "getactiverules", error, "INVALID_PARAMS"
        )

    try:
        view = active_rules_view(account=account, height=height)
    except RulesViewUnavailable as exc:
        reason = str(exc)
        if reason.lower().startswith("timeout:"):
            state = "timeout"
        elif reason.lower().startswith("busy:"):
            state = "busy"
        elif "rebuild" in reason.lower():
            state = "rebuilding"
        else:
            state = "unavailable"
        return api_response.success_response(
            "getactiverules",
            {
                "available": False,
                "state": state,
                "mismatch": "mismatch" in reason.lower(),
                "verified": False,
                "replay_only": False,
                "reason": reason,
                "height": height,
                "account": account,
                "running_spec": None,
                "clauses": [],
                "authority": [],
                "failed": [],
            },
        )

    payload = {"available": True}
    payload.update(view)
    return api_response.success_response("getactiverules", payload)
