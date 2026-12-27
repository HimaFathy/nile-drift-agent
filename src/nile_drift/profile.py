"""Profile a CSV the way an operator would: names, types, ranges, nulls, samples."""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ColumnProfile:
    name: str
    raw_name: str
    null_rate: float
    samples: list[str]
    inferred_dtype: str
    min_value: float | None = None
    max_value: float | None = None
    unique_ratio: float = 0.0
    date_format: str | None = None
    median: float | None = None
    coded_nulls: int = 0


@dataclass
class FileProfile:
    columns: list[ColumnProfile]
    rows: int
    header_duplicated: bool = False
    encoding_used: str = "utf-8"
    bom: bool = False
    delimiter: str = ","
    duplicate_rows: int = 0
    notes: list[str] = field(default_factory=list)

    def by_name(self) -> dict[str, ColumnProfile]:
        return {c.name: c for c in self.columns}


NULL_TOKENS = {"", "na", "n/a", "null", "none", "nan", "-", "?"}
INT_RE = re.compile(r"^-?\d+$")
FLOAT_RE = re.compile(r"^-?\d+[.,]\d+$")
DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})$")


def _infer(values: list[str]) -> str:
    present = [v.strip() for v in values if v.strip().lower() not in NULL_TOKENS]
    if not present:
        return "empty"
    if all(INT_RE.match(v) for v in present):
        return "int"
    if all(INT_RE.match(v) or FLOAT_RE.match(v) for v in present):
        return "float"
    if all(DATE_RE.match(v) for v in present):
        return "date"
    return "text"


def _median(values: list[str]) -> float | None:
    nums = []
    for v in values:
        try:
            nums.append(float(v.replace(",", "").strip()))
        except (ValueError, AttributeError):
            continue
    if not nums:
        return None
    nums.sort()
    mid = len(nums) // 2
    return nums[mid] if len(nums) % 2 else (nums[mid - 1] + nums[mid]) / 2


def _delimiter(text: str) -> str:
    first = text.splitlines()[0] if text.splitlines() else ""
    counts = {d: first.count(d) for d in (",", ";", "\t", "|")}
    best = max(counts, key=counts.get)
    return best if counts[best] else ","


def _date_format(values: list[str]) -> str | None:
    present = [v.strip() for v in values if v.strip().lower() not in NULL_TOKENS]
    if not present:
        return None
    if all(re.match(r"^\d{4}-\d{2}-\d{2}$", v) for v in present):
        return "iso"
    if all(re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", v) for v in present):
        return "iso_datetime"
    if all(re.match(r"^\d{2}/\d{2}/\d{4}$", v) for v in present):
        return "dmy"
    return None


def _clean_header(name: str) -> str:
    name = name.replace("\ufeff", "")
    name = re.sub(r"\([^)]*\)", "", name)          # "Amount (Cents)" -> "Amount"
    return re.sub(r"[^a-z0-9_]+", "_", name.strip().lower()).strip("_")


def profile_csv(path: str | Path) -> FileProfile:
    raw = Path(path).read_bytes()
    encoding = "utf-8"
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        encoding = "latin-1"
        text = raw.decode("latin-1")
    bom = text.startswith("\ufeff")
    text = text.lstrip("\ufeff")
    delimiter = _delimiter(text)
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    if not rows:
        return FileProfile(columns=[], rows=0, encoding_used=encoding)
    header, body = rows[0], rows[1:]
    duplicated = bool(body) and [_clean_header(h) for h in body[0]] == [_clean_header(h) for h in header]
    if duplicated:
        body = body[1:]
    width = len(header)
    body = [r for r in body if len(r) == width]
    columns = []
    for i, name in enumerate(header):
        values = [r[i] for r in body]
        nulls = sum(1 for v in values if v.strip().lower() in NULL_TOKENS)
        numeric = []
        for v in values:
            v = v.strip().replace(",", "")
            try:
                numeric.append(float(v))
            except ValueError:
                pass
        columns.append(ColumnProfile(
            name=_clean_header(name),
            raw_name=name,
            null_rate=nulls / len(values) if values else 1.0,
            samples=values[:5],
            inferred_dtype=_infer(values),
            min_value=min(numeric) if numeric else None,
            max_value=max(numeric) if numeric else None,
            unique_ratio=len(set(values)) / len(values) if values else 0.0,
            date_format=_date_format(values),
            median=_median(values),
            coded_nulls=sum(1 for v in values if v.strip() and v.strip().lower() in NULL_TOKENS),
        ))
    return FileProfile(columns=columns, rows=len(body), header_duplicated=duplicated,
                       encoding_used=encoding, bom=bom, delimiter=delimiter,
                       duplicate_rows=len(body) - len({tuple(r) for r in body}),
                       notes=[f"{len(header)} columns"])
