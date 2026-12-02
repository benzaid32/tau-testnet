"""Canonical unit helpers shared by the rule view and the origin table.

A rule transaction may carry a conjunction. The engine stores the conjunction
as one journal entry, while the running spec exposes its top level conjuncts as
separate units. These helpers give both sides one normal form, so an origin row
written at apply time can be matched to the unit a later read sees.

Nothing here evaluates a rule. It only normalizes text and names output streams.
"""
from __future__ import annotations

import hashlib
import re

_OUTPUT_STREAM = re.compile(r"(?<![A-Za-z0-9_])o(\d+)(?!\d)")


def always_body(text: str) -> str:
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


def split_and(text: str) -> list[str]:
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


def normalize_unit(text: str) -> str:
    """Collapse whitespace so two spellings of one unit compare equal."""
    return " ".join((text or "").split())


def unit_key(text: str) -> tuple[str, ...]:
    """The sorted top level conjuncts of a rule text, normalized."""
    return tuple(sorted(normalize_unit(part) for part in split_and(always_body(text))))


def unit_sha256(text: str) -> str:
    return hashlib.sha256(normalize_unit(text).encode("utf-8")).hexdigest()


def stream_names(text: str) -> list[str]:
    """Output stream names the text mentions, as ``oN``, sorted numerically."""
    found = {f"o{int(match.group(1))}" for match in _OUTPUT_STREAM.finditer(text or "")}
    return sorted(found, key=lambda name: int(name[1:]))


def units_of_rule(text: str) -> list[dict]:
    """One row per top level conjunct, in text order.

    ``unit_index`` is the position in the rule text, not in the sorted key, so a
    reader can keep the author's order while matching on the normalized key.
    """
    out = []
    for index, part in enumerate(split_and(always_body(text))):
        out.append({
            "unit_index": index,
            "unit_text": part,
            "unit_key": normalize_unit(part),
            "unit_sha256": unit_sha256(part),
            "stream_names": stream_names(part),
        })
    return out
