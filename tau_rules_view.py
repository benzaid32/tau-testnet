"""Read-only view of the specification the authoritative evaluator runs.

The accumulated application-rules string is append-only: a later unit can
displace an earlier one without removing it, so it is not the running spec. The
committed journal is. This module rebuilds a THROWAWAY worker from that journal
(and only that journal) and asks the engine for its own ``current_spec()``. It
never reads the live worker's text, which may be shrunk or stale, and never
writes to the authoritative evaluator.

The rebuild runs under the engine's baseline and a full-width representation, so
two nodes that committed the same journal produce the same text even when their
local shrink mappings differ.
"""
from __future__ import annotations

import copy
import hashlib
import re
import threading

import db
import tau_allocator
import tau_authority
import tau_journal
import tau_reconstruction
import tau_session
import tau_speculation


class RulesViewUnavailable(RuntimeError):
    """The view cannot be produced without guessing. The caller reports it."""


# Successful reconstructions are immutable for a (canonical block, journal
# prefix, baseline) triple, and rebuilding one is expensive. Bounded, in-process,
# and cleared by a restart; no unavailable answer is ever cached.
_SPEC_CACHE: dict = {}
_SPEC_CACHE_LOCK = threading.Lock()
_SPEC_CACHE_MAX = 16


def _cache_get(key):
    with _SPEC_CACHE_LOCK:
        value = _SPEC_CACHE.get(key)
        return copy.deepcopy(value) if value is not None else None


def _cache_put(key, value) -> None:
    with _SPEC_CACHE_LOCK:
        _SPEC_CACHE[key] = copy.deepcopy(value)
        while len(_SPEC_CACHE) > _SPEC_CACHE_MAX:
            _SPEC_CACHE.pop(next(iter(_SPEC_CACHE)))


def sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _always_body(text: str) -> str:
    """The inside of the outermost ``always (...).`` wrapper, if there is one."""
    text = (text or "").strip()
    if not text.lower().startswith("always"):
        return text
    start = text.find("(")
    if start < 0:
        return text
    depth = 0
    for index in range(start, len(text)):
        char = text[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return text[start + 1:index].strip()
    return text[start + 1:].strip()


def _split_and(text: str) -> list[str]:
    """Split a conjunction on ``&&`` that is not inside brackets."""
    parts = []
    start = 0
    depth = 0
    index = 0
    while index < len(text):
        char = text[index]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth = max(0, depth - 1)
        elif char == "&" and depth == 0 and text[index:index + 2] == "&&":
            parts.append(text[start:index].strip())
            start = index + 2
            index += 1
        index += 1
    parts.append(text[start:].strip())
    return [part for part in parts if part]


def _unit_key(text: str) -> tuple[str, ...]:
    return tuple(sorted(" ".join(part.split()) for part in _split_and(_always_body(text))))


#: The i12 guard a shared rule uses to scope itself to its sender.
_ACCOUNT_GUARD = re.compile(
    r"i12\s*\[\s*t\s*\]\s*:\s*bv\s*\[\s*384\s*\]\s*=\s*\{\s*#x([0-9a-fA-F]+)\s*\}"
)


def _units(text: str, entries) -> tuple[list[dict], list[int]]:
    """Top-level conjuncts, with a journal rule attached when one matches."""
    by_rule = {}
    for entry in entries:
        rule_text = entry.get("rule_text")
        if rule_text:
            by_rule.setdefault(_unit_key(rule_text), rule_text)
    units = []
    unmatched = []
    for index, unit in enumerate(_split_and(_always_body(text))):
        source = by_rule.get(_unit_key(unit))
        if source is None:
            unmatched.append(index)
        guard = _ACCOUNT_GUARD.search(unit)
        units.append({
            "index": index,
            "sha256": sha256_text(unit),
            "text": unit,
            "source_rule_sha256": sha256_text(source) if source else None,
            "account": guard.group(1).lower() if guard else None,
        })
    return units, unmatched


def _full_width_plan(entries) -> tau_reconstruction.RepresentationPlan:
    """Keep every stream the replayed history may shrink at full width.

    No interned ids means the text cannot depend on this node's shrink mapping.
    The optimizer's own planner decides which streams it would otherwise intern;
    all of those are made plain here, so replay never allocates an id and two
    nodes with different mappings still produce the same text.

    A RESET's units are part of the history too, so they are included.
    """
    last_reset = None
    for index, entry in enumerate(entries):
        if entry.get("kind") == tau_journal.RESET:
            last_reset = index
    relevant = entries[last_reset:] if last_reset is not None else entries
    texts = []
    for entry in relevant:
        if entry.get("rule_text"):
            texts.append(entry["rule_text"])
        texts.extend(text for text, _persist in (entry.get("units") or ()) if text)
    import tau_shrink
    planned = tau_reconstruction.plan_representation(
        history_rules=texts, width=tau_shrink.current_shrink_width()
    )
    return tau_reconstruction.RepresentationPlan(
        width=planned.width,
        interned=frozenset(),
        plain=frozenset(planned.interned | planned.plain),
    )


def canonical_spec_at(height: int | None = None) -> dict:
    """Reconstruct the engine's running spec at one canonical height."""
    try:
        snapshot = db.committed_journal_snapshot(height)
    except ValueError as exc:
        raise RulesViewUnavailable(str(exc)) from exc

    target = int(snapshot["target_block"]["header"]["block_number"])
    block = snapshot["target_block"]
    entries = snapshot["entries"]
    latest = snapshot["latest_commit"]
    latest_height = snapshot["latest_height"]

    # The journal is the source of truth only while it covers this height. A
    # node whose journal stops earlier (or has no commit record at all) cannot
    # answer without guessing, and guessing is what this view exists to avoid.
    if latest is None:
        if target > 0:
            raise RulesViewUnavailable(
                "no committed journal is available for this height"
            )
    else:
        if latest_height < target:
            raise RulesViewUnavailable(
                f"the committed journal ends at block #{latest_height}, "
                f"before the requested #{target}"
            )
        first_entry_height = snapshot.get("first_journal_height")
        if not entries and (
            (first_entry_height is not None and first_entry_height <= target)
            or (first_entry_height is None and latest.get("journal_head"))
        ):
            # A chain with no rule steps has an empty journal and no head. A
            # first entry at or below this height, or a named head with no rows
            # at all, means the prefix is missing; the baseline is not a safe
            # substitute.
            raise RulesViewUnavailable(
                "the committed journal is missing entries for this chain"
            )

    baseline = tau_authority.program_baseline()
    if not baseline:
        raise RulesViewUnavailable("the engine baseline is not available")

    block_hash = block.get("block_hash") or block.get("hash")
    journal_head = entries[-1]["link"] if entries else None
    journal_sequence = entries[-1]["seq"] if entries else 0
    cache_key = (
        block_hash, journal_sequence, journal_head, sha256_text(baseline),
    )
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    session = None
    try:
        if entries:
            journal = tau_journal.journal_from_rows(entries)
            journal.verify_chain()
            session = tau_session.WorkerSession.reconstruct(
                baseline,
                journal=journal,
                plan=_full_width_plan(entries),
                snapshot=tau_allocator.DbMappingSnapshot(),
                verify=True,
            )
            text = session.current_spec()
            state = session.state()
        else:
            text = baseline
            state = {"spec_revision": 0}
    except RulesViewUnavailable:
        raise
    except tau_speculation.WorkerLost as exc:
        raise RulesViewUnavailable(
            f"the reconstruction worker was lost at #{target}: {exc}"
        ) from exc
    except Exception as exc:
        raise RulesViewUnavailable(
            f"could not reconstruct the evaluator at #{target}: {exc}"
        ) from exc
    finally:
        if session is not None:
            try:
                session.dispose()
            except Exception:
                pass

    text = (text or "").strip()
    if not text:
        raise RulesViewUnavailable(
            f"the evaluator at #{target} returned an empty specification"
        )
    units, unmatched = _units(text, entries)
    result = {
        "text": text,
        "sha256": sha256_text(text),
        "spec_revision": state.get("spec_revision"),
        "height": target,
        "block_hash": block_hash,
        "head_hash": snapshot["head_hash"],
        "journal_head": journal_head,
        "journal_sequence": journal_sequence,
        "source": "committed_journal.fresh_engine",
        "units": units,
        "unmatched": unmatched,
    }
    _cache_put(cache_key, result)
    return result


def clauses_at(account: str | None, height: int, head: dict | None = None) -> dict:
    """The accepted clause/guard registry visible at `height`.

    At the head the persisted registry is authoritative. For an older height the
    append-only clause history is replayed; if this chain predates that history
    the response says so instead of presenting today's clauses as historical.
    ``head`` lets a caller pass the head it already resolved, so the spec and the
    clause registry describe the same block.
    """
    if head is None:
        head = db.get_canonical_head()
    if not head:
        raise RulesViewUnavailable("the canonical head is not set")
    head_number = int(head["header"]["block_number"])
    wanted = account.lower() if isinstance(account, str) else None

    if height == head_number:
        rows = db.load_rule_clauses()
        head_hash = head.get("block_hash") or head.get("hash")
        provenance = {}
        history = db.load_rule_clause_history_through(height) if rows else []
        if history:
            try:
                canonical = db.canonical_block_hashes_through(height, head_hash)
            except ValueError:
                canonical = set()
            for hist in history:
                if hist["block_hash"] in canonical:
                    key = (hist["acceptor_pubkey"], hist["target_stream"])
                    provenance[key] = hist
        out = []
        for row in rows:
            key = (row["acceptor_pubkey"], int(row["target_stream"]))
            hist = provenance.get(key)
            out.append({
                "acceptor_pubkey": row["acceptor_pubkey"],
                "target_stream": int(row["target_stream"]),
                "clause_body": row["clause_body"],
                "sha256": sha256_text(row["clause_body"]),
                "action": hist["action"] if hist else None,
                "block_number": hist["block_number"] if hist else None,
                "block_hash": hist["block_hash"] if hist else head_hash,
                "tx_hash": hist["tx_hash"] if hist else None,
            })
        complete = True
        source = "rule_clauses_v1.head"
    else:
        head_hash = head.get("block_hash") or head.get("hash")
        try:
            canonical = db.canonical_block_hashes_through(height, head_hash)
        except ValueError as exc:
            raise RulesViewUnavailable(str(exc)) from exc
        state = {}
        for row in db.load_rule_clause_history_through(height):
            if row["block_hash"] not in canonical:
                continue
            key = (row["acceptor_pubkey"], row["target_stream"])
            if row["action"] in ("registered", "replaced"):
                state[key] = row
            elif row["action"] == "revoked":
                state.pop(key, None)
        out = [
            {
                "acceptor_pubkey": row["acceptor_pubkey"],
                "target_stream": int(row["target_stream"]),
                "clause_body": row["clause_body"],
                "sha256": sha256_text(row["clause_body"] or ""),
                "action": row["action"],
                "block_number": row["block_number"],
                "block_hash": row["block_hash"],
                "tx_hash": row["tx_hash"],
            }
            for row in state.values()
        ]
        start = db.get_chain_state_value("rule_clause_history_start", "")
        # A start of 0 means the registry was empty when this history began, so
        # every later height can be replayed exactly. A later start means the
        # chain already had clauses this node did not record: the list is
        # partial at every historical height, and says so.
        complete = isinstance(start, str) and start == "0"
        source = "rule_clause_history_v1"

    if wanted is not None:
        out = [row for row in out if row["acceptor_pubkey"] == wanted]
    out.sort(key=lambda row: (row["acceptor_pubkey"], row["target_stream"]))
    return {"clauses": out, "source": source, "complete": complete}


def active_rules_view(account: str | None = None, height: int | None = None) -> dict:
    """The running spec and clause registry, both at one canonical block.

    The spec's journal snapshot is internally consistent. The clause table is a
    separate read, so the head is checked again afterwards; if a commit landed
    in between, the whole answer is rebuilt rather than mixing two heights.
    """
    for _attempt in range(3):
        head = db.get_canonical_head()
        if not head:
            raise RulesViewUnavailable("the canonical head is not set")
        head_hash = head.get("block_hash") or head.get("hash")
        target = int(head["header"]["block_number"]) if height is None else int(height)
        spec = canonical_spec_at(target)
        clause_state = clauses_at(account, target, head=head)
        after = db.get_canonical_head()
        after_hash = (after or {}).get("block_hash") or (after or {}).get("hash")
        if spec["head_hash"] == head_hash == after_hash:
            return {
                "height": target,
                "block_hash": spec["block_hash"],
                "running_spec": spec,
                "clauses": clause_state["clauses"],
                "clauses_source": clause_state["source"],
                "clauses_complete": clause_state["complete"],
                "clauses_note": (
                    None if clause_state["complete"] else
                    "clause history does not cover this height; the list is partial"
                ),
                "account": account.lower() if isinstance(account, str) else None,
            }
    raise RulesViewUnavailable(
        "the canonical head moved while the view was being read; retry"
    )
