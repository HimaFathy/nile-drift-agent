"""Turn signals into a diagnosis: what happened, and how sure we are.

Every diagnosis carries the evidence that produced it and a confidence. The
agent refuses to act below a threshold, which is the only thing that keeps a
confident wrong repair out of the warehouse.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .contract import Column, Contract
from .detect import Signal, name_similarity
from .profile import FileProfile

# Factors the agent is allowed to apply without asking a human. Anything else
# (a 1.6x miles shift, a 2.5x scale change) is reported, never guessed: a wrong
# factor is silent corruption, an escalation is a phone call.
KNOWN_FACTORS = (0.001, 0.01, 100.0, 1000.0)


@dataclass
class Diagnosis:
    action: str                       # rename | cast | unit_scale | null_normalise |
                                      # date_reformat | drop_extra | drop_duplicate_header |
                                      # redecode | escalate
    column: str | None
    source: str | None = None         # the file column the action applies to
    parameter: float | None = None
    confidence: float = 0.0
    evidence: list[str] = field(default_factory=list)
    reason: str = ""


def diagnose(contract: Contract, profile: FileProfile, signals: list[Signal],
             rows: list[dict] | None = None) -> list[Diagnosis]:
    out: list[Diagnosis] = []
    present = profile.by_name()
    missing = [s.column for s in signals if s.kind == "missing_column"]
    extras = [s.column for s in signals if s.kind == "extra_column"]
    renamed: set[str] = set()

    # A missing column plus an extra one is usually the same column renamed.
    for target in missing:
        column = contract.by_name()[target]
        best, best_score, best_why = None, 0.0, []
        for candidate in extras:
            score, why = _match_score(column, target, present[candidate])
            if score > best_score:
                best, best_score, best_why = candidate, score, why
        if best is not None and best_score >= 0.55:
            renamed.add(best)
            out.append(Diagnosis("rename", target, best, confidence=round(min(best_score, 0.99), 2),
                                 evidence=best_why,
                                 reason=f"{best!r} holds the values the contract expects in {target!r}"))
            factor = _scale_factor(column, present[best])
            if factor is not None:
                out.append(Diagnosis("unit_scale", target, best, parameter=factor, confidence=0.8,
                                     evidence=[f"median {present[best].median:g} vs contract typical "
                                               f"{column.typical_median:g}"],
                                     reason=f"values under {best!r} are in major units; scaling by {factor:g}"))
        else:
            out.append(Diagnosis("escalate", target, None, confidence=1.0,
                                 evidence=[f"no candidate above 0.55 for {target!r}"],
                                 reason="missing column with no plausible replacement"))

    for signal in signals:
        if signal.kind == "extra_column":
            if signal.column in renamed:
                continue
            out.append(Diagnosis("drop_extra", signal.column, signal.column, confidence=0.9,
                                 evidence=["column not in contract and not matched to a missing one"],
                                 reason="unknown column is dropped, not guessed into the table"))
        elif signal.kind == "duplicate_header":
            out.append(Diagnosis("drop_duplicate_header", None, None, confidence=0.99,
                                 evidence=[signal.detail], reason="header repeated as a data row"))
        elif signal.kind == "encoding":
            out.append(Diagnosis("redecode", None, None, confidence=0.95,
                                 evidence=[signal.detail], reason="file is not UTF-8"))
        elif signal.kind == "dtype_mismatch":
            column = contract.by_name()[signal.column]
            prof = present[signal.column]
            if column.dtype == "float" and prof.inferred_dtype == "int":
                out.append(Diagnosis("cast", signal.column, signal.column, confidence=0.95,
                                     evidence=[signal.detail], reason="integers are valid floats"))
            elif column.dtype == "int" and prof.inferred_dtype == "float":
                out.append(Diagnosis("cast", signal.column, signal.column, confidence=0.8,
                                     evidence=[signal.detail], reason="values carry a decimal point"))
            else:
                out.append(Diagnosis("cast", signal.column, signal.column, confidence=0.7,
                                     evidence=[signal.detail], reason="text needs casting to the contract type"))
        elif signal.kind == "date_format":
            out.append(Diagnosis("date_reformat", signal.column, signal.column, confidence=0.95,
                                 evidence=[signal.detail], reason="day-first dates need reordering"))
        elif signal.kind == "distribution_shift":
            column = contract.by_name()[signal.column]
            factor = _scale_factor(column, present[signal.column])
            if factor is not None:
                out.append(Diagnosis("unit_scale", signal.column, signal.column, parameter=factor,
                                     confidence=0.85, evidence=[signal.detail],
                                     reason=f"values are in major units; scaling by {factor:g}"))
            else:
                out.append(Diagnosis("escalate", signal.column, None, confidence=0.9,
                                     evidence=[signal.detail],
                                     reason="median off the contract's typical value and no known unit factor applies"))
        elif signal.kind == "duplicate_rows":
            out.append(Diagnosis("escalate", None, None, confidence=0.95,
                                 evidence=[signal.detail],
                                 reason="duplicate rows: keeping or dropping one copy is a business decision"))
        elif signal.kind == "bom":
            out.append(Diagnosis("strip_bom", None, None, confidence=0.99,
                                 evidence=[signal.detail], reason="byte-order mark leaks into the first header"))
        elif signal.kind == "delimiter":
            out.append(Diagnosis("sniff_delimiter", None, None, confidence=0.95,
                                 evidence=[signal.detail], reason="delimiter is not a comma"))
        elif signal.kind == "case_normalise":
            out.append(Diagnosis("lower_text", signal.column, signal.column, confidence=0.9,
                                 evidence=[signal.detail], reason="values are upper-case"))
        elif signal.kind in ("pattern_break", "ambiguous_date"):
            out.append(Diagnosis("escalate", signal.column, None, confidence=0.95,
                                 evidence=[signal.detail],
                                 reason="values break the contract and no rule explains them"))
        elif signal.kind == "datetime":
            out.append(Diagnosis("date_reformat", signal.column, signal.column, confidence=0.9,
                                 evidence=[signal.detail], reason="time component is dropped, date kept"))
        elif signal.kind == "null_codes":
            out.append(Diagnosis("null_normalise", signal.column, signal.column, confidence=0.9,
                                 evidence=[signal.detail], reason="null-coded strings instead of empty values"))
        elif signal.kind == "null_spike":
            out.append(Diagnosis("null_normalise", signal.column, signal.column, confidence=0.85,
                                 evidence=[signal.detail], reason="null-coded strings instead of empty values"))
        elif signal.kind == "range_shift":
            out.append(Diagnosis("escalate", signal.column, signal.column, confidence=1.0,
                                 evidence=[signal.detail],
                                 reason="values outside the contract range with no known unit factor"))

    # A column whose distribution moved is not also a plain type fix; the unit
    # diagnosis is the more specific reading of the same evidence.
    shifted = {s.column for s in signals if s.kind == "distribution_shift"}
    out = [d for d in out if not (d.action == "cast" and d.column in shifted)]
    return out


def diagnose_invariants(contract: Contract, rows: list[dict]) -> list[Diagnosis]:
    """Second pass: only after the column-level repairs, ask what the pairs mean.

    Invariants are checked on repaired rows because a unit fix changes the
    values an invariant compares; checking before it would blame the invariant
    for a scaling problem.
    """
    from .detect import invariant_signals

    out: list[Diagnosis] = []
    for signal in invariant_signals(contract, rows):
        other = signal.other
        if other and _swap_fixes(contract, rows, signal.column, other):
            out.append(Diagnosis("swap", signal.column, other, confidence=0.9,
                                 evidence=[signal.detail,
                                           "swapping the two columns satisfies every invariant"],
                                 reason=f"{signal.column!r} and {other!r} hold each other's values"))
        else:
            out.append(Diagnosis("escalate", signal.column, other, confidence=0.95,
                                 evidence=[signal.detail],
                                 reason="an invariant is broken and no column swap explains it"))
    return out


def _swap_fixes(contract: Contract, rows: list[dict], a: str, b: str) -> bool:
    """Would swapping the two columns satisfy every invariant on every row?"""
    from .detect import _as_number

    if not contract.invariants:
        return False
    columns = contract.by_name()
    if a not in columns or b not in columns or columns[a].dtype != columns[b].dtype:
        return False
    for invariant in contract.invariants:
        for row in rows:
            values = dict(row)
            values[a], values[b] = row.get(b), row.get(a)
            left = _as_number(values.get(invariant.left))
            right = _as_number(values.get(invariant.right))
            if left is None or right is None:
                continue
            if not invariant.holds(left, right):
                return False
    # A swap that fixes the invariants but puts values outside a column's range
    # is not a repair, it is a different way of being wrong.
    for name in (a, b):
        column = columns[name]
        for row in rows:
            value = _as_number(row.get(b if name == a else a))
            if value is None:
                continue
            if column.minimum is not None and value < column.minimum:
                return False
            if column.maximum is not None and value > column.maximum:
                return False
    return True


def _scale_factor(column: Column, prof) -> float | None:
    """The factor to multiply by, but only when it is one we recognise."""
    if not column.typical_median or not prof.median:
        return None
    ratio = prof.median / column.typical_median
    inverse = 1.0 / ratio if ratio else None
    for factor in KNOWN_FACTORS:
        if abs(inverse - factor) <= factor * 0.1:
            return factor
    return None


def _match_score(column: Column, target: str, prof) -> tuple[float, list[str]]:
    """How plausible is it that this file column is the missing contract column."""
    why = []
    score = 0.0
    similarity = name_similarity(target, prof.name)
    score += 0.45 * similarity
    if similarity > 0.6:
        why.append(f"name similarity {similarity:.2f}")
    shared = {t for t in target.split("_") if len(t) > 3} & {t for t in prof.name.split("_") if len(t) > 3}
    if shared:
        score += 0.4
        why.append(f"shared name token {sorted(shared)[0]!r}")
    if column.dtype == prof.inferred_dtype or (column.dtype == "float" and prof.inferred_dtype == "int"):
        score += 0.25
        why.append("type matches")
    if column.pattern and prof.samples:
        hits = sum(1 for s in prof.samples if re.match(column.pattern, s))
        if hits:
            score += 0.2 * (hits / len(prof.samples))
            why.append(f"{hits}/{len(prof.samples)} samples match the pattern")
    return score, why
