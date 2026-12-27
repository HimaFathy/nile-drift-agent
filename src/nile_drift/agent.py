"""The repair loop: detect, diagnose, act, verify, then commit or refuse.

The rule that makes this safe: nothing is written unless verification passes,
and anything the agent is not confident about is escalated instead of guessed.
A pipeline that stops is an inconvenience; a pipeline that silently repairs the
wrong column is a data incident.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from .contract import Contract
from .detect import detect, invariant_signals
from .diagnose import Diagnosis, diagnose, diagnose_invariants
from .profile import NULL_TOKENS, _clean_header, profile_csv


@dataclass
class Result:
    status: str                      # repaired | escalated | rolled_back
    actions: list[Diagnosis] = field(default_factory=list)
    rows: list[dict] | None = None
    verification: dict = field(default_factory=dict)
    reason: str = ""


class RepairAgent:
    def __init__(self, contract: Contract, confidence_floor: float = 0.6):
        self.contract = contract
        self.confidence_floor = confidence_floor

    # ------------------------------------------------------------------ public
    def run(self, path: str | Path) -> Result:
        profile = profile_csv(path)
        signals = detect(self.contract, profile)
        if not signals:
            rows, dropped = self._apply(path, [])
            if dropped:
                return Result("escalated", [],
                              reason=f"{dropped} row(s) did not fit the header; dropping them would lose data")
            return self._finish(rows, [], clean=True)

        diagnoses = diagnose(self.contract, profile, signals)
        blocked = [d for d in diagnoses if d.action == "escalate" or d.confidence < self.confidence_floor]
        if blocked:
            return Result("escalated", diagnoses,
                          reason="; ".join(d.reason for d in blocked) or "low confidence")
        try:
            rows, dropped = self._apply(path, diagnoses)
        except Exception as exc:                      # a repair that throws is not a repair
            return Result("rolled_back", diagnoses, reason=f"repair raised {type(exc).__name__}: {exc}")
        if dropped:
            return Result("escalated", diagnoses,
                          reason=f"{dropped} row(s) did not fit the header; dropping them would lose data")
        if not rows:
            return Result("escalated", diagnoses, reason="file has no data rows")

        return self._finish(rows, diagnoses)

    def _finish(self, rows: list[dict], diagnoses, clean: bool = False) -> Result:
        """Cross-column invariants, then verification. Shared by both paths."""
        if self.contract.invariants and invariant_signals(self.contract, rows):
            pair_diagnoses = diagnose_invariants(self.contract, rows)
            diagnoses = diagnoses + pair_diagnoses
            if any(d.action == "escalate" for d in pair_diagnoses):
                return Result("escalated", diagnoses,
                              reason="; ".join(d.reason for d in pair_diagnoses if d.action == "escalate"))
            for diagnosis in pair_diagnoses:
                if diagnosis.action == "swap":
                    for row in rows:
                        row[diagnosis.column], row[diagnosis.source] = (
                            row.get(diagnosis.source, ""), row.get(diagnosis.column, ""))
        return self._verify(rows, diagnoses, clean=clean)

    # ------------------------------------------------------------------ repair
    def _read(self, path) -> list[dict]:
        return self._apply(path, [])[0]

    def _apply(self, path, diagnoses: list[Diagnosis]) -> tuple[list[dict], int]:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
        if any(d.action == "redecode" for d in diagnoses):
            text = Path(path).read_bytes().decode("latin-1")
        text = text.lstrip("\ufeff")
        delimiter = "," if any(d.action == "sniff_delimiter" for d in diagnoses) else ","
        if any(d.action == "sniff_delimiter" for d in diagnoses):
            from .profile import _delimiter
            delimiter = _delimiter(text)
        reader = list(csv.reader(io.StringIO(text), delimiter=delimiter))
        header, body = reader[0], reader[1:]
        if any(d.action == "drop_duplicate_header" for d in diagnoses) and body:
            body = body[1:]
        header = [_clean_header(h) for h in header]
        rename = {d.source: d.column for d in diagnoses if d.action == "rename"}
        drop = {d.source for d in diagnoses if d.action == "drop_extra"}
        scale = {d.column: d.parameter for d in diagnoses if d.action == "unit_scale"}
        swaps = [(d.column, d.source) for d in diagnoses if d.action == "swap"]
        casts = {d.column for d in diagnoses if d.action == "cast"}
        dates = {d.column for d in diagnoses if d.action == "date_reformat"}
        normalise = {d.column for d in diagnoses if d.action == "null_normalise"}
        lowered = {d.column for d in diagnoses if d.action == "lower_text"}

        out, dropped = [], 0
        for raw in body:
            if not any(cell.strip() for cell in raw):
                continue
            if len(raw) != len(header):
                dropped += 1
                continue
            row = {}
            for name, value in zip(header, raw):
                key = rename.get(name, name)
                if name in drop and key not in self.contract.by_name():
                    continue
                row[key] = value
            row = {k: unicodedata.normalize("NFC", v).strip() for k, v in row.items()}
            for column in lowered:
                if column in row:
                    row[column] = row[column].lower()
            for column in normalise:
                if column in row and row[column].strip().lower() in NULL_TOKENS:
                    row[column] = ""
            for column, factor in scale.items():
                if column in row and row[column].strip():
                    row[column] = _number(_numeric(row[column]) * factor)
            for left, right in swaps:
                if left in row and right in row:
                    row[left], row[right] = row[right], row[left]
            for column in casts:
                if column in row and row[column].strip():
                    row[column] = _cast(row[column], self.contract.by_name()[column].dtype)
            for column in dates:
                if column in row and row[column].strip():
                    row[column] = _reformat_date(row[column].strip())
            out.append(row)
        return out, dropped

    # ------------------------------------------------------------ verification
    def _verify(self, rows: list[dict], diagnoses, clean: bool = False) -> Result:
        checks = {}
        expected = self.contract.by_name()
        checks["row_count"] = len(rows) >= self.contract.rows_min
        missing = [name for name in expected if not any(name in row for row in rows[:1])]
        checks["columns_present"] = not missing
        bad_types, bad_ranges, bad_nulls = [], [], []
        for name, column in expected.items():
            values = [row.get(name, "") for row in rows]
            typed, ok = _coerce(values, column.dtype)
            if not ok:
                bad_types.append(name)
                continue
            if column.minimum is not None and min(typed) < column.minimum:
                bad_ranges.append(name)
            if column.maximum is not None and max(typed) > column.maximum:
                bad_ranges.append(name)
            nulls = sum(1 for v in values if str(v).strip().lower() in NULL_TOKENS)
            if rows and nulls / len(rows) > column.null_rate_max:
                bad_nulls.append(name)
        checks["types"] = not bad_types
        checks["ranges"] = not bad_ranges
        checks["null_rates"] = not bad_nulls
        bad_invariants = []
        for invariant in self.contract.invariants:
            for row in rows:
                left = _numeric_or_none(row.get(invariant.left))
                right = _numeric_or_none(row.get(invariant.right))
                if left is None or right is None:
                    continue
                if not invariant.holds(left, right):
                    bad_invariants.append(invariant.name)
                    break
        checks["invariants"] = not bad_invariants
        verification = {"checks": checks, "bad_types": bad_types,
                        "bad_ranges": bad_ranges, "bad_nulls": bad_nulls,
                        "bad_invariants": bad_invariants}
        if all(checks.values()):
            return Result("repaired", diagnoses, rows, verification)
        return Result("rolled_back", diagnoses, None, verification,
                      reason="verification failed: " + ", ".join(k for k, v in checks.items() if not v))


def _numeric(value: str) -> float:
    """Parse a number that may carry a currency prefix, commas or spaces."""
    cleaned = re.sub(r"[^\d.\-]", "", value.replace(",", ""))
    return float(cleaned)


def _numeric_or_none(value) -> float | None:
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.2f}"


def _cast(value: str, dtype: str) -> str:
    text = value.strip().replace(",", "")
    if dtype in ("int", "float"):
        try:
            return _number(_numeric(text)) if dtype == "int" else _number(_numeric(text))
        except ValueError:
            return value
    if dtype == "int":
        try:
            return str(int(round(float(text))))
        except ValueError:
            return value
    if dtype == "float":
        try:
            return _number(float(text))
        except ValueError:
            return value
    return value


def _reformat_date(value: str) -> str:
    """DD/MM/YYYY -> YYYY-MM-DD, or ISO datetime -> ISO date."""
    if len(value) > 10 and value[4] == "-" and (value[10] in "T "):
        return value[:10]
    parts = value.split("/")
    if len(parts) == 3:
        day, month, year = parts
        return f"{year}-{month}-{day}"
    return value


def _coerce(values: list[str], dtype: str):
    typed = []
    for value in values:
        text = str(value).strip().replace(",", "")
        if text.lower() in NULL_TOKENS:
            continue
        try:
            if dtype in ("int", "float"):
                typed.append(float(text))
            else:
                typed.append(text)
        except ValueError:
            return [], False
    if not typed and values:
        return [], False
    return typed, True
