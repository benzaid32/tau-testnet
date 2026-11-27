"""One payment rule per account. Host state, output checks and atomic apply.

The clause is the policy. This module owns the signed config, the counters,
the held lots, the output checks and the apply rule. It never reads chain
state directly. The engine passes the free balance and a clause evaluator, and
applies the returned deltas.

The rule text is a normal Tau unit. The host supplies the fixed input map and
reads the fixed output map. A clause writes a slot and an amount. The host maps
the slot to a fixed key or to the open key the executor named. A payment to
slot 0 is the owner. A credit output to slot 0 is not a spend; the owner's net
is the gross minus the payments and the hold. An execute or due output to slot
0 releases held funds to the owner's free balance.

The held balance is a rule output. The owner cannot spend it. A payment takes
released lots first, oldest first, then the free balance. A locked lot cannot
pay. A close pays the slots, releases the rest to the refund slot and closes.
An update is refused while the rule holds funds. Remove releases the held
balance to the refund slot.

The module is pure host logic. The engine owns the block apply, the fee, the
o5 evaluator and the clause registry. This module is where the checks live so
they can be tested without a running node.
"""
from __future__ import annotations

import calendar as _calendar
import copy
import json
import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from blake3 import blake3

from consensus.rule_offers import (
    RuleOfferShapeError,
    clause_body_v1,
    clause_output_streams,
    normalize_acceptor_pubkey,
    screen_clause_structure,
)


# Trigger bits in the signed config.
TRIGGER_DUE = 1
TRIGGER_CREDIT = 2
TRIGGER_EXECUTE = 4
TRIGGER_VALUES = {1: TRIGGER_DUE, 2: TRIGGER_CREDIT, 3: TRIGGER_EXECUTE}

# Period kinds. `seconds` is a fixed window. The other three are UTC calendar
# buckets used only as the `i8` fact; the schedule anchor is `first_due_at`.
PERIOD_DAY = "day"
PERIOD_WEEK = "week"
PERIOD_MONTH = "month"
PERIOD_SECONDS = "seconds"
PERIOD_KINDS = frozenset({PERIOD_DAY, PERIOD_WEEK, PERIOD_MONTH, PERIOD_SECONDS})

MAX_PARTIES = 8
MAX_MEMORY = 4
MAX_HOLDS = 16
MAX_CLAUSE_BYTES = 8192
MAX_AMOUNT = (1 << 63) - 1
MAX_OCCURRENCES = (1 << 31) - 1
MAX_PERIOD_SECONDS = 366 * 24 * 60 * 60
FIVE_YEARS = 5 * 366 * 24 * 60 * 60
MIN_NEXT_DUE_DELAY = 60 * 60

PAYMENT_OUTPUT_STREAMS = frozenset(range(30, 46))
PAYMENT_INPUT_STREAMS = frozenset(
    list(range(1, 23)) + list(range(30, 38)) + list(range(40, 48))
)

# --- Transaction types -------------------------------------------------------
#
# One owner rule per account. The owner signs install, update and remove.
# Anyone signs execute and close, and pays that transaction's normal fee.
# The names are part of the wire format: changing one is a hard fork.

TX_TYPE_PAYMENT_INSTALL = "payment_install"
TX_TYPE_PAYMENT_UPDATE = "payment_update"
TX_TYPE_PAYMENT_REMOVE = "payment_remove"
TX_TYPE_PAYMENT_EXECUTE = "payment_execute"
TX_TYPE_PAYMENT_CLOSE = "payment_close"

PAYMENT_RULE_TX_TYPES = frozenset({
    TX_TYPE_PAYMENT_INSTALL,
    TX_TYPE_PAYMENT_UPDATE,
    TX_TYPE_PAYMENT_REMOVE,
    TX_TYPE_PAYMENT_EXECUTE,
    TX_TYPE_PAYMENT_CLOSE,
})
PAYMENT_OWNER_TX_TYPES = frozenset({
    TX_TYPE_PAYMENT_INSTALL,
    TX_TYPE_PAYMENT_UPDATE,
    TX_TYPE_PAYMENT_REMOVE,
})

MAX_EXECUTOR_WORDS = 8

_INPUT_READ_RE = re.compile(r"(?<![A-Za-z0-9_])i(\d+)\s*\[")
_HEX_RE = re.compile(r"#x([0-9a-fA-F]+)")
_BIN_RE = re.compile(r"#b([01]+)")

ZERO_MEMORY = (0, 0, 0, 0)


class PaymentRuleError(ValueError):
    """A typed refusal. The reason is stable for tests and RPC callers."""

    def __init__(self, reason: str, detail: str = ""):
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason}: {detail}" if detail else reason)


@dataclass(frozen=True)
class PaymentConfig:
    """The signed part of a payment rule. The clause carries the policy."""

    owner: str
    parties: Tuple[str, ...]          # 8 entries; fixed key or "" for an open slot
    open_slots: int                   # bitmask, bit 0 is never open
    triggers: int                     # bitmask: due 1, credit 2, execute 4
    period_kind: str                  # day, week, month, seconds
    period_seconds: int               # used when period_kind == seconds
    first_due_at: int
    hard_end: int
    refund_slot: int
    max_per_run: int
    max_total: int
    max_occurrences: int
    max_fee_per_run: int
    o5_exempt: int = 0                # bitmask of slots exempt from o5


@dataclass
class HoldLot:
    amount: int
    release_at: int
    created_at: int
    created_height: int


@dataclass
class PaymentRule:
    config: PaymentConfig
    version: int
    clause: str
    rule_hash: str
    next_due: int
    period_index: int
    paid_this_period: int
    paid_total: int
    occurrences: int
    memory: Tuple[int, int, int, int]
    holds: List[HoldLot]
    closed: bool = False
    installed_at: int = 0
    updated_at: int = 0


@dataclass(frozen=True)
class PaymentLeg:
    slot: int
    party: str
    amount: int
    rule_leg: bool = True


@dataclass
class PaymentRunResult:
    owner: str
    trigger: int
    rule: PaymentRule
    inputs: Dict[str, str]
    outputs: Dict[str, int]
    payments: Tuple[PaymentLeg, ...]
    owner_release: int
    hold_added: int
    hold_release_at: int
    close: bool
    refund: int
    refund_party: str
    free_delta: int
    held_used: int
    fee: int
    paid_this_period: int
    paid_total: int
    occurrences: int
    next_due: int
    memory: Tuple[int, ...]
    prior_memory: Tuple[int, ...]
    prior_next_due: int
    status: str
    removed: bool = False
    dry_run: bool = False

    @property
    def is_noop(self) -> bool:
        """True when the rule did nothing: no payment, hold, close or marker."""
        return (
            not self.payments
            and self.owner_release == 0
            and self.hold_added == 0
            and not self.close
            and self.refund == 0
            and self.fee == 0
            and self.memory == self.prior_memory
            and self.next_due == self.prior_next_due
        )


# --- Config and clause checks ----------------------------------------------

def _require_int(value: Any, name: str, *, minimum: int = 0,
                 maximum: int = MAX_AMOUNT) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PaymentRuleError("config_invalid", f"{name} must be an integer")
    if value < minimum or value > maximum:
        raise PaymentRuleError(
            "config_invalid", f"{name} must be between {minimum} and {maximum}"
        )
    return value


def _require_key(value: Any, name: str) -> str:
    try:
        return normalize_acceptor_pubkey(value)
    except RuleOfferShapeError as exc:
        raise PaymentRuleError("config_invalid", f"{name}: {exc}") from exc


# --- Wire parsers -----------------------------------------------------------
#
# These are the only readers of a payment transaction payload. Admission and
# apply both call them, so a field that is accepted at admission is the same
# field the engine applies. The signed preimage lists the same field names in
# consensus/tx_signing.py; a field absent there is not signed.

_CONFIG_FIELDS = (
    "owner",
    "parties",
    "open_slots",
    "triggers",
    "period_kind",
    "period_seconds",
    "first_due_at",
    "hard_end",
    "refund_slot",
    "max_per_run",
    "max_total",
    "max_occurrences",
    "max_fee_per_run",
    "o5_exempt",
)
_REQUIRED_CONFIG_FIELDS = tuple(
    name for name in _CONFIG_FIELDS if name not in ("period_seconds", "o5_exempt")
)


def parse_payment_config(raw: Any) -> PaymentConfig:
    """Build the signed config from its JSON object form.

    The object form is the wire form. The dataclass is the apply form. Both
    sides use this one parser, so a spelling difference cannot make admission
    accept a config that apply reads another way.
    """
    if not isinstance(raw, Mapping):
        raise PaymentRuleError("config_invalid", "config must be an object")
    missing = [name for name in _REQUIRED_CONFIG_FIELDS if name not in raw]
    if missing:
        raise PaymentRuleError(
            "config_invalid", "config is missing: " + ", ".join(missing)
        )
    unknown = sorted(set(raw) - set(_CONFIG_FIELDS))
    if unknown:
        raise PaymentRuleError(
            "config_invalid", "config has unknown fields: " + ", ".join(unknown)
        )

    owner_raw = raw["owner"]
    if not isinstance(owner_raw, str):
        raise PaymentRuleError("config_invalid", "owner must be a hex key")
    owner = _require_key(owner_raw, "owner")

    parties_raw = raw["parties"]
    if not isinstance(parties_raw, (list, tuple)) or len(parties_raw) != MAX_PARTIES:
        raise PaymentRuleError(
            "config_invalid", f"parties must have {MAX_PARTIES} entries"
        )
    open_slots = _require_int(raw["open_slots"], "open_slots", maximum=0xFF)
    parties: List[str] = []
    for slot, value in enumerate(parties_raw):
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise PaymentRuleError(
                "config_invalid", f"parties[{slot}] must be a hex key or empty"
            )
        if open_slots & (1 << slot):
            if value:
                raise PaymentRuleError(
                    "config_invalid", f"open slot {slot} must have no key"
                )
            parties.append("")
        elif value:
            parties.append(_require_key(value, f"parties[{slot}]"))
        else:
            parties.append("")

    period_kind = raw["period_kind"]
    if not isinstance(period_kind, str):
        raise PaymentRuleError("config_invalid", "period_kind must be a string")

    return PaymentConfig(
        owner=owner,
        parties=tuple(parties),
        open_slots=open_slots,
        triggers=_require_int(raw["triggers"], "triggers", minimum=1, maximum=7),
        period_kind=period_kind,
        period_seconds=_require_int(
            raw.get("period_seconds", 0),
            "period_seconds",
            maximum=MAX_PERIOD_SECONDS,
        ),
        first_due_at=_require_int(raw["first_due_at"], "first_due_at"),
        hard_end=_require_int(raw["hard_end"], "hard_end"),
        refund_slot=_require_int(raw["refund_slot"], "refund_slot", maximum=7),
        max_per_run=_require_int(raw["max_per_run"], "max_per_run"),
        max_total=_require_int(raw["max_total"], "max_total"),
        max_occurrences=_require_int(
            raw["max_occurrences"], "max_occurrences", maximum=MAX_OCCURRENCES
        ),
        max_fee_per_run=_require_int(raw["max_fee_per_run"], "max_fee_per_run"),
        o5_exempt=_require_int(raw.get("o5_exempt", 0), "o5_exempt", maximum=0xFF),
    )


@dataclass(frozen=True)
class PaymentRuleWrite:
    """A parsed install or update payload."""

    config: PaymentConfig
    rule_text: str


def parse_payment_rule_write(tx: Mapping[str, Any]) -> PaymentRuleWrite:
    rule_text = tx.get("rule_text")
    if not isinstance(rule_text, str) or not rule_text:
        raise PaymentRuleError("rule_shape", "rule_text must be a non-empty string")
    return PaymentRuleWrite(
        config=parse_payment_config(tx.get("config")),
        rule_text=rule_text,
    )


def validate_payment_rule_text(rule_text: str, config: PaymentConfig) -> str:
    """Canonical clause body, or raise. Shared by admission and apply."""
    body = _canonical_body(rule_text)
    _validate_clause(body, config)
    return body


def parse_payment_owner(tx: Mapping[str, Any]) -> str:
    owner = tx.get("owner")
    if not isinstance(owner, str):
        raise PaymentRuleError("config_invalid", "owner must be a hex key")
    return _require_key(owner, "owner")


@dataclass(frozen=True)
class PaymentExecuteRequest:
    owner: str
    version: int
    amount: int
    open_keys: Dict[int, str]
    executor_data: Tuple[int, ...]


def parse_payment_execute(tx: Mapping[str, Any]) -> PaymentExecuteRequest:
    owner = parse_payment_owner(tx)
    version = _require_int(tx.get("version"), "version", minimum=1)
    amount = _require_int(tx.get("amount"), "amount", minimum=1)
    raw_keys = tx.get("open_keys") or {}
    if not isinstance(raw_keys, Mapping):
        raise PaymentRuleError("config_invalid", "open_keys must be an object")
    open_keys: Dict[int, str] = {}
    for raw_slot, raw_key in raw_keys.items():
        try:
            slot = int(raw_slot)
        except (TypeError, ValueError) as exc:
            raise PaymentRuleError(
                "config_invalid", "open slot must be an integer"
            ) from exc
        if slot < 0 or slot >= MAX_PARTIES:
            raise PaymentRuleError("config_invalid", "open slot is out of range")
        if slot in open_keys:
            raise PaymentRuleError("config_invalid", "duplicate open slot")
        open_keys[slot] = _require_key(raw_key, f"open_keys[{slot}]")
    raw_data = tx.get("executor_data") or ()
    if not isinstance(raw_data, (list, tuple)):
        raise PaymentRuleError("config_invalid", "executor_data must be a list")
    if len(raw_data) > MAX_EXECUTOR_WORDS:
        raise PaymentRuleError(
            "config_invalid", f"executor_data has at most {MAX_EXECUTOR_WORDS} words"
        )
    data = tuple(
        _require_int(value, f"executor_data[{index}]")
        for index, value in enumerate(raw_data)
    )
    return PaymentExecuteRequest(
        owner=owner,
        version=version,
        amount=amount,
        open_keys=open_keys,
        executor_data=data,
    )


def _normalize_config(config: PaymentConfig, now: int,
                      installed_at: Optional[int] = None) -> PaymentConfig:
    if not isinstance(config, PaymentConfig):
        raise PaymentRuleError("config_invalid", "config must be a PaymentConfig")
    if not isinstance(now, int) or now < 0:
        raise PaymentRuleError("config_invalid", "now must be a non-negative integer")
    install_time = now if installed_at is None else installed_at
    owner = _require_key(config.owner, "owner")
    if len(config.parties) != MAX_PARTIES:
        raise PaymentRuleError(
            "config_invalid", f"parties must have {MAX_PARTIES} entries"
        )
    open_slots = _require_int(config.open_slots, "open_slots", maximum=0xFF)
    if open_slots & 1:
        raise PaymentRuleError("config_invalid", "slot 0 cannot be open")
    parties: List[str] = []
    for slot in range(MAX_PARTIES):
        key = config.parties[slot]
        is_open = bool(open_slots & (1 << slot))
        if is_open:
            if key not in ("", None):
                raise PaymentRuleError(
                    "config_invalid", f"open slot {slot} must have no key"
                )
            parties.append("")
        else:
            if not key:
                if slot == 0:
                    raise PaymentRuleError(
                        "config_invalid", "slot 0 must be the owner"
                    )
                parties.append("")
                continue
            parties.append(_require_key(key, f"parties[{slot}]"))
    if parties[0] != owner:
        raise PaymentRuleError("config_invalid", "slot 0 must be the owner")

    triggers = _require_int(config.triggers, "triggers", minimum=1, maximum=7)
    refund_slot = _require_int(config.refund_slot, "refund_slot", maximum=7)
    if open_slots & (1 << refund_slot):
        raise PaymentRuleError("config_invalid", "the refund slot must be fixed")
    if not parties[refund_slot]:
        raise PaymentRuleError("config_invalid", "the refund slot needs a key")

    period_kind = config.period_kind
    if period_kind not in PERIOD_KINDS:
        raise PaymentRuleError(
            "config_invalid",
            "period_kind must be day, week, month or seconds",
        )
    period_seconds = 0
    if period_kind == PERIOD_SECONDS:
        period_seconds = _require_int(
            config.period_seconds, "period_seconds", minimum=1,
            maximum=MAX_PERIOD_SECONDS,
        )
    elif config.period_seconds not in (0, None):
        raise PaymentRuleError(
            "config_invalid", "period_seconds is only used with period_kind seconds"
        )

    first_due_at = _require_int(config.first_due_at, "first_due_at")
    hard_end = _require_int(config.hard_end, "hard_end")
    if hard_end <= now:
        raise PaymentRuleError("hard_end", "hard_end must be after the install time")
    if hard_end > install_time + FIVE_YEARS:
        raise PaymentRuleError("hard_end", "hard_end is more than five years after install")
    if triggers & TRIGGER_DUE:
        if first_due_at <= 0:
            raise PaymentRuleError("first_due", "a due rule needs a first_due_at")
        if first_due_at >= hard_end:
            raise PaymentRuleError("first_due", "first_due_at must be before hard_end")
    elif first_due_at < 0:
        raise PaymentRuleError("first_due", "first_due_at cannot be negative")
    elif first_due_at >= hard_end:
        raise PaymentRuleError("first_due", "first_due_at must be before hard_end")

    max_per_run = _require_int(config.max_per_run, "max_per_run")
    max_total = _require_int(config.max_total, "max_total")
    max_occurrences = _require_int(
        config.max_occurrences, "max_occurrences", maximum=MAX_OCCURRENCES
    )
    max_fee_per_run = _require_int(config.max_fee_per_run, "max_fee_per_run")
    o5_exempt = _require_int(config.o5_exempt, "o5_exempt", maximum=0xFF)

    return replace(
        config,
        owner=owner,
        parties=tuple(parties),
        open_slots=open_slots,
        triggers=triggers,
        period_kind=period_kind,
        period_seconds=period_seconds,
        first_due_at=first_due_at,
        hard_end=hard_end,
        refund_slot=refund_slot,
        max_per_run=max_per_run,
        max_total=max_total,
        max_occurrences=max_occurrences,
        max_fee_per_run=max_fee_per_run,
        o5_exempt=o5_exempt,
    )


def _canonical_body(rule_text: str) -> str:
    try:
        return clause_body_v1(rule_text)
    except RuleOfferShapeError as exc:
        raise PaymentRuleError("rule_shape", str(exc)) from exc


def _validate_clause(body: str, config: PaymentConfig) -> None:
    if len(body.encode("utf-8")) > MAX_CLAUSE_BYTES:
        raise PaymentRuleError(
            "rule_clause_too_large",
            f"clause is larger than {MAX_CLAUSE_BYTES} bytes",
        )
    structure = screen_clause_structure(body)
    if structure is not None:
        raise PaymentRuleError("rule_clause_structure", structure)
    outputs = clause_output_streams(body)
    bad_outputs = [stream for stream in outputs if stream not in PAYMENT_OUTPUT_STREAMS]
    if bad_outputs:
        raise PaymentRuleError(
            "rule_output_stream",
            "the clause writes outside the payment output map: "
            + ", ".join(f"o{stream}" for stream in bad_outputs),
        )
    reads = {int(match.group(1)) for match in _INPUT_READ_RE.finditer(body)}
    bad_inputs = sorted(stream for stream in reads if stream not in PAYMENT_INPUT_STREAMS)
    if bad_inputs:
        raise PaymentRuleError(
            "rule_input_stream",
            "the clause reads outside the payment input map: "
            + ", ".join(f"i{stream}" for stream in bad_inputs),
        )


def _clause_hash(body: str) -> str:
    return blake3(body.encode("utf-8")).hexdigest()


# --- Time and period helpers ------------------------------------------------

def _utc(seconds: int) -> datetime:
    return datetime.fromtimestamp(int(seconds), tz=timezone.utc)


def _calendar_facts(seconds: int) -> Tuple[int, int, int, int]:
    moment = _utc(seconds)
    return (
        moment.weekday(),
        moment.hour,
        moment.day,
        _calendar.monthrange(moment.year, moment.month)[1],
    )


def _period_index(seconds: int, config: PaymentConfig) -> int:
    if config.period_kind == PERIOD_SECONDS:
        anchor = config.first_due_at if config.first_due_at > 0 else 0
        if seconds < anchor:
            return 0
        return (seconds - anchor) // config.period_seconds
    moment = _utc(seconds)
    if config.period_kind == PERIOD_DAY:
        return moment.year * 10000 + moment.month * 100 + moment.day
    if config.period_kind == PERIOD_MONTH:
        return moment.year * 100 + moment.month
    iso = moment.isocalendar()
    return iso.year * 100 + iso.week


def _at_anchor_day(year: int, month: int, anchor: datetime) -> datetime:
    day = min(anchor.day, _calendar.monthrange(year, month)[1])
    return anchor.replace(year=year, month=month, day=day)


def _next_anchor(seconds: int, config: PaymentConfig) -> int:
    """The next schedule point after `seconds`, or hard_end when none is left."""
    if config.period_kind == PERIOD_SECONDS:
        if seconds < config.first_due_at:
            return config.first_due_at
        span = config.period_seconds
        return config.first_due_at + ((seconds - config.first_due_at) // span + 1) * span
    anchor = _utc(config.first_due_at)
    now = _utc(seconds)
    if config.period_kind == PERIOD_DAY:
        candidate = now.replace(
            hour=anchor.hour, minute=anchor.minute, second=anchor.second,
            microsecond=0,
        )
        if candidate <= now:
            candidate += timedelta(days=1)
        return int(candidate.timestamp())
    if config.period_kind == PERIOD_WEEK:
        candidate = now.replace(
            hour=anchor.hour, minute=anchor.minute, second=anchor.second,
            microsecond=0,
        )
        delta = (anchor.weekday() - now.weekday()) % 7
        candidate += timedelta(days=delta)
        if candidate <= now:
            candidate += timedelta(days=7)
        return int(candidate.timestamp())
    # Month. Anchor on the first due's day, clamped to the month length. A rule
    # on the 31st runs on the last day of a short month and returns to the 31st.
    year, month = now.year, now.month
    for _ in range(0, 61):
        candidate = _at_anchor_day(year, month, anchor)
        candidate = candidate.replace(
            hour=anchor.hour, minute=anchor.minute, second=anchor.second,
            microsecond=0,
        )
        if candidate > now:
            return int(candidate.timestamp())
        month += 1
        if month > 12:
            month = 1
            year += 1
    return config.hard_end


# --- Held lots --------------------------------------------------------------

def _is_released(lot: HoldLot, now: int) -> bool:
    return lot.release_at == 0 or lot.release_at <= now


def _held_totals(holds: Sequence[HoldLot], now: int) -> Tuple[int, int, int]:
    released = 0
    locked = 0
    future: List[int] = []
    for lot in holds:
        if _is_released(lot, now):
            released += lot.amount
        else:
            locked += lot.amount
            future.append(lot.release_at)
    return released, locked, (min(future) if future else 0)


def _held_total(holds: Sequence[HoldLot]) -> int:
    return sum(lot.amount for lot in holds)


def _consume_holds(holds: Sequence[HoldLot], amount: int,
                   now: int) -> List[HoldLot]:
    """Take released lots oldest first. Return the remaining lots."""
    if amount < 0:
        raise PaymentRuleError("source_short", "negative hold consumption")
    remaining = amount
    out: List[HoldLot] = []
    for lot in holds:
        if remaining > 0 and _is_released(lot, now):
            take = min(lot.amount, remaining)
            remaining -= take
            left = lot.amount - take
            if left > 0:
                out.append(HoldLot(left, lot.release_at, lot.created_at,
                                   lot.created_height))
        else:
            out.append(HoldLot(lot.amount, lot.release_at, lot.created_at,
                               lot.created_height))
    if remaining > 0:
        raise PaymentRuleError("source_short", "released held is short")
    return out


# --- Output parsing ---------------------------------------------------------

def _to_int(value: Any, name: str) -> int:
    if value is None:
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if not text:
        return 0
    if text.lower() in ("true", "false"):
        return 1 if text.lower() == "true" else 0
    match = _HEX_RE.search(text)
    if match:
        return int(match.group(1), 16)
    match = _BIN_RE.search(text)
    if match:
        return int(match.group(1), 2)
    try:
        return int(text, 10)
    except ValueError as exc:
        raise PaymentRuleError("rule_eval_failed",
                               f"{name} is not an integer: {text!r}") from exc


def _parse_outputs(raw: Any, config: PaymentConfig) -> Dict[str, int]:
    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        raise PaymentRuleError("rule_eval_failed",
                               "the clause evaluator did not return a map")
    values: Dict[str, int] = {}
    for slot in range(MAX_PARTIES):
        name = f"o{30 + slot}"
        value = _to_int(raw.get(name, 0), name)
        if value < 0 or value > MAX_AMOUNT:
            raise PaymentRuleError("rule_out_of_bounds", f"{name} is out of range")
        values[name] = value
    close = _to_int(raw.get("o38", 0), "o38")
    if close not in (0, 1):
        raise PaymentRuleError("rule_out_of_bounds", "o38 must be 0 or 1")
    values["o38"] = close
    hold = _to_int(raw.get("o39", 0), "o39")
    if hold < 0 or hold > MAX_AMOUNT:
        raise PaymentRuleError("rule_out_of_bounds", "o39 is out of range")
    values["o39"] = hold
    release = _to_int(raw.get("o40", 0), "o40")
    if release < 0 or release > config.hard_end:
        raise PaymentRuleError("rule_out_of_bounds", "o40 is outside the hard end")
    values["o40"] = release
    next_due = _to_int(raw.get("o41", 0), "o41")
    if next_due < 0 or next_due > config.hard_end:
        raise PaymentRuleError("rule_out_of_bounds", "o41 is outside the hard end")
    values["o41"] = next_due
    for index in range(MAX_MEMORY):
        name = f"o{42 + index}"
        value = _to_int(raw.get(name, 0), name)
        if value < 0 or value > MAX_AMOUNT:
            raise PaymentRuleError("rule_out_of_bounds", f"{name} is out of range")
        values[name] = value
    return values


# --- Manager ----------------------------------------------------------------

class PaymentRuleLifecycleManager:
    """Holds the account rules and applies one rule run at a time.

    The engine composes this manager into the block lifecycle beside the rule
    offers and approvals. Deep-copying the manager gives a fork-consistent
    snapshot. `root()` commits the rule records to the state hash.
    """

    def __init__(self, rules: Optional[Mapping[str, PaymentRule]] = None):
        self.rules: Dict[str, PaymentRule] = {
            owner: copy.deepcopy(rule) for owner, rule in (rules or {}).items()
        }
        self._root_cache: Optional[str] = None

    # -- lookup ------------------------------------------------------------

    def is_empty(self) -> bool:
        return not self.rules

    def get(self, owner: str) -> Optional[PaymentRule]:
        try:
            owner = normalize_acceptor_pubkey(owner)
        except RuleOfferShapeError:
            return None
        return self.rules.get(owner)

    def due_owners(self, now: int) -> List[str]:
        due: List[Tuple[int, str]] = []
        for owner, rule in self.rules.items():
            if rule.closed:
                continue
            if not (rule.config.triggers & TRIGGER_DUE):
                continue
            if rule.next_due <= 0 or rule.next_due > now:
                continue
            due.append((rule.next_due, owner))
        return [owner for _, owner in sorted(due)]

    def held_total(self, owner: str, *, now: Optional[int] = None) -> int:
        """Total held for an owner, or the released+locked split at `now`.

        The engine subtracts this from the account balance to get the free
        balance a rule run may spend. A matured lot is still held: only a rule
        run can move it, so a normal transfer cannot take it.
        """
        rule = self.get(owner)
        if rule is None:
            return 0
        if now is None:
            return _held_total(rule.holds)
        released, locked, _ = _held_totals(rule.holds, now)
        return released + locked

    # -- lifecycle ---------------------------------------------------------

    def install(self, config: PaymentConfig, rule_text: str, *,
                now: int, height: int,
                validate: Optional[Callable[[PaymentRule], None]] = None) -> PaymentRule:
        if not isinstance(now, int) or now < 0:
            raise PaymentRuleError("config_invalid", "now must be a non-negative integer")
        if not isinstance(height, int) or height < 0:
            raise PaymentRuleError("config_invalid", "height must be a non-negative integer")
        config = _normalize_config(config, now)
        if config.owner in self.rules:
            raise PaymentRuleError("rule_exists", "one payment rule per account")
        body = _canonical_body(rule_text)
        _validate_clause(body, config)
        rule = PaymentRule(
            config=config,
            version=1,
            clause=body,
            rule_hash=_clause_hash(body),
            next_due=(config.first_due_at if config.triggers & TRIGGER_DUE else 0),
            period_index=_period_index(now, config),
            paid_this_period=0,
            paid_total=0,
            occurrences=0,
            memory=ZERO_MEMORY,
            holds=[],
            closed=False,
            installed_at=now,
            updated_at=now,
        )
        if validate is not None:
            try:
                validate(rule)
            except PaymentRuleError:
                raise
            except Exception as exc:
                raise PaymentRuleError("rule_validation_failed", str(exc)) from exc
        self.rules[config.owner] = rule
        self._root_cache = None
        return copy.deepcopy(rule)

    def update(self, owner: str, config: PaymentConfig, rule_text: str, *,
               now: int, height: int,
               validate: Optional[Callable[[PaymentRule], None]] = None) -> PaymentRule:
        owner = _require_key(owner, "owner")
        old = self.rules.get(owner)
        if old is None:
            raise PaymentRuleError("rule_not_found", "no payment rule for this account")
        if old.closed:
            raise PaymentRuleError("rule_closed", "the rule is closed")
        if _held_total(old.holds) != 0:
            raise PaymentRuleError("rule_has_hold", "an update is refused while the rule holds funds")
        new_config = _normalize_config(config, now, installed_at=old.installed_at)
        if new_config.owner != owner:
            raise PaymentRuleError("config_invalid", "the owner cannot change")
        if new_config.refund_slot != old.config.refund_slot:
            raise PaymentRuleError("refund_slot_locked", "the refund slot is fixed")
        if new_config.parties[new_config.refund_slot] != old.config.parties[old.config.refund_slot]:
            raise PaymentRuleError("refund_party_locked", "the refund party is fixed")
        refund_bit = 1 << old.config.refund_slot
        if (new_config.o5_exempt ^ old.config.o5_exempt) & refund_bit:
            raise PaymentRuleError("refund_exempt_locked",
                                   "the refund slot's o5 exemption is fixed")
        body = _canonical_body(rule_text)
        _validate_clause(body, new_config)

        schedule_changed = (
            old.config.period_kind != new_config.period_kind
            or old.config.period_seconds != new_config.period_seconds
            or old.config.first_due_at != new_config.first_due_at
        )
        new_rule = copy.deepcopy(old)
        new_rule.config = new_config
        new_rule.version = old.version + 1
        new_rule.clause = body
        new_rule.rule_hash = _clause_hash(body)
        new_rule.holds = []
        new_rule.updated_at = now
        if new_config.triggers & TRIGGER_DUE:
            if schedule_changed:
                new_rule.next_due = (
                    new_config.first_due_at
                    if new_config.first_due_at > now
                    else _next_anchor(now, new_config)
                )
            elif now < old.next_due <= new_config.hard_end:
                new_rule.next_due = old.next_due
            else:
                new_rule.next_due = (
                    new_config.first_due_at
                    if new_config.first_due_at > now
                    else _next_anchor(now, new_config)
                )
            new_rule.next_due = min(new_rule.next_due, new_config.hard_end)
        else:
            new_rule.next_due = 0
        if validate is not None:
            try:
                validate(new_rule)
            except PaymentRuleError:
                raise
            except Exception as exc:
                raise PaymentRuleError("rule_validation_failed", str(exc)) from exc
        self.rules[owner] = new_rule
        self._root_cache = None
        return copy.deepcopy(new_rule)

    def remove(self, owner: str, *, now: int, height: int,
               o5: Optional[Callable[[str, int], bool]] = None) -> PaymentRunResult:
        owner = _require_key(owner, "owner")
        rule = self.rules.get(owner)
        if rule is None:
            raise PaymentRuleError("rule_not_found", "no payment rule for this account")
        refund_party = self._refund_party(rule.config)
        refund = _held_total(rule.holds)
        if refund > 0:
            self._check_o5(rule.config, rule.config.refund_slot, refund_party, refund, o5)
        removed_rule = copy.deepcopy(rule)
        removed_rule.closed = True
        removed_rule.holds = []
        removed_rule.next_due = 0
        removed_rule.updated_at = now
        result = PaymentRunResult(
            owner=owner,
            trigger=0,
            rule=removed_rule,
            inputs={},
            outputs={},
            payments=(),
            owner_release=0,
            hold_added=0,
            hold_release_at=0,
            close=True,
            refund=refund,
            refund_party=refund_party,
            free_delta=(refund if refund_party == owner else 0),
            held_used=refund,
            fee=0,
            paid_this_period=rule.paid_this_period,
            paid_total=rule.paid_total,
            occurrences=rule.occurrences,
            next_due=0,
            memory=rule.memory,
            prior_memory=rule.memory,
            prior_next_due=rule.next_due,
            status="removed",
            removed=True,
        )
        del self.rules[owner]
        self._root_cache = None
        return result

    def close(self, owner: str, *, now: int, height: int,
              o5: Optional[Callable[[str, int], bool]] = None) -> PaymentRunResult:
        owner = _require_key(owner, "owner")
        rule = self.rules.get(owner)
        if rule is None:
            raise PaymentRuleError("rule_not_found", "no payment rule for this account")
        if now < rule.config.hard_end:
            raise PaymentRuleError("not_hard_end", "the permissionless close waits for hard_end")
        refund_party = self._refund_party(rule.config)
        refund = _held_total(rule.holds)
        if refund > 0:
            self._check_o5(rule.config, rule.config.refund_slot, refund_party, refund, o5)
        closed_rule = copy.deepcopy(rule)
        closed_rule.closed = True
        closed_rule.holds = []
        closed_rule.next_due = 0
        closed_rule.updated_at = now
        result = PaymentRunResult(
            owner=owner,
            trigger=0,
            rule=closed_rule,
            inputs={},
            outputs={},
            payments=(),
            owner_release=0,
            hold_added=0,
            hold_release_at=0,
            close=True,
            refund=refund,
            refund_party=refund_party,
            free_delta=(refund if refund_party == owner else 0),
            held_used=refund,
            fee=0,
            paid_this_period=rule.paid_this_period,
            paid_total=rule.paid_total,
            occurrences=rule.occurrences,
            next_due=0,
            memory=rule.memory,
            prior_memory=rule.memory,
            prior_next_due=rule.next_due,
            status="closed",
        )
        self.rules[owner] = closed_rule
        self._root_cache = None
        return result

    # -- the one run path --------------------------------------------------

    def run(self, owner: str, trigger: int, *,
            amount: int = 0,
            sender: str = "",
            executor: str = "",
            expected_version: Optional[int] = None,
            open_keys: Optional[Mapping[int, str]] = None,
            executor_data: Sequence[int] = (),
            calendar_facts: Optional[Sequence[int]] = None,
            now: int,
            height: int,
            free_balance: int,
            evaluate: Callable[[str, Dict[str, str]], Mapping[str, Any]],
            o5: Optional[Callable[[str, int], bool]] = None,
            fee: int = 0,
            dry_run: bool = False) -> PaymentRunResult:
        owner = _require_key(owner, "owner")
        rule = self.rules.get(owner)
        if rule is None:
            raise PaymentRuleError("rule_not_found", "no payment rule for this account")
        if rule.closed:
            raise PaymentRuleError("rule_closed", "the rule is closed")
        if expected_version is not None:
            if (isinstance(expected_version, bool)
                    or not isinstance(expected_version, int)
                    or expected_version < 1):
                raise PaymentRuleError(
                    "config_invalid", "expected_version must be a positive integer"
                )
            if expected_version != rule.version:
                raise PaymentRuleError(
                    "stale_version",
                    f"the execute was built for version {expected_version}, "
                    f"the current version is {rule.version}",
                )
        trigger_bit = TRIGGER_VALUES.get(trigger)
        if trigger_bit is None:
            raise PaymentRuleError("config_invalid", "trigger must be 1, 2 or 3")
        if not (rule.config.triggers & trigger_bit):
            raise PaymentRuleError("trigger_disabled", "the rule does not enable this trigger")
        if now >= rule.config.hard_end:
            raise PaymentRuleError("rule_closed", "hard_end passed; close the rule")
        if trigger == 1 and now < rule.next_due:
            raise PaymentRuleError("not_due", "the rule is not due yet")
        amount = _require_int(amount, "amount")
        free_balance = _require_int(free_balance, "free_balance")
        fee = _require_int(fee, "fee")
        if height < 0:
            raise PaymentRuleError("config_invalid", "height must be non-negative")
        if fee > rule.config.max_fee_per_run:
            raise PaymentRuleError("fee_over_cap", "the due fee is over max_fee_per_run")
        if fee > free_balance:
            raise PaymentRuleError("fee_short", "the free balance cannot pay the fee")
        if fee and trigger != 1:
            raise PaymentRuleError("config_invalid", "only a due run pays the due fee")
        if trigger == 3 and amount <= 0:
            raise PaymentRuleError("config_invalid", "an execute needs a request amount")

        sender_key = _optional_key(sender, "sender")
        executor_key = _optional_key(executor, "executor")
        if trigger == 1:
            sender_key = ""
            executor_key = ""
        elif trigger == 3 and not executor_key:
            raise PaymentRuleError("config_invalid", "an execute needs an executor")
        keys = self._open_keys(rule.config, open_keys or {})
        data = _executor_data(executor_data)
        facts = _calendar_facts(now) if calendar_facts is None else tuple(calendar_facts)
        if len(facts) != 4 or any(int(value) < 0 for value in facts):
            raise PaymentRuleError("config_invalid", "calendar facts need four non-negative values")
        facts = (int(facts[0]), int(facts[1]), int(facts[2]), int(facts[3]))

        work = copy.deepcopy(rule)
        index = _period_index(now, rule.config)
        if index != work.period_index:
            work.period_index = index
            work.paid_this_period = 0
        released, locked, next_release = _held_totals(work.holds, now)
        inputs = _build_inputs(
            rule=work,
            trigger=trigger,
            amount=amount,
            sender_key=sender_key,
            executor_key=executor_key,
            open_keys=keys,
            executor_data=data,
            calendar_facts=facts,
            now=now,
            height=height,
            free_balance=free_balance,
            released=released,
            locked=locked,
            next_release=next_release,
        )
        try:
            raw = evaluate(rule.clause, inputs)
        except PaymentRuleError:
            raise
        except Exception as exc:
            raise PaymentRuleError("rule_eval_failed", str(exc)) from exc
        outputs = _parse_outputs(raw, rule.config)

        amounts = [outputs[f"o{30 + slot}"] for slot in range(MAX_PARTIES)]
        close = bool(outputs["o38"])
        hold = outputs["o39"]
        release = outputs["o40"]
        out_next_due = outputs["o41"]
        memory = tuple(outputs[f"o{42 + index}"] for index in range(MAX_MEMORY))

        if out_next_due and not close:
            if out_next_due < now + MIN_NEXT_DUE_DELAY or out_next_due > rule.config.hard_end:
                raise PaymentRuleError(
                    "rule_out_of_bounds",
                    "o41 must be at least an hour after the block and at most hard_end",
                )

        # A credit's slot 0 output is the owner's own share, not a spend. It does
        # not reduce the net and does not count. On execute and due it is a real
        # release from held to free.
        owner_release = amounts[0] if trigger != 2 else 0
        third_total = sum(amounts[1:])
        payment_total = third_total + owner_release

        free_available = free_balance - fee if trigger == 1 else free_balance
        if trigger == 2:
            source = amount
            if third_total + hold > source:
                raise PaymentRuleError("source_short", "the credit cannot cover the payments and the hold")
            held_used = 0
            free_used = third_total
        else:
            source = released + free_available
            if payment_total + hold > source:
                raise PaymentRuleError("source_short", "the run source cannot cover the payments and the hold")
            held_used = min(payment_total, released)
            free_used = payment_total - held_used
            if hold > free_available - free_used:
                raise PaymentRuleError("source_short", "the hold must come from free balance")

        if payment_total > rule.config.max_per_run:
            raise PaymentRuleError("max_per_run", "the run is over max_per_run")
        if work.paid_total + payment_total > rule.config.max_total:
            raise PaymentRuleError("max_total", "the rule is over max_total")
        if payment_total > 0 and work.occurrences + 1 > rule.config.max_occurrences:
            raise PaymentRuleError("max_occurrences", "the rule is over max_occurrences")

        # o5: a credit split skips it; every debit from held or free passes it
        # unless the slot is exempt. This includes a release to slot 0.
        if trigger != 2:
            for slot in range(MAX_PARTIES):
                if amounts[slot] <= 0:
                    continue
                party = _party_for_slot(rule.config, slot, keys)
                self._check_o5(rule.config, slot, party, amounts[slot], o5)

        payments: List[PaymentLeg] = []
        for slot in range(1, MAX_PARTIES):
            if amounts[slot] > 0:
                payments.append(PaymentLeg(slot, _party_for_slot(rule.config, slot, keys),
                                           amounts[slot]))
        if owner_release > 0:
            # The owner is slot 0. The party is always the owner.
            pass

        prior_memory = rule.memory
        prior_next_due = rule.next_due
        work.paid_this_period = work.paid_this_period + payment_total
        work.paid_total = work.paid_total + payment_total
        if payment_total > 0:
            work.occurrences = work.occurrences + 1
        work.memory = (memory[0], memory[1], memory[2], memory[3])

        remaining = _consume_holds(work.holds, held_used, now)
        if hold > 0:
            if len(remaining) + 1 > MAX_HOLDS:
                raise PaymentRuleError("hold_lot_limit",
                                       f"a rule keeps at most {MAX_HOLDS} hold lots")
            remaining.append(HoldLot(hold, release, now, height))

        refund = 0
        refund_party = ""
        free_delta = 0
        if close:
            refund_party = self._refund_party(rule.config)
            refund = sum(lot.amount for lot in remaining)
            if refund > 0:
                self._check_o5(rule.config, rule.config.refund_slot, refund_party,
                               refund, o5)
            work.holds = []
            work.closed = True
            work.next_due = 0
            if refund_party == owner:
                free_delta += refund
        else:
            work.holds = remaining
            if trigger == 1:
                if out_next_due > 0:
                    work.next_due = out_next_due
                else:
                    work.next_due = min(_next_anchor(now, rule.config),
                                        rule.config.hard_end)
            elif out_next_due > 0:
                work.next_due = out_next_due

        if trigger == 2:
            free_delta += amount - third_total - hold
        else:
            free_delta += owner_release - free_used - hold - fee

        result = PaymentRunResult(
            owner=owner,
            trigger=trigger,
            rule=copy.deepcopy(work),
            inputs=inputs,
            outputs=outputs,
            payments=tuple(payments),
            owner_release=owner_release,
            hold_added=hold,
            hold_release_at=release,
            close=close,
            refund=refund,
            refund_party=refund_party,
            free_delta=free_delta,
            held_used=held_used,
            fee=fee,
            paid_this_period=work.paid_this_period,
            paid_total=work.paid_total,
            occurrences=work.occurrences,
            next_due=work.next_due,
            memory=work.memory,
            prior_memory=prior_memory,
            prior_next_due=prior_next_due,
            status=("closed" if close else "ok"),
            dry_run=dry_run,
        )
        if not dry_run:
            if result.is_noop:
                # A refused or empty execute leaves every marker where it was.
                result.rule = copy.deepcopy(rule)
            else:
                self.rules[owner] = work
                self._root_cache = None
        return result

    # -- state root --------------------------------------------------------

    def root(self) -> str:
        if self._root_cache is not None:
            return self._root_cache
        if not self.rules:
            self._root_cache = ""
            return ""
        payload = {
            "domain": "tau-payment-rules-v1",
            "rules": [
                _rule_payload(self.rules[owner]) for owner in sorted(self.rules)
            ],
        }
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        self._root_cache = blake3(text.encode("utf-8")).hexdigest()
        return self._root_cache

    def snapshot(self) -> Dict[str, PaymentRule]:
        return copy.deepcopy(self.rules)

    def restore(self, snapshot: Mapping[str, PaymentRule]) -> None:
        self.rules = {owner: copy.deepcopy(rule) for owner, rule in snapshot.items()}
        self._root_cache = None

    def snapshot_payload(self) -> List[Dict[str, Any]]:
        """JSON-ready rows for the canonical database.

        The state root uses _rule_payload without the clause text: the hash
        binds it. The database needs the text itself, so each row carries it.
        """
        return [
            {**_rule_payload(self.rules[owner]), "clause": self.rules[owner].clause}
            for owner in sorted(self.rules)
        ]

    def restore_payload(self, rows: Optional[Iterable[Mapping[str, Any]]]) -> None:
        """Rebuild the rule book from the canonical database rows.

        A malformed row is a state error, not a skipped row: a node that
        silently drops a rule would compute a different state root than a
        peer replaying the chain.
        """
        restored: Dict[str, PaymentRule] = {}
        for raw in rows or []:
            rule = _rule_from_payload(raw)
            owner = rule.config.owner
            if owner in restored:
                raise PaymentRuleError("state_invalid", "duplicate stored payment rule")
            restored[owner] = rule
        self.rules = restored
        self._root_cache = None

    # -- helpers -----------------------------------------------------------

    @staticmethod
    def _refund_party(config: PaymentConfig) -> str:
        party = config.parties[config.refund_slot]
        if not party:
            raise PaymentRuleError("config_invalid", "the refund slot is open")
        return party

    @staticmethod
    def _check_o5(config: PaymentConfig, slot: int, party: str, amount: int,
                  o5: Optional[Callable[[str, int], bool]]) -> None:
        if config.o5_exempt & (1 << slot):
            return
        if o5 is None:
            return
        try:
            allowed = bool(o5(party, amount))
        except Exception:
            allowed = False
        if not allowed:
            raise PaymentRuleError("o5_blocked", f"o5 blocks slot {slot}")

    @staticmethod
    def _open_keys(config: PaymentConfig,
                   open_keys: Mapping[int, str]) -> Dict[int, str]:
        keys: Dict[int, str] = {}
        for raw_slot, raw_key in open_keys.items():
            try:
                slot = int(raw_slot)
            except (TypeError, ValueError) as exc:
                raise PaymentRuleError("config_invalid", "open slot must be an integer") from exc
            if slot < 0 or slot >= MAX_PARTIES:
                raise PaymentRuleError("config_invalid", "open slot is out of range")
            if not (config.open_slots & (1 << slot)):
                raise PaymentRuleError("open_slot_not_open", f"slot {slot} is fixed")
            key = _require_key(raw_key, f"open_keys[{slot}]")
            if key == config.owner:
                raise PaymentRuleError(
                    "config_invalid", "an open key must not be the owner"
                )
            keys[slot] = key
        return keys


def dry_run_rule(rule: PaymentRule, *, now: int, height: int,
                 evaluate: Callable[[str, Dict[str, str]], Mapping[str, Any]]
                 ) -> Optional[str]:
    """The install sample set, run through the real one-run path.

    Returns "rule_never_pays" when every sample is a no-op, else None. Raises
    PaymentRuleError on the first sample the host would refuse. The rule is
    inserted into a throwaway manager, so the sample runs see exactly the checks
    a live run sees: source, caps, output bounds and close rules.
    """
    owner = rule.config.owner
    config = rule.config
    manager = PaymentRuleLifecycleManager({owner: rule})

    first_due = int(config.first_due_at) if config.first_due_at > 0 else int(now)
    times = sorted({
        int(now),
        int(rule.installed_at),
        first_due,
        int(config.hard_end) - 1,
    })
    times = [t for t in times if now <= t < config.hard_end] or [int(now)]

    free_values = sorted({0, config.max_per_run, config.max_total, MAX_AMOUNT})

    open_keys: Dict[int, str] = {}
    for slot in range(MAX_PARTIES):
        if config.open_slots & (1 << slot):
            # Shape-valid sample key; the bounded value is what the clause sees.
            open_keys[slot] = "11" * 48
    open_sets = [{}]
    if open_keys:
        open_sets.append(dict(open_keys))

    paid_any = False
    ran_any = False
    for trigger in (1, 2, 3):
        if not (config.triggers & TRIGGER_VALUES[trigger]):
            continue
        if trigger == 1:
            amounts = [0]
            sender_key, executor_key = "", ""
        elif trigger == 2:
            amounts = [0, config.max_per_run, MAX_AMOUNT]
            sender_key, executor_key = "22" * 48, ""
        else:
            amounts = [1, config.max_per_run]
            sender_key, executor_key = "", "33" * 48
        for amount in sorted(set(amounts)):
            for free in free_values:
                for at in times:
                    for keys in open_sets:
                        try:
                            result = manager.run(
                                owner,
                                trigger,
                                amount=amount,
                                sender=sender_key,
                                executor=executor_key,
                                expected_version=(rule.version if trigger == 3 else None),
                                open_keys=keys,
                                executor_data=(0,) * 8,
                                now=at,
                                height=height,
                                free_balance=free,
                                evaluate=evaluate,
                                dry_run=True,
                            )
                        except PaymentRuleError as exc:
                            # A sample before the next due point, or at hard_end,
                            # is not a failure of the rule itself.
                            if exc.reason in ("not_due", "rule_closed"):
                                continue
                            raise
                        ran_any = True
                        if not result.is_noop:
                            paid_any = True

    if ran_any and not paid_any:
        return "rule_never_pays"
    return None


def _optional_key(value: Any, name: str) -> str:
    if value in ("", None):
        return ""
    return _require_key(value, name)


def _executor_data(values: Sequence[int]) -> Tuple[int, ...]:
    if values is None:
        return (0,) * 8
    data = tuple(values)
    if len(data) > 8:
        raise PaymentRuleError("config_invalid", "executor data has eight words")
    padded = list(data) + [0] * (8 - len(data))
    out: List[int] = []
    for index, value in enumerate(padded):
        out.append(_require_int(value, f"executor_data[{index}]"))
    return tuple(out)


def _party_for_slot(config: PaymentConfig, slot: int,
                    open_keys: Mapping[int, str]) -> str:
    party = config.parties[slot]
    if party:
        return party
    key = open_keys.get(slot, "")
    if not key:
        raise PaymentRuleError("party_missing", f"open slot {slot} has no key")
    return key


def _key_text(key: str) -> str:
    return "0" if not key else "#x" + key


def _build_inputs(*, rule: PaymentRule, trigger: int, amount: int,
                  sender_key: str, executor_key: str,
                  open_keys: Mapping[int, str], executor_data: Sequence[int],
                  calendar_facts: Sequence[int], now: int, height: int,
                  free_balance: int, released: int, locked: int,
                  next_release: int) -> Dict[str, str]:
    config = rule.config
    values: Dict[str, str] = {
        "i1": str(amount),
        "i2": str(free_balance),
        "i3": str(released),
        "i4": str(locked),
        "i5": str(now),
        "i6": str(height),
        "i7": str(trigger),
        "i8": str(rule.period_index),
        "i9": str(rule.paid_this_period),
        "i10": str(rule.paid_total),
        "i11": str(rule.occurrences),
        "i12": _key_text(sender_key if trigger == 2 else
                         executor_key if trigger == 3 else ""),
        "i13": str(calendar_facts[0]),
        "i14": str(calendar_facts[1]),
        "i15": str(calendar_facts[2]),
        "i16": str(calendar_facts[3]),
        "i17": str(next_release),
        "i18": str(rule.installed_at),
        "i19": str(rule.memory[0]),
        "i20": str(rule.memory[1]),
        "i21": str(rule.memory[2]),
        "i22": str(rule.memory[3]),
    }
    for slot in range(MAX_PARTIES):
        values[f"i{30 + slot}"] = _key_text(
            config.parties[slot] or open_keys.get(slot, "")
        )
    for index, value in enumerate(executor_data):
        values[f"i{40 + index}"] = str(value)
    return values


def _rule_payload(rule: PaymentRule) -> Dict[str, Any]:
    config = rule.config
    return {
        "owner": config.owner,
        "config": {
            "owner": config.owner,
            "parties": list(config.parties),
            "open_slots": config.open_slots,
            "triggers": config.triggers,
            "period_kind": config.period_kind,
            "period_seconds": config.period_seconds,
            "first_due_at": config.first_due_at,
            "hard_end": config.hard_end,
            "refund_slot": config.refund_slot,
            "max_per_run": config.max_per_run,
            "max_total": config.max_total,
            "max_occurrences": config.max_occurrences,
            "max_fee_per_run": config.max_fee_per_run,
            "o5_exempt": config.o5_exempt,
        },
        "version": rule.version,
        "rule_hash": rule.rule_hash,
        "next_due": rule.next_due,
        "period_index": rule.period_index,
        "paid_this_period": rule.paid_this_period,
        "paid_total": rule.paid_total,
        "occurrences": rule.occurrences,
        "memory": list(rule.memory),
        "holds": [
            {
                "amount": lot.amount,
                "release_at": lot.release_at,
                "created_at": lot.created_at,
                "created_height": lot.created_height,
            }
            for lot in rule.holds
        ],
        "closed": rule.closed,
        "installed_at": rule.installed_at,
        "updated_at": rule.updated_at,
    }


def _rule_from_payload(raw: Mapping[str, Any]) -> PaymentRule:
    """The inverse of snapshot_payload. Used only for canonical state load.

    Every field is checked. A bad row raises instead of being skipped, so a
    restart cannot quietly change the state root.
    """
    try:
        raw_config = raw["config"]
        config = PaymentConfig(
            owner=str(raw_config["owner"]),
            parties=tuple(str(part) for part in raw_config["parties"]),
            open_slots=int(raw_config["open_slots"]),
            triggers=int(raw_config["triggers"]),
            period_kind=str(raw_config["period_kind"]),
            period_seconds=int(raw_config.get("period_seconds", 0) or 0),
            first_due_at=int(raw_config["first_due_at"]),
            hard_end=int(raw_config["hard_end"]),
            refund_slot=int(raw_config["refund_slot"]),
            max_per_run=int(raw_config["max_per_run"]),
            max_total=int(raw_config["max_total"]),
            max_occurrences=int(raw_config["max_occurrences"]),
            max_fee_per_run=int(raw_config["max_fee_per_run"]),
            o5_exempt=int(raw_config.get("o5_exempt", 0) or 0),
        )
        installed_at = _require_int(raw["installed_at"], "installed_at")
        config = _normalize_config(config, now=installed_at, installed_at=installed_at)
        clause = str(raw.get("clause", ""))
        _validate_clause(clause, config)
        rule_hash = str(raw["rule_hash"])
        if _clause_hash(clause) != rule_hash:
            raise PaymentRuleError(
                "state_invalid", "the stored clause hash does not match the clause"
            )
        memory = tuple(
            _require_int(value, "memory", maximum=MAX_AMOUNT)
            for value in raw["memory"]
        )
        if len(memory) != MAX_MEMORY:
            raise PaymentRuleError("state_invalid", "memory must have four slots")
        holds = []
        for lot in raw.get("holds", []):
            holds.append(HoldLot(
                amount=_require_int(lot["amount"], "hold amount", minimum=1),
                release_at=_require_int(lot["release_at"], "hold release_at"),
                created_at=_require_int(lot["created_at"], "hold created_at"),
                created_height=_require_int(lot["created_height"], "hold created_height"),
            ))
        if len(holds) > MAX_HOLDS:
            raise PaymentRuleError("state_invalid", "too many stored holds")
        return PaymentRule(
            config=config,
            version=_require_int(raw["version"], "version", minimum=1),
            clause=clause,
            rule_hash=rule_hash,
            next_due=_require_int(raw["next_due"], "next_due"),
            period_index=_require_int(raw["period_index"], "period_index"),
            paid_this_period=_require_int(raw["paid_this_period"], "paid_this_period"),
            paid_total=_require_int(raw["paid_total"], "paid_total"),
            occurrences=_require_int(raw["occurrences"], "occurrences",
                                     maximum=MAX_OCCURRENCES),
            memory=memory,
            holds=holds,
            closed=bool(raw.get("closed", False)),
            installed_at=installed_at,
            updated_at=_require_int(raw.get("updated_at", installed_at), "updated_at"),
        )
    except PaymentRuleError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise PaymentRuleError("state_invalid", f"bad stored payment rule: {exc}") from exc
