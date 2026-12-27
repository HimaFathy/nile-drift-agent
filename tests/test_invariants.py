from nile_drift.agent import RepairAgent
from nile_drift.contract import Column, Contract, Invariant
from nile_drift.detect import invariant_signals

CONTRACT = Contract(
    "t",
    (
        Column("id", "int", minimum=1),
        Column("amount", "int", minimum=0, maximum=1_000_000),
        Column("discount", "int", minimum=0, maximum=1_000_000),
    ),
    invariants=(Invariant("discount_within_amount", "discount", "<=", "amount",
                          "discount exceeds amount"),),
)

HEADER = "id,amount,discount\n"


def run(tmp_path, text):
    path = tmp_path / "f.csv"
    path.write_text(text, encoding="utf-8")
    return RepairAgent(CONTRACT).run(path)


def test_clean_file_satisfies_the_invariant(tmp_path):
    result = run(tmp_path, HEADER + "1,1000,100\n2,2000,0\n")
    assert result.status == "repaired"
    assert result.verification["checks"]["invariants"] is True


def test_swapped_columns_are_repaired_by_swapping_back(tmp_path):
    # Same dtype, same range, unchanged names: only the invariant can see it.
    result = run(tmp_path, HEADER + "1,100,1000\n2,0,2000\n")
    assert result.status == "repaired"
    assert result.rows[0]["amount"] == "1000"
    assert result.rows[0]["discount"] == "100"


def test_a_broken_invariant_with_no_swap_escalates(tmp_path):
    result = run(tmp_path, HEADER + "1,1000,1500\n2,2000,0\n")
    assert result.status == "escalated"
    assert "no column swap" in result.reason
    assert result.rows is None


def test_invariant_signals_name_both_columns(tmp_path):
    rows = [{"id": "1", "amount": "100", "discount": "500"}]
    signals = invariant_signals(CONTRACT, rows)
    assert signals[0].kind == "invariant_broken"
    assert signals[0].column == "discount"
    assert signals[0].other == "amount"


def test_swap_is_refused_when_it_would_break_a_range(tmp_path):
    # Swapping would put 5,000,000 into a column whose maximum is lower, so the
    # agent must escalate rather than "fix" the invariant that way.
    contract = Contract(
        "t",
        (
            Column("id", "int", minimum=1),
            Column("amount", "int", minimum=0, maximum=1000),
            Column("discount", "int", minimum=0, maximum=10_000_000),
        ),
        invariants=(Invariant("discount_within_amount", "discount", "<=", "amount",
                              "discount exceeds amount"),),
    )
    path = tmp_path / "f.csv"
    path.write_text("id,amount,discount\n1,500,4000\n", encoding="utf-8")
    result = RepairAgent(contract).run(path)
    assert result.status == "escalated"
