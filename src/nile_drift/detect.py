"""Compare a file profile against the contract and list what is wrong."""
from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass

from .contract import Column, Contract
from .profile import ColumnProfile, FileProfile


@dataclass
class Signal:
    kind: str                 # missing_column | extra_column | dtype_mismatch |
                              # range_shift | null_spike | duplicate_header |
                              # encoding | pattern_break | invariant_broken
    column: str | None
    detail: str
    other: str | None = None


def name_similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def detect(contract: Contract, profile: FileProfile) -> list[Signal]:
    signals: list[Signal] = []
    if profile.header_duplicated:
        signals.append(Signal("duplicate_header", None, "first data row repeats the header"))
    if profile.bom:
        signals.append(Signal("bom", None, "file starts with a UTF-8 byte-order mark"))
    if profile.delimiter != ",":
        signals.append(Signal("delimiter", None, f"fields are separated by {profile.delimiter!r}"))
    if profile.duplicate_rows:
        signals.append(Signal("duplicate_rows", None,
                              f"{profile.duplicate_rows} rows repeat an earlier row exactly"))
    if profile.encoding_used != "utf-8":
        signals.append(Signal("encoding", None, f"decoded as {profile.encoding_used}"))

    present = profile.by_name()
    contract_by_name = contract.by_name()
    for name, column in contract_by_name.items():
        prof = present.get(name)
        if prof is None:
            signals.append(Signal("missing_column", name, "contract column absent from file"))
            continue
        if not _dtype_ok(column, prof):
            signals.append(Signal("dtype_mismatch", name,
                                  f"expected {column.dtype}, file looks like {prof.inferred_dtype}"))
        if column.dtype == "date" and prof.date_format == "dmy":
            signals.append(Signal("date_format", name, "dates are DD/MM/YYYY, contract wants ISO"))
        if column.dtype == "date" and prof.date_format == "iso_datetime":
            signals.append(Signal("datetime", name, "dates carry a time component"))
        if column.dtype == "date" and prof.inferred_dtype in ("int", "float"):
            signals.append(Signal("ambiguous_date", name, "date column holds numbers: serial date or id?"))
        # A non-empty null code ("NA", "-", "null") is drift on its own: the
        # contract says empty, and the string also breaks downstream casts.
        if column.pattern and prof.samples:
            samples = [unicodedata.normalize("NFC", s.strip()) for s in prof.samples]
            bad = [s for s in samples if not re.match(column.pattern, s)]
            if bad and not all(re.match(column.pattern, s.lower()) for s in bad):
                signals.append(Signal("pattern_break", name,
                                      f"{len(bad)}/{len(prof.samples)} samples break the contract pattern"))
            elif bad:
                signals.append(Signal("case_normalise", name, "text is upper-case, contract pattern is lower-case"))
        if prof.coded_nulls:
            signals.append(Signal("null_codes", name,
                                  f"{prof.coded_nulls} cells hold a null code instead of an empty value"))
        if prof.null_rate > column.null_rate_max:
            signals.append(Signal("null_spike", name,
                                  f"null rate {prof.null_rate:.3f} above {column.null_rate_max}"))
        if column.minimum is not None and prof.min_value is not None and prof.min_value < column.minimum:
            signals.append(Signal("range_shift", name,
                                  f"min {prof.min_value} below contract minimum {column.minimum}"))
        if column.maximum is not None and prof.max_value is not None and prof.max_value > column.maximum:
            signals.append(Signal("range_shift", name,
                                  f"max {prof.max_value} above contract maximum {column.maximum}"))
        # A unit change (cents -> dollars, km -> miles) stays inside the hard
        # range, so the only visible trace is a shifted distribution.
        if column.typical_median and prof.median:
            ratio = prof.median / column.typical_median
            if ratio < 0.8 or ratio > 1.25:
                signals.append(Signal("distribution_shift", name,
                                      f"median {prof.median:g} is {ratio:.2f}x the contract typical "
                                      f"{column.typical_median:g}"))
    for name in present:
        if name not in contract_by_name:
            signals.append(Signal("extra_column", name, "column not in contract"))
    return signals


def invariant_signals(contract: Contract, rows: list[dict]) -> list[Signal]:
    """Check cross-column invariants on parsed rows.

    Returns one signal per broken invariant, naming the two columns involved.
    """
    signals: list[Signal] = []
    for invariant in contract.invariants:
        broken = 0
        example = None
        for row in rows:
            left = _as_number(row.get(invariant.left))
            right = _as_number(row.get(invariant.right))
            if left is None or right is None:
                continue
            if not invariant.holds(left, right):
                broken += 1
                if example is None:
                    example = f"{invariant.left}={left:g} {invariant.op} {invariant.right}={right:g}"
        if broken:
            signals.append(Signal("invariant_broken", invariant.left,
                                  f"{invariant.name}: {broken} rows break it (e.g. {example})",
                                  other=invariant.right))
    return signals


def _as_number(value) -> float | None:
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _dtype_ok(column: Column, prof: ColumnProfile) -> bool:
    if column.dtype == "int":
        return prof.inferred_dtype in ("int",)
    if column.dtype == "float":
        return prof.inferred_dtype in ("float", "int")
    if column.dtype == "date":
        return prof.inferred_dtype == "date"
    return prof.inferred_dtype in ("text", "date", "int", "float")
