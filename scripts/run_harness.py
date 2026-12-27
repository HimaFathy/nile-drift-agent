"""Run every scenario through every system and write the evidence file."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from nile_drift.harness import run_all  # noqa: E402


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        report = run_all(tmp)
    out = Path("evidence/harness.json")
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n")
    print(f"{'system':18s} {'correct':>8s} {'wrong':>7s} {'escalated':>10s} {'failed':>7s}")
    for s in report["systems"]:
        print(f"{s['system']:18s} {s['correct']:>4d} ({s['correct_pct']:>4.1f}%) "
              f"{s['wrong']:>3d} ({s['wrong_repair_pct']:>4.1f}%) "
              f"{s['escalated']:>4d} ({s['escalated_pct']:>4.1f}%) {s['failed']:>4d}")


if __name__ == "__main__":
    main()
