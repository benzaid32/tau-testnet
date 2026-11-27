"""Read one account's payment rule, the way the chain sees it at this tip.

Returns the signed config, the clause, the schedule, the counters, the held
lots and the closed flag. The text and its hash are both returned: a wallet can
show the rule and a verifier can check the digest against the committed root.
"""
import json
import hashlib

import api_response
import db
from consensus.rule_offers import RuleOfferShapeError, normalize_acceptor_pubkey

_CMD = "getpaymentrule"


def _mempool_pending(owner: str) -> list:
    """Installs and updates for this owner that are queued but not mined."""
    pending = []
    try:
        payloads = db.get_mempool_txs()
    except Exception:
        return pending
    for raw in payloads:
        text = raw[5:] if isinstance(raw, str) and raw.startswith("json:") else raw
        try:
            tx = json.loads(text)
        except Exception:
            continue
        tx_type = tx.get("tx_type")
        if tx_type not in ("payment_install", "payment_update",
                           "payment_remove", "payment_execute",
                           "payment_close"):
            continue
        config = tx.get("config") if isinstance(tx.get("config"), dict) else {}
        tx_owner = (config.get("owner") or tx.get("owner")
                    or tx.get("sender_pubkey") or "").lower()
        if tx_owner != owner:
            continue
        entry = {
            "lifecycle": "mempool",
            "tx_type": tx_type,
            "sender_pubkey": (tx.get("sender_pubkey") or "").lower() or None,
        }
        if tx_type in ("payment_install", "payment_update"):
            entry["version_hint"] = 1 if tx_type == "payment_install" else None
            rule_text = tx.get("rule_text")
            if isinstance(rule_text, str):
                entry["rule_text"] = rule_text
                entry["rule_text_sha256"] = hashlib.sha256(
                    rule_text.encode("utf-8")
                ).hexdigest()
        elif tx_type == "payment_execute":
            entry["version"] = tx.get("version")
            entry["amount"] = tx.get("amount")
        pending.append(entry)
    return pending


def execute(raw_command: str, container):
    parts = raw_command.split()
    if len(parts) < 2:
        return api_response.error_response(
            _CMD, f"Usage: {_CMD} <owner_pubkey>", "INVALID_PARAMS"
        )

    try:
        owner = normalize_acceptor_pubkey(parts[1])
    except RuleOfferShapeError as exc:
        return api_response.error_response(
            _CMD, f"Invalid owner: {exc}", "INVALID_PARAMS"
        )

    database = getattr(container, "db", db) or db
    try:
        rows = database.load_payment_rules()
    except Exception as exc:
        return api_response.error_response(
            _CMD, f"Failed to read payment rules: {exc}", "INTERNAL_ERROR"
        )

    row = next(
        (entry for entry in rows
         if (entry.get("owner") or (entry.get("config") or {}).get("owner")
             or "").lower() == owner),
        None,
    )
    data = {
        "owner": owner,
        "found": row is not None,
        "pending": _mempool_pending(owner),
    }
    if row is not None:
        data["rule"] = row
        if isinstance(row.get("holds"), list):
            data["held_total"] = sum(int(lot.get("amount") or 0)
                                     for lot in row["holds"])
    return api_response.success_response(_CMD, data)
