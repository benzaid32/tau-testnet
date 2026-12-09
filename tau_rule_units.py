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
_PLAIN_ASSIGNMENT = re.compile(
    r"o\d+\s*\[\s*t\s*\]\s*:\s*bv\s*\[\s*\d+\s*\]\s*=\s*"
    r"\{\s*[^}]+\s*\}\s*:\s*bv\s*\[\s*\d+\s*\]"
)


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


def _strip_period(text: str) -> str:
    text = (text or "").strip()
    if text.endswith("."):
        text = text[:-1].rstrip()
    return text


def pure_always_body(text: str) -> str | None:
    """The body when ``text`` is exactly one ``always (...)`` wrapper.

    Returns None when the text is an alternative such as
    ``always (A) || always (B)``; that text is one unit, not a wrapper whose
    body can be split.
    """
    text = _strip_period(text)
    if not text.lower().startswith("always"):
        return None
    start = text.find("(")
    if start < 0:
        return None
    depth = 0
    for index in range(start, len(text)):
        char = text[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                if text[index + 1:].strip():
                    return None
                return text[start + 1:index].strip()
    return None


def running_parts(text: str) -> list[str]:
    """Top level units of the text a node runs.

    The engine can print ``always (baseline) && (always (A) || always (B))``.
    A pure ``always`` part is unwrapped and its top level conjuncts are units;
    an alternative stays one unit because the engine chooses between branches.
    """
    out: list[str] = []
    for part in split_and(_strip_period(text)):
        body = pure_always_body(part)
        if body is not None:
            out.extend(split_and(body))
        else:
            out.append(part)
    return [part for part in out if part]


def assignment_fragments(text: str) -> list[str]:
    """Normalized plain output assignments in ``text``.

    These are the fragments a guarded rewrite can keep verbatim inside an
    alternative. Only a plain ``oN = { value }`` is matched; the view does not
    try to compare expressions.
    """
    normalized = normalize_unit(text)
    out = []
    for match in _PLAIN_ASSIGNMENT.finditer(normalized):
        fragment = normalize_unit(match.group(0))
        if fragment not in out:
            out.append(fragment)
    return out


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
    return tuple(sorted(normalize_unit(part) for part in running_parts(text)))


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
    for index, part in enumerate(running_parts(text)):
        out.append({
            "unit_index": index,
            "unit_text": part,
            "unit_key": normalize_unit(part),
            "unit_sha256": unit_sha256(part),
            "stream_names": stream_names(part),
        })
    return out
