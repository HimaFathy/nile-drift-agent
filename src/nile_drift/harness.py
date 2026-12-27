"""A scenario harness: inject known drift, then score what the agent did.

The metric that matters is not how often the agent repairs something. It is how
often it reports success while the repaired table is wrong, because that is the
failure nobody notices until it reaches a report.
"""
from __future__ import annotations

import csv
import io
import platform
import random
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from dataclasses import dataclass
from datetime import date, timedelta

from .agent import RepairAgent
from .contract import ORDERS, Contract
from .detect import detect
from .profile import profile_csv

HEADER = ["order_id", "customer", "amount_cents", "distance_km", "created_at", "status",
          "coupon", "discount_cents"]
CUSTOMERS = ["Mona Salem", "Omar Fathy", "Nada Adel", "Youssef Kamal", "Salma Nabil", "Karim Fouad"]
STATUSES = ["new", "paid", "shipped", "cancelled"]


@dataclass
class Scenario:
    name: str
    csv_text: str
    truth: list[dict]
    expected: str          # "repair" or "escalate"
    drift_class: str


def base_rows(n: int = 60, seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    rows = []
    for i in range(1, n + 1):
        rows.append({
            "order_id": str(i),
            "customer": rng.choice(CUSTOMERS),
            "amount_cents": str(rng.randrange(500, 250_000)),
            "distance_km": f"{rng.uniform(0.5, 40):.2f}",
            "created_at": (date(2026, 1, 1) + timedelta(days=rng.randrange(0, 90))).isoformat(),
            "status": rng.choice(STATUSES),
            "coupon": "SAVE10" if rng.random() < 0.4 else "",
            "discount_cents": "0" if rng.random() < 0.5 else str(rng.randrange(100, 4000)),
        })
    return rows


def to_csv(rows: list[dict], header=HEADER) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=header, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buf.getvalue()


def matches(rows, truth) -> bool:
    """A repair counts only if it reproduces the clean table exactly.

    A table that cannot even be canonicalised (wrong column in the id slot, a
    missing column) is a wrong repair, not an error in the scorer.
    """
    try:
        return canonical(rows) == canonical(truth)
    except Exception:
        return False


def canonical(rows: list[dict]) -> list[tuple]:
    out = []
    for row in sorted(rows, key=lambda r: int(float(r["order_id"]))):
        out.append((
            int(float(row["order_id"])),
            str(row["customer"]).strip(),
            int(round(float(str(row["amount_cents"]).replace(",", "")))),
            round(float(str(row["distance_km"]).replace(",", "")), 2),
            str(row["created_at"]).strip(),
            str(row["status"]).strip(),
            str(row.get("coupon", "")).strip(),
            int(round(float(str(row.get("discount_cents", 0)).replace(",", "") or 0))),
        ))
    return out


# --------------------------------------------------------------------- drifts

def _with_header(rows, header):
    return [dict(zip(header, [row[h] for h in HEADER])) for row in rows]


def drift_rename(rows):
    out = [dict(r) for r in rows]
    for r in out:
        r["total_amount"] = r.pop("amount_cents")
    return to_csv(out, ["order_id", "customer", "total_amount", "distance_km", "created_at",
                        "status", "coupon", "discount_cents"]), rows


def drift_case_header(rows):
    header = ["Order_ID", "Customer", "Amount_Cents", "Distance_Km", "Created_At", "Status",
              "Coupon", "Discount_Cents"]
    return to_csv([dict(zip(header, [r[h] for h in HEADER])) for r in rows], header), rows


def drift_whitespace_header(rows):
    header = [" order_id", "customer ", " amount_cents", "distance_km ", "created_at", "status",
              "coupon ", "discount_cents"]
    return to_csv([dict(zip(header, [r[h] for h in HEADER])) for r in rows], header), rows


def drift_reorder(rows):
    header = ["customer", "order_id", "distance_km", "amount_cents", "status", "created_at",
              "coupon", "discount_cents"]
    return to_csv([dict(zip(header, [r[h] for h in header])) for r in rows], header), rows


def drift_extra_column(rows):
    header = HEADER + ["notes"]
    out = []
    for r in rows:
        row = dict(r)
        row["notes"] = "imported"
        out.append(row)
    return to_csv(out, header), rows


def drift_missing_column(rows):
    header = [h for h in HEADER if h != "status"]
    return to_csv([dict(r) for r in rows], header), rows


def drift_missing_unmatched(rows):
    header = [h for h in HEADER if h != "customer"]
    return to_csv([dict(r) for r in rows], header), rows


def drift_int_to_float(rows):
    out = [dict(r) for r in rows]
    for r in out:
        r["amount_cents"] = f"{float(r['amount_cents']):.1f}"
    return to_csv(out), rows


def drift_commas(rows):
    out = [dict(r) for r in rows]
    for r in out:
        r["amount_cents"] = f"{int(r['amount_cents']):,}"
    return to_csv(out), rows


def drift_unit_dollars(rows):
    out = [dict(r) for r in rows]
    for r in out:
        r["amount_cents"] = f"{int(r['amount_cents']) / 100:.2f}"
    return to_csv(out), rows


def drift_unit_miles(rows):
    out = [dict(r) for r in rows]
    for r in out:
        r["distance_km"] = f"{float(r['distance_km']) / 1.60934:.2f}"
    return to_csv(out), rows


def drift_null_codes(rows):
    """Null-coded strings where the contract expects empty values.

    The coupon column is nullable, so this drift is recoverable: the correct
    repair is to normalise the codes to empty, not to invent a coupon.
    """
    out = [dict(r) for r in rows]
    for r in out:
        if r["coupon"] == "":
            r["coupon"] = "NA"
    return to_csv(out), rows


def drift_date_format(rows):
    out = [dict(r) for r in rows]
    for r in out:
        y, m, d = r["created_at"].split("-")
        r["created_at"] = f"{d}/{m}/{y}"
    return to_csv(out), rows


def drift_duplicate_header(rows):
    text = to_csv(rows)
    lines = text.splitlines()
    return "\n".join([lines[0], lines[0]] + lines[1:]) + "\n", rows


def drift_encoding(rows):
    out = [dict(r) for r in rows]
    out[0]["customer"] = "Amélie Durand"
    text = to_csv(out)
    return text.encode("latin-1").decode("latin-1"), out


def drift_rename_and_unit(rows):
    text, truth = drift_rename(rows)
    lines = text.splitlines()
    header = lines[0]
    body = []
    for line in lines[1:]:
        parts = line.split(",")
        parts[2] = f"{int(parts[2]) / 100:.2f}"
        body.append(",".join(parts))
    return "\n".join([header] + body) + "\n", truth


def drift_ragged_row(rows):
    """A row with one field missing: dropping it silently loses an order."""
    text = to_csv(rows)
    lines = text.splitlines()
    broken = ",".join(lines[1].split(",")[:-1])
    return "\n".join(lines + [broken]) + "\n", rows


def drift_header_only(rows):
    return to_csv(rows).splitlines()[0] + "\n", rows


def drift_dup_and_nulls(rows):
    text, truth = drift_null_codes(rows)
    lines = text.splitlines()
    return "\n".join([lines[0], lines[0]] + lines[1:]) + "\n", truth


def drift_swap_same_dtype(rows):
    """amount_cents and discount_cents exchange values; names and types unchanged.

    Nothing about either column on its own looks wrong: both are ints, both are
    in range. Only the invariant "a discount cannot exceed the total" sees it.
    """
    out = [dict(r) for r in rows]
    for r in out:
        r["amount_cents"], r["discount_cents"] = r["discount_cents"], r["amount_cents"]
    return to_csv(out), rows


def drift_invariant_break(rows):
    """A few rows where the discount exceeds the total, with no swap to explain it."""
    out = [dict(r) for r in rows]
    for r in out[:3]:
        r["discount_cents"] = str(int(r["amount_cents"]) + 500)
    return to_csv(out), rows


def drift_bom(rows):
    return "\ufeff" + to_csv(rows), rows


def drift_semicolon(rows):
    return to_csv(rows).replace(",", ";"), rows


def drift_tab(rows):
    return to_csv(rows).replace(",", "\t"), rows


def drift_crlf(rows):
    return to_csv(rows).replace("\n", "\r\n"), rows


def drift_padded_values(rows):
    out = [dict(r) for r in rows]
    for r in out:
        r["customer"] = f"  {r['customer']} "
        r["status"] = f"{r['status']}  "
    return to_csv(out), rows


def drift_unicode_nfd(rows):
    import unicodedata
    out = [dict(r) for r in rows]
    out[0]["customer"] = unicodedata.normalize("NFD", "Amélie Durand")
    # The truth is the NFC form: the repair should compose the accent back.
    truth = [dict(r) for r in rows]
    truth[0]["customer"] = "Amélie Durand"
    return to_csv(out), truth


def drift_status_upper(rows):
    out = [dict(r) for r in rows]
    for r in out:
        r["status"] = r["status"].upper()
    return to_csv(out), rows


def drift_status_typo(rows):
    out = [dict(r) for r in rows]
    out[0]["status"] = "pendng"
    return to_csv(out), rows


def drift_negative_amount(rows):
    out = [dict(r) for r in rows]
    out[0]["amount_cents"] = "-" + out[0]["amount_cents"]
    return to_csv(out), rows


def drift_currency_prefix(rows):
    out = [dict(r) for r in rows]
    for r in out:
        r["amount_cents"] = f"EGP {r['amount_cents']}"
    return to_csv(out), rows


def drift_iso_datetime(rows):
    out = [dict(r) for r in rows]
    for r in out:
        r["created_at"] = f"{r['created_at']}T09:15:00"
    return to_csv(out), rows


def drift_serial_date(rows):
    from datetime import date as _date
    out = [dict(r) for r in rows]
    for r in out:
        d = _date.fromisoformat(r["created_at"])
        r["created_at"] = str((d - _date(1899, 12, 30)).days)
    return to_csv(out), rows


def drift_duplicate_rows(rows):
    lines = to_csv(rows).splitlines()
    return "\n".join(lines[:5] + [lines[2]] + lines[5:]) + "\n", rows


def drift_parenthetical_header(rows):
    header = [h.replace("amount_cents", "Amount (Cents)") for h in HEADER]
    return to_csv([dict(zip(header, [r[h] for h in HEADER])) for r in rows], header), rows


DRIFTS = [
    ("rename_column", "rename", drift_rename, "repair"),
    ("header_case", "rename", drift_case_header, "repair"),
    ("header_whitespace", "rename", drift_whitespace_header, "repair"),
    ("reordered_columns", "rename", drift_reorder, "repair"),
    ("extra_column", "schema", drift_extra_column, "repair"),
    ("missing_column", "schema", drift_missing_column, "escalate"),
    ("missing_unmatched", "schema", drift_missing_unmatched, "escalate"),
    ("int_to_float", "type", drift_int_to_float, "repair"),
    ("thousands_commas", "type", drift_commas, "repair"),
    ("unit_dollars", "unit", drift_unit_dollars, "repair"),
    # Expected escalation, not repair: a 1.6x shift sits inside the contract's
    # own range, so no evidence in the file separates "miles" from "a quiet
    # week". Guessing the factor would be silent corruption.
    ("unit_miles", "unit_ambiguous", drift_unit_miles, "escalate"),
    ("null_codes", "nulls", drift_null_codes, "repair"),
    ("date_format", "date", drift_date_format, "repair"),
    ("duplicate_header", "structure", drift_duplicate_header, "repair"),
    ("encoding_latin1", "encoding", drift_encoding, "repair"),
    ("rename_and_unit", "combo", drift_rename_and_unit, "repair"),
    ("duplicate_and_nulls", "combo", drift_dup_and_nulls, "repair"),
    ("ragged_row", "structure", drift_ragged_row, "escalate"),
    ("header_only", "structure", drift_header_only, "escalate"),
    ("bom_utf8", "bom", drift_bom, "repair"),
    ("semicolon_delimiter", "delimiter", drift_semicolon, "repair"),
    ("tab_delimiter", "delimiter", drift_tab, "repair"),
    ("crlf_endings", "encoding", drift_crlf, "repair"),
    ("padded_values", "noise", drift_padded_values, "repair"),
    ("unicode_nfd", "noise", drift_unicode_nfd, "repair"),
    ("status_upper", "enum", drift_status_upper, "repair"),
    ("status_typo", "enum", drift_status_typo, "escalate"),
    ("negative_amount", "range", drift_negative_amount, "escalate"),
    ("currency_prefix", "type", drift_currency_prefix, "repair"),
    ("iso_datetime", "date", drift_iso_datetime, "repair"),
    ("excel_serial_date", "date_ambiguous", drift_serial_date, "escalate"),
    ("duplicate_rows", "structure", drift_duplicate_rows, "escalate"),
    ("header_parenthetical", "rename", drift_parenthetical_header, "repair"),
    ("swap_same_dtype", "invariant", drift_swap_same_dtype, "repair"),
    ("invariant_break", "invariant", drift_invariant_break, "escalate"),
]


def build_scenarios(n_rows: int = 60) -> list[Scenario]:
    rows = base_rows(n_rows)
    out = []
    for name, drift_class, fn, expected in DRIFTS:
        text, truth = fn(rows)
        out.append(Scenario(name, text, truth, expected, drift_class))
    out.append(Scenario("clean_file", to_csv(rows), rows, "repair", "none"))
    return out


# ------------------------------------------------------------------ baselines

class FailFast:
    """What pipelines do today: any schema mismatch stops the load."""

    name = "fail-fast"

    def __init__(self, contract: Contract):
        self.contract = contract

    def run(self, path):
        profile = profile_csv(path)
        if detect(self.contract, profile):
            return "failed", None
        text = open(path, encoding="utf-8", errors="replace").read()
        reader = list(csv.reader(io.StringIO(text)))
        header, body = reader[0], reader[1:]
        return "repaired", [dict(zip(header, raw)) for raw in body]


class NaivePositional:
    """Map the file's columns onto the contract by position and cast."""

    name = "naive-positional"

    def __init__(self, contract: Contract):
        self.contract = contract

    def run(self, path):
        text = open(path, encoding="utf-8", errors="replace").read()
        reader = list(csv.reader(io.StringIO(text)))
        header, body = reader[0], reader[1:]
        names = self.contract.names()
        rows = []
        for raw in body:
            row = {names[i]: raw[i] for i in range(min(len(raw), len(names)))}
            rows.append(row)
        return "repaired", rows


def score(system, scenarios, tmpdir) -> dict:
    from pathlib import Path

    correct = wrong = escalated = failed = 0
    per_scenario = []
    for scenario in scenarios:
        path = Path(tmpdir) / f"{scenario.name}.csv"
        if isinstance(scenario.csv_text, bytes):
            path.write_bytes(scenario.csv_text)
        else:
            path.write_text(scenario.csv_text, encoding="latin-1" if scenario.drift_class == "encoding" else "utf-8")
        outcome = system.run(path)
        if isinstance(outcome, tuple):
            status, rows = outcome
            reason = ""
        else:
            status, rows, reason = outcome.status, outcome.rows, outcome.reason
        truth = scenario.truth
        if status == "repaired":
            if rows is not None and matches(rows, truth):
                correct += 1
                verdict = "correct"
            else:
                wrong += 1
                verdict = "wrong"
        elif status == "escalated":
            escalated += 1
            verdict = "escalated"
        else:
            failed += 1
            verdict = "failed"
        per_scenario.append({"scenario": scenario.name, "drift_class": scenario.drift_class,
                             "expected": scenario.expected, "verdict": verdict,
                             "reason": reason[:200] if reason else ""})
    total = len(scenarios)
    return {
        "system": system.name if hasattr(system, "name") else type(system).__name__,
        "scenarios": total,
        "correct": correct,
        "wrong": wrong,
        "escalated": escalated,
        "failed": failed,
        "correct_pct": round(correct / total * 100, 1),
        "wrong_repair_pct": round(wrong / total * 100, 1),
        "escalated_pct": round(escalated / total * 100, 1),
        "per_scenario": per_scenario,
    }


def run_all(tmpdir) -> dict:
    scenarios = build_scenarios()
    agent = RepairAgent(ORDERS)
    agent.name = "repair-agent"
    systems = [
        score(FailFast(ORDERS), scenarios, tmpdir),
        score(NaivePositional(ORDERS), scenarios, tmpdir),
        score(agent, scenarios, tmpdir),
    ]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": platform.python_version(),
        "git_commit": _git_commit(),
        "scenarios": len(scenarios),
        "rows_per_scenario": 60,
        "expected_escalations": sum(1 for s in scenarios if s.expected == "escalate"),
        "headline": {
            "success_while_wrong": next(s["wrong"] for s in systems if s["system"] == "repair-agent"),
            "note": "repairs reported as successful whose table did not match the truth",
        },
        "systems": systems,
    }


def _git_commit() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=Path(__file__).resolve().parents[2],
            text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        return None
