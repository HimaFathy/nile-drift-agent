from nile_drift.contract import Column, Contract
from nile_drift.detect import detect
from nile_drift.diagnose import diagnose
from nile_drift.profile import profile_csv

CONTRACT = Contract("t", (
    Column("id", "int", minimum=1),
    Column("amount_cents", "int", unit="cents", typical_median=100000),
    Column("day", "date"),
))


def diagnose_text(tmp_path, text):
    path = tmp_path / "f.csv"
    path.write_text(text, encoding="utf-8")
    profile = profile_csv(path)
    return diagnose(CONTRACT, profile, detect(CONTRACT, profile))


def test_rename_with_shared_token_is_proposed(tmp_path):
    actions = diagnose_text(tmp_path, "id,total_amount,day\n1,100000,2026-01-01\n2,120000,2026-01-02\n")
    rename = [d for d in actions if d.action == "rename"]
    assert rename and rename[0].column == "amount_cents" and rename[0].source == "total_amount"


def test_rename_with_a_known_unit_factor_scales_the_values(tmp_path):
    actions = diagnose_text(tmp_path, "id,total_amount,day\n1,1000.00,2026-01-01\n2,1200.00,2026-01-02\n")
    scale = [d for d in actions if d.action == "unit_scale"]
    assert scale and scale[0].parameter == 100.0


def test_unknown_unit_factor_escalates_instead_of_guessing(tmp_path):
    # A 2.5x shift is inside the contract's range and matches no known factor.
    actions = diagnose_text(tmp_path, "id,amount_cents,day\n1,40000,2026-01-01\n2,41000,2026-01-02\n")
    assert [d.action for d in actions] == ["escalate"]
    assert "no known unit factor" in actions[0].reason


def test_missing_column_with_no_candidate_escalates(tmp_path):
    actions = diagnose_text(tmp_path, "id,day\n1,2026-01-01\n2,2026-01-02\n")
    assert any(d.action == "escalate" and d.column == "amount_cents" for d in actions)
