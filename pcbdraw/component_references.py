"""Utilities for working with KiCad component references and filters."""

import re
from typing import Callable, Iterable, List, Pattern, Sequence


_REFERENCE_RANGE = re.compile(
    r"(?P<prefix>[A-Za-z]+)(?P<start>\d+)-(?P=prefix)(?P<end>\d+)"
)


def split_regex_list(value: str) -> List[str]:
    """Split a comma-separated list of regex patterns.

    Commas inside character classes (``[...]``) or quantifiers (``{m,n}``)
    and escaped commas are preserved as part of the pattern.
    """
    patterns: List[str] = []
    current: List[str] = []
    in_char_class = False
    brace_depth = 0
    escaped = False

    for ch in value:
        if escaped:
            current.append(ch)
            escaped = False
            continue
        if ch == "\\":
            current.append(ch)
            escaped = True
            continue
        if in_char_class:
            current.append(ch)
            if ch == "]":
                in_char_class = False
            continue
        if ch == "[":
            in_char_class = True
            current.append(ch)
        elif ch == "{":
            brace_depth += 1
            current.append(ch)
        elif ch == "}":
            brace_depth = max(0, brace_depth - 1)
            current.append(ch)
        elif ch == "," and brace_depth == 0:
            token = "".join(current).strip()
            if token:
                patterns.append(token)
            current = []
        else:
            current.append(ch)

    token = "".join(current).strip()
    if token:
        patterns.append(token)
    return patterns


def compile_component_patterns(patterns: Iterable[str]) -> List[Pattern[str]]:
    """Compile regular expressions for matching components."""
    return [re.compile(pattern) for pattern in patterns]


def build_component_matcher(
    patterns: Sequence[Pattern[str]],
) -> Callable[[str, str, str], bool]:
    """Return a predicate matching ``(ref, library, footprint)`` against *patterns*."""
    compiled = tuple(patterns)

    def matches(ref: str, lib: str, footprint: str) -> bool:
        full_name = f"{lib}:{footprint}" if lib else footprint
        targets = (ref, lib, footprint, full_name)
        return any(
            pattern.search(target) is not None
            for pattern in compiled
            for target in targets
        )

    return matches


def expand_reference_ranges(references: Iterable[str]) -> List[str]:
    """Expand ranges such as ``R1-R3`` while preserving input order.

    Tokens that are not unambiguous, ascending ranges with a shared prefix
    are returned unchanged so existing reference names keep their meaning.
    Numeric padding is preserved when both ends use the same width.
    """
    expanded: List[str] = []
    for reference in references:
        match = _REFERENCE_RANGE.fullmatch(reference)
        if match is None:
            expanded.append(reference)
            continue

        start_text = match.group("start")
        end_text = match.group("end")
        start = int(start_text)
        end = int(end_text)
        if start > end:
            expanded.append(reference)
            continue

        prefix = match.group("prefix")
        width = len(start_text) if len(start_text) == len(end_text) else 0
        expanded.extend(
            f"{prefix}{number:0{width}d}" if width else f"{prefix}{number}"
            for number in range(start, end + 1)
        )
    return expanded
