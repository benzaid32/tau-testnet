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
import functools
import hashlib
import re
import threading
import time

import db
import tau_allocator
import tau_authority
import tau_defs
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

#: One rebuild at a time in this process. The RPC server also caps
#: `getactiverules` at two in flight, but a direct caller or a second process
#: can still ask; this lock stops two identical expensive rebuilds from running
#: together. The deadline bounds both the wait and the rebuild.
_SPEC_REBUILD_LOCK = threading.Lock()
_SPEC_REBUILD_WAIT_SECONDS = 1.0
_SPEC_REBUILD_DEADLINE_SECONDS = 10.0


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


from tau_rule_units import (
    assignment_fragments,
    normalize_unit,
    running_parts,
    stream_names,
    unit_sha256,
)

#: The i12 guard a shared rule uses to scope itself to its sender. It is text,
#: not a signer, so it never decides ownership. It is reported as a condition.
_ACCOUNT_GUARD = re.compile(
    r"i12\s*\[\s*t\s*\]\s*:\s*bv\s*\[\s*384\s*\]\s*=\s*\{\s*#x([0-9a-fA-F]+)\s*\}"
)


def _kept_inside(text: str, normalized_parts: list[str]) -> int | None:
    """The current unit that keeps one of the unit's output assignments."""
    fragments = assignment_fragments(text)
    if not fragments:
        return None
    for index, part in enumerate(normalized_parts):
        if any(fragment in part for fragment in fragments):
            return index
    return None


def _units(text: str, entries, origins=None, height=None) -> tuple[list[dict], list[int]]:
    """Top level conjuncts, with the transaction that wrote each one.

    Ownership is the sender of the accepted rule transaction. The i12 guard in
    the text is not a signer, so it is not used. A unit is matched to an origin
    row by its exact normalized text only. If no row matches, the unit is still
    in force but its owner is null; the view does not guess an owner from the
    output streams.

    Units whose text is no longer a top level conjunct of the engine's rebuilt
    spec are reported from the engine text too. If an output assignment the
    unit wrote is still present verbatim inside a current unit, the status is
    ``partly_replaced`` and ``kept_inside`` names that unit; its ``holds`` is
    false because the whole unit is not unconditional. Otherwise the status is
    ``not_in_force``. The origin row still says who wrote it and when. The
    engine text, not a stream label, decides the status.
    """
    origins = list(origins or [])
    by_key = {}
    for origin in origins:
        key = origin.get("unit_key")
        if key:
            by_key.setdefault(key, []).append(origin)

    source_by_key = {}
    for entry in entries:
        rule_text = entry.get("rule_text")
        if rule_text:
            for part in running_parts(rule_text):
                source_by_key.setdefault(normalize_unit(part), rule_text)

    parts = running_parts(text)
    normalized = [normalize_unit(part) for part in parts]
    streams = [set(stream_names(part)) for part in parts]

    rows = []
    unmatched = []
    for index, part in enumerate(parts):
        # Ownership is an exact normalized text match to an origin row. The
        # output streams are not a fallback: two accounts can send the same
        # text, and a partial survivor can name a stream no origin row owns.
        # Guessing by stream would invent an owner the engine never wrote.
        matches = by_key.get(normalized[index], [])
        if not matches:
            unmatched.append(index)
        owners = sorted({o["sender"] for o in matches if o.get("sender")})
        installed = [o.get("block_number") for o in matches
                     if o.get("block_number") is not None]
        guard = _ACCOUNT_GUARD.search(part)
        rows.append({
            "index": index,
            "sha256": unit_sha256(part),
            "text": part,
            "source_rule_sha256": (
                sha256_text(source_by_key[normalized[index]])
                if normalized[index] in source_by_key else None
            ),
            # The status is the engine's result: this exact unit is one of the
            # top level conjuncts in the rebuilt text. No stream label changes
            # it. A guarded unit is still in force; `conditional` and `guard`
            # say when it applies.
            "status": "in_force",
            "owners": owners,
            "owner": owners[0] if len(owners) == 1 else None,
            "mixed": len(owners) > 1,
            "streams": sorted(streams[index], key=lambda name: int(name[1:])),
            "guard": guard.group(1).lower() if guard else None,
            "conditional": bool(guard),
            "overlaps": [],
            "kept_inside": None,
            "holds": True,
            "installed_at": max(installed) if installed else None,
            "current": True,
        })

    # A guarded unit can write the same streams as an earlier one. The engine
    # keeps both, so an overlap is reported without changing either status.
    # The earlier unit is not "shadowed": outside the guard it still applies.
    for row in rows:
        row["overlaps"] = [
            other["index"] for other in rows
            if other is not row and set(other["streams"]) & set(row["streams"])
        ]

    # Historical units: origins whose exact text is not a current conjunct.
    # If an output assignment they wrote is still present inside a current
    # unit, they are partly replaced and that unit is named. Otherwise they
    # are not in force. The origin row still names the sender and the block.
    current_keys = set(normalized)
    seen = set()
    next_index = len(parts)
    for origin in sorted(
        origins,
        key=lambda o: (o.get("block_number") or 0, o.get("tx_hash") or "", o.get("unit_index") or 0),
        reverse=True,
    ):
        key = origin.get("unit_key")
        ident = (origin.get("tx_hash"), origin.get("unit_index"))
        if not key or key in current_keys or ident in seen:
            continue
        seen.add(ident)
        old_text = origin.get("unit_text") or ""
        guard = _ACCOUNT_GUARD.search(old_text)
        kept_inside = _kept_inside(old_text, normalized)
        rows.append({
            "index": next_index,
            "sha256": origin.get("unit_sha256"),
            "text": old_text,
            "source_rule_sha256": (
                sha256_text(source_by_key[normalize_unit(old_text)])
                if normalize_unit(old_text) in source_by_key else None
            ),
            "status": "partly_replaced" if kept_inside is not None else "not_in_force",
            "owners": [origin["sender"]] if origin.get("sender") else [],
            "owner": origin.get("sender"),
            "mixed": False,
            "streams": sorted(set(origin.get("stream_names") or []),
                              key=lambda name: int(name[1:])),
            "guard": guard.group(1).lower() if guard else None,
            "conditional": bool(guard),
            "overlaps": [],
            "kept_inside": kept_inside,
            "holds": False,
            "installed_at": origin.get("block_number"),
            "current": False,
        })
        next_index += 1

    return rows, unmatched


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


def _origins_at(height: int) -> list[dict]:
    """Unit origins that are on the canonical chain at or before `height`.

    A reorged-out block keeps its rows, so the row's own block hash must be on
    the canonical path. The stream names were saved at apply, so a read does not
    parse the text again.
    """
    try:
        canonical = db.canonical_block_hashes_through(height)
    except Exception:
        # A node with no canonical chain record cannot confirm any origin. The
        # text is still served; ownership says unknown rather than guessing.
        return []
    try:
        origins = db.load_rule_unit_origins()
    except Exception:
        return []
    out = []
    for row in origins:
        if row.get("block_hash") not in canonical:
            continue
        if row.get("block_number") is not None and int(row["block_number"]) > height:
            continue
        out.append(row)
    return out


def _owner_verification(at_head: bool, journal_head, latest: dict):
    """(verified, replay_only, reason) for the replayed head.

    The replay is always served. `verified` is true only when the head view
    replayed the journal head in the latest commit record and the process owner
    is active. A mismatch is not a replay-only answer: the text may belong to a
    branch the node no longer enforces, so it is refused.
    """
    if not at_head or latest.get("journal_head") is None:
        return True, False, None
    if journal_head != latest["journal_head"]:
        raise RulesViewUnavailable(
            "mismatch: the replayed journal head is not the committed head"
        )
    owner = tau_authority.current_owner()
    owner_state = getattr(owner, "state", None) if owner is not None else None
    if owner is None:
        return (
            False, True,
            "the authoritative owner is not initialized in this process",
        )
    if owner_state != tau_authority.ACTIVE:
        return False, True, f"the authoritative owner is {owner_state}"
    return True, False, None


def _one_rebuild(fn):
    """Run one reconstruction at a time, with a bounded wait for the slot."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if not _SPEC_REBUILD_LOCK.acquire(
                timeout=_SPEC_REBUILD_WAIT_SECONDS):
            raise RulesViewUnavailable(
                "busy: another active-rules rebuild is still running"
            )
        try:
            return fn(*args, **kwargs)
        finally:
            _SPEC_REBUILD_LOCK.release()
    return wrapper


@_one_rebuild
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
    latest = snapshot.get("latest_commit") or {}
    at_head = target == snapshot.get("latest_height")
    verified, replay_only, verify_reason = _owner_verification(
        at_head, journal_head, latest
    )
    cache_key = (
        block_hash, journal_sequence, journal_head, sha256_text(baseline),
    )
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    started = time.monotonic()
    deadline = started + _SPEC_REBUILD_DEADLINE_SECONDS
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
                deadline=deadline,
            )
            text = session.current_spec()
            state = session.state()
        else:
            text = baseline
            state = {"spec_revision": 0}
    except RulesViewUnavailable:
        raise
    except tau_speculation.WorkerTimeout as exc:
        raise RulesViewUnavailable(
            f"timeout: the rebuild at #{target} passed its "
            f"{_SPEC_REBUILD_DEADLINE_SECONDS:.0f}s deadline: {exc}"
        ) from exc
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
    units, unmatched = _units(text, entries, _origins_at(target), target)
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
        "verified": verified,
        "replay_only": replay_only,
        "verify_reason": verify_reason,
        "rebuild_ms": round((time.monotonic() - started) * 1000, 1),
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


def authority_chain(clauses: list[dict]) -> list[dict]:
    """Label the account's authority rules by level, from the clause rows.

    Main has R0 at the policy stream, R1 at the guard index, and R2 to R4 below
    it. The view does not evaluate them. It reports which are present at the
    same block, with the transaction that installed each one.
    """
    by_stream = {int(row["target_stream"]): row for row in clauses}
    out = []

    def _row(level, name, stream):
        row = by_stream.get(stream)
        if row is None:
            return
        out.append({
            "level": level,
            "name": name,
            "target_stream": stream,
            "clause_body": row.get("clause_body"),
            "sha256": row.get("sha256"),
            "tx_hash": row.get("tx_hash"),
            "block_number": row.get("block_number"),
            "block_hash": row.get("block_hash"),
        })

    _row(0, "R0 policy", tau_defs.USER_POLICY_STREAM_INDEX)
    _row(1, "R1 guard", tau_defs.RULE_CHANGE_GUARD_INDEX)
    for level in range(2, tau_defs.MAX_AUTHORITY_LEVELS + 1):
        _row(level, f"R{level}", tau_defs.authority_index(level))
    return out


def _change_kind(target_stream, action) -> int | None:
    """The main change kind for a target stream and an action, if known."""
    if not isinstance(target_stream, int):
        return None
    revoking = action == "revoked"
    if target_stream == tau_defs.USER_POLICY_STREAM_INDEX:
        return (tau_defs.RULE_CHANGE_KIND_REVOKE_POLICY if revoking
                else tau_defs.RULE_CHANGE_KIND_SET_POLICY)
    level = tau_defs.authority_level(target_stream)
    if level is None:
        return None
    return tau_defs.authority_kind("revoke" if revoking else "set", level)


def _failed_changes_at(height: int, head_hash: str) -> list[dict]:
    """Rule changes that did not take effect, with the sender and the reason."""
    try:
        outcomes = db.load_rule_outcomes_through(height, head_hash)
    except Exception:
        return []
    out = []
    for row in outcomes:
        if row["accepted"]:
            continue
        detail = row.get("detail") or {}
        block = db.get_block_by_hash(row["block_hash"]) or {}
        ids = block.get("tx_ids") or []
        txs = block.get("transactions") or []
        sender = None
        if row["tx_hash"] in ids and len(ids) == len(txs):
            tx = txs[ids.index(row["tx_hash"])]
            if isinstance(tx, dict):
                sender = tx.get("sender_pubkey")
        out.append({
            "tx_hash": row["tx_hash"],
            "block_hash": row["block_hash"],
            "sender": sender,
            "outcome": row["outcome"],
            "kind": _change_kind(detail.get("target_stream"), detail.get("action")),
            "action": detail.get("action"),
            "target_stream": detail.get("target_stream"),
            "reason": detail.get("reason") or detail.get("detail"),
        })
    return out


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
            failed = _failed_changes_at(target, head_hash)
            if account:
                failed = [row for row in failed
                          if row["sender"] == account.lower()]
            return {
                "height": target,
                "block_hash": spec["block_hash"],
                "running_spec": spec,
                "clauses": clause_state["clauses"],
                "authority": (
                    authority_chain(clause_state["clauses"]) if account else []
                ),
                "failed": failed,
                "clauses_source": clause_state["source"],
                "clauses_complete": clause_state["complete"],
                "clauses_note": (
                    None if clause_state["complete"] else
                    "clause history does not cover this height; the list is partial"
                ),
                "units_complete": not spec["unmatched"],
                "limits": {
                    "cache_entries": _SPEC_CACHE_MAX,
                    "rebuild_slots": 1,
                    "rebuild_wait_seconds": _SPEC_REBUILD_WAIT_SECONDS,
                    "rebuild_deadline_seconds": _SPEC_REBUILD_DEADLINE_SECONDS,
                    "origin_rows": "one per unit per accepted rule tx",
                    "unit_match": "exact normalized text only",
                    "unit_status": "membership in the engine text",
                },
                "account": account.lower() if isinstance(account, str) else None,
            }
    raise RulesViewUnavailable(
        "the canonical head moved while the view was being read; retry"
    )
