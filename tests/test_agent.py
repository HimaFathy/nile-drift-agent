from nile_drift.agent import RepairAgent
from nile_drift.contract import Column, Contract

CONTRACT = Contract("t", (
    Column("id", "int", minimum=1),
    Column("amount", "int", minimum=0, maximum=1_000_000, typical_median=100000),
    Column("day", "date"),
    Column("tag", "text", null_rate_max=0.6),
))


def run(tmp_path, text):
    path = tmp_path / "f.csv"
    path.write_text(text, encoding="utf-8")
    return RepairAgent(CONTRACT).run(path)


def test_clean_file_is_passed_through(tmp_path):
    result = run(tmp_path, "id,amount,day,tag\n1,100000,2026-01-01,x\n")
    assert result.status == "repaired"
    assert result.rows[0]["amount"] == "100000"


def test_header_noise_is_repaired(tmp_path):
    result = run(tmp_path, " ID , Amount ,Day,Tag\n1,100000,2026-01-01,x\n")
    assert result.status == "repaired"
    assert result.rows[0]["amount"] == "100000"


def test_thousands_separators_are_removed(tmp_path):
    result = run(tmp_path, "id,amount,day,tag\n1,\"100,000\",2026-01-01,x\n")
    assert result.status == "repaired"
    assert result.rows[0]["amount"] == "100000"


def test_day_first_dates_are_reordered(tmp_path):
    result = run(tmp_path, "id,amount,day,tag\n1,100000,05/03/2026,x\n")
    assert result.status == "repaired"
    assert result.rows[0]["day"] == "2026-03-05"


def test_ragged_row_escalates_instead_of_dropping_data(tmp_path):
    result = run(tmp_path, "id,amount,day,tag\n1,100000,2026-01-01,x\n2,100000,2026-01-01\n")
    assert result.status == "escalated"
    assert "would lose data" in result.reason


def test_empty_file_escalates(tmp_path):
    result = run(tmp_path, "id,amount,day,tag\n")
    assert result.status == "escalated"


def test_repair_is_idempotent(tmp_path):
    path = tmp_path / "f.csv"
    path.write_text(" ID , Amount ,Day,Tag\n1,\"100,000\",05/03/2026,x\n", encoding="utf-8")
    agent = RepairAgent(CONTRACT)
    first = agent.run(path)
    assert first.status == "repaired"
    path.write_text("id,amount,day,tag\n1,100000,2026-03-05,x\n", encoding="utf-8")
    second = agent.run(path)
    assert second.status == "repaired"
    assert second.rows == first.rows


def test_a_repair_that_cannot_verify_never_returns_rows(tmp_path):
    # amount above the contract maximum cannot be fixed by any diagnosis the
    # agent owns, so the only safe outcome is an escalation with no rows.
    result = run(tmp_path, "id,amount,day,tag\n1,9000000,2026-01-01,x\n")
    assert result.status == "escalated"
    assert result.rows is None
