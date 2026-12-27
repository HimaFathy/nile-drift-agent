import tempfile

from nile_drift.harness import build_scenarios, canonical, run_all


def agent_report():
    with tempfile.TemporaryDirectory() as tmp:
        report = run_all(tmp)
    return next(s for s in report["systems"] if s["system"] == "repair-agent")


def test_every_scenario_is_reproducible_from_its_own_text():
    for scenario in build_scenarios():
        assert scenario.csv_text.strip()
        assert scenario.truth


def test_agent_never_reports_success_while_the_table_is_wrong():
    """The headline metric: a wrong table behind a success is the real failure."""
    assert agent_report()["wrong"] == 0


def test_agent_repairs_every_recoverable_scenario():
    missed = [p["scenario"] for p in agent_report()["per_scenario"]
              if p["expected"] == "repair" and p["verdict"] != "correct"]
    assert missed == []


def test_agent_escalates_every_unrecoverable_scenario():
    missed = [p["scenario"] for p in agent_report()["per_scenario"]
              if p["expected"] == "escalate" and p["verdict"] != "escalated"]
    assert missed == []


def test_canonical_ignores_formatting_differences():
    a = [{"order_id": "1", "customer": "A B", "amount_cents": "1,000", "distance_km": "1.00",
          "created_at": "2026-01-01", "status": "new", "coupon": ""}]
    b = [{"order_id": 1, "customer": " A B ", "amount_cents": 1000, "distance_km": 1.0,
          "created_at": "2026-01-01", "status": "new", "coupon": ""}]
    assert canonical(a) == canonical(b)
